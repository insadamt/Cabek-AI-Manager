"""Deploy every native Cabek application using Manager-owned recipes and controls.

Depends on published stable releases, private state, native application contracts,
and backups. Application source archives are never patched or used for deployment files.
"""
import hashlib
from pathlib import Path
from manager.backend import drain, request_gateway, request_native, resume
from manager.backups import create_backup, restore_backup
from manager.catalog import COMPONENTS
from manager.commands import CommandRunner
from manager.build_resources import build_parallelism, check_build_capacity
from manager.disk_preflight import download_capacity, data_capacity, backup_capacity
from manager.configuration import SiteConfig, RETIRED_FIELDS, data_root
from manager.github_credentials import github_token, validate_token
from manager.compose import render_compose, prepare_runtime_directories
from manager.migration import quarantine_test_artifacts
from manager.native_idle import idle_station
from manager.provisioning import provision_pricing, configure_real_station
from manager.releases import GitHub, version_tuple
from manager.self_update import prepare_manager
from manager.serial_devices import attach_serial
from manager.serial_permissions import prepare_serial_permissions
from manager.deployment_migration import needs_private_storage
from manager.system import compose_command, docker_is_rootless, preflight, require_free_ports
from manager.lifecycle import remove_application_containers, start_database, start_applications
from manager.runtime_storage import initialize_storage


class Orchestrator:
    def __init__(self, store, configuration):
        self.store = store
        self.configuration = configuration

    def create_runner(self, log=None):
        config = self.configuration.load()
        private = [value for values in config.native_environment.values() for name, value in values.items() if any(word in name.lower() for word in ('token', 'password', 'secret', 'key'))]
        return CommandRunner([config.nvr_password, github_token(self.store.root), *private, *self.configuration.ensure_credentials().values()], log)

    def check_github_access(self):
        validate_token(github_token(self.store.root), self.create_runner())
        return "All required GitHub releases are accessible."

    def check_ocr_release(self, github=None):
        client = github or GitHub(self.create_runner(), github_token(self.store.root))
        ocr = next(component for component in COMPONENTS if component.key == "ocr")
        release = client.latest(ocr.repository)
        return f"OCR release {release['tag']} is accessible."

    def check_updates(self, github=None, runner=None):
        runner = runner or self.create_runner()
        github = github or GitHub(runner, github_token(self.store.root))
        installed = self.store.read('installed', {})
        components = []
        for component in COMPONENTS:
            current = installed.get(component.key)
            try:
                latest = github.latest(component.repository)
                newer = not current or version_tuple(latest['tag']) > version_tuple(current['tag'])
                if current and current['tag'] == latest['tag'] and current['sha'] != latest['sha']:
                    raise ValueError('A published version changed its revision. Publish a new release instead.')
                components.append({'key': component.key, 'name': component.name, 'repository': component.repository,
                    'installed': current, 'latest': latest, 'update_available': newer, 'error': None})
            except (ValueError, RuntimeError, OSError) as error:
                components.append({'key': component.key, 'name': component.name, 'repository': component.repository,
                    'installed': current, 'latest': None, 'update_available': False,
                    'error': runner.redact(str(error))})
        result = {'components': components, 'updates_available': any(item['update_available'] for item in components)}
        self.store.write('updates', result)
        return result

    def install(self, log):
        self.apply(log, updating=False)

    def update_all(self, log):
        if not self.store.read('installed', {}):
            raise ValueError('Install the ecosystem before updating it.')
        self.apply(log, updating=True)

    def active_configuration(self):
        saved = self.store.read('installed-configuration', self.configuration.load().model_dump())
        return SiteConfig.model_construct(**{key: value for key, value in saved.items() if key not in RETIRED_FIELDS})

    def render_candidate(self, config, credentials, targets, *, rootless):
        candidate = render_compose(self.store.root, config, credentials, targets, rootless=rootless)
        # Project identity also identifies the existing MariaDB named volume.
        candidate['name'] = self.store.read('compose', {}).get('name', candidate['name'])
        return candidate

    def stop(self, log):
        config = self.active_configuration()
        credentials = self.configuration.ensure_credentials()
        runner = self.create_runner(log)
        try:
            drain(config, credentials, log)
            with idle_station(self.store.root, config, lambda path: request_native(config, path), log):
                runner.run(compose_command(self.store, 'stop', 'backend'), timeout=120)
            runner.run(compose_command(self.store, 'stop'), timeout=120)
            self.store.write('services-stopped', True)
        except Exception:
            resume(config, credentials)
            raise

    def start(self, log):
        config = self.active_configuration()
        runner = self.create_runner(log)
        if 'gateway' in self.store.read('compose', {}).get('services', {}):
            rootless = docker_is_rootless(runner)
            prepare_serial_permissions(self.store, runner, config, rootless=rootless, log=log)
            start_database(self.store, runner)
            start_applications(self.store, runner, log, config=config, rootless=rootless)
        else:
            runner.run(compose_command(self.store, 'up', '-d', '--wait', '--wait-timeout', '240'), timeout=300)
        resume(config, self.configuration.ensure_credentials())
        self.store.write('services-stopped', False)

    def apply(self, log, updating):
        if self.store.read('transaction', None):
            raise ValueError('Recover the interrupted operation before installing or updating.')
        config = SiteConfig.model_validate(self.configuration.load().model_dump())
        config.require_installation_settings()
        runner = self.create_runner(log)
        github = GitHub(runner, github_token(self.store.root))
        def check_access():
            validate_token(github.token, runner)
            return "All required GitHub releases are accessible."
        checks = preflight(runner, check_access)
        if not checks['ready']:
            raise ValueError('Prerequisites failed.\n' + '\n'.join(
                f"{item['name']}: {item['detail']}" for item in checks['checks'] if not item['ok']
            ))
        rootless = docker_is_rootless(runner)
        previous = self.store.read('installed', {})
        if previous and not updating:
            raise ValueError('The ecosystem is installed. Use Update All or Start services.')
        if not previous and not self.store.read('compose', {}):
            require_free_ports(config)
        updates = self.check_updates(github, runner)
        failures = [item['name'] + ': ' + item['error'] for item in updates['components'] if item['error']]
        if failures:
            raise ValueError('\n'.join(failures))
        targets = {item['key']: item['latest'] if item['update_available'] else item['installed'] for item in updates['components']}
        if targets == previous and self.store.read('installed-configuration') == config.model_dump() and not needs_private_storage(self.store):
            attach_serial(self.store, runner, log, authorize=True)
            log('Every application is at its latest published stable release.')
            return
        if any(not (self.store.root / 'sources' / component.key / targets[component.key]['sha']).exists()
               for component in COMPONENTS):
            download_capacity(self.store.root)
        data_capacity(data_root(self.store.root, config))
        for component in COMPONENTS:
            destination = self.store.root / 'sources' / component.key / targets[component.key]['sha']
            if not destination.exists():
                log(f"Downloading {component.name} {targets[component.key]['tag']}.")
                github.download(component.repository, targets[component.key]['sha'], destination)
        credentials = self.configuration.ensure_credentials()
        candidate = self.render_candidate(config, credentials, targets, rootless=rootless)
        engine = runner.run(["docker", "info", "--format", "{{.ID}}"], timeout=15, quiet=True).strip()
        if engine:
            self.store.write("deployment-engine", {"engine": engine})
        self.store.write('candidate-compose', candidate)
        prepare_runtime_directories(self.store.root, config)
        candidate_command = ['docker', 'compose', '-p', candidate['name'], '-f', str(self.store.root / 'candidate-compose.json')]
        check_build_capacity(runner, self.store.root)
        parallelism = build_parallelism()
        log(f'Building all applications (up to {parallelism} builds at a time).')
        runner.run([*candidate_command, 'config', '--quiet'], timeout=30)
        runner.run([*candidate_command, 'build'], timeout=3600, idle_timeout=600, detect_buildkit_failure=True,
                   env={'COMPOSE_PARALLEL_LIMIT': str(parallelism), 'BUILDKIT_PROGRESS': 'plain'})
        manager_update = prepare_manager(self.store, targets['manager'], runner, log)
        prepare_serial_permissions(self.store, runner, config, rootless=rootless, log=log)
        previous_config = self.active_configuration()
        backup = None
        drained = False
        backend_stopped = False
        storage_initialized = False
        committed = False
        old_compose = self.store.read('compose', {})
        legacy = bool(old_compose) and 'gateway' not in old_compose.get('services', {})
        if (previous and not legacy) or (not previous and 'database' in old_compose.get('services', {})):
            backup_capacity(self.store.root, data_root(self.store.root, previous_config))
        try:
            if previous and not legacy:
                drained = True
                drain(previous_config, credentials, log)
                with idle_station(self.store.root, previous_config, lambda path: request_native(previous_config, path), log):
                    self.store.write('transaction', {'backup': None, 'first_install': False, 'phase': 'before-backup'})
                    runner.run(compose_command(self.store, 'stop', 'backend'), timeout=120)
                    backend_stopped = True
                initialize_storage(self.store.root, config, candidate, runner, rootless=rootless)
                storage_initialized = True
                backup = create_backup(self.store, runner, log)
                self.store.write('transaction', {'backup': str(backup), 'first_install': False})
            elif legacy:
                correction = self.store.read('correction', {})
                if not correction.get('backup'):
                    raise ValueError('Legacy installation requires the backed-up corrective handover.')
                backup = Path(correction['backup'])
                self.store.write('transaction', {'backup': str(backup), 'first_install': False})
            else:
                self.store.write('transaction', {'backup': None, 'first_install': True})
                if 'database' in old_compose.get('services', {}):
                    remove_application_containers(self.store, runner)
                    initialize_storage(self.store.root, config, candidate, runner, rootless=rootless)
                    storage_initialized = True
                    start_database(self.store, runner)
                    backup = create_backup(self.store, runner, log)
                    self.store.write('transaction', {'backup': str(backup), 'first_install': True})
            log('Removing application namespace consumers before the gateway; retaining MariaDB.')
            remove_application_containers(self.store, runner)
            log('Initializing persistent storage and verifying Docker user mapping.')
            if not storage_initialized:
                initialize_storage(self.store.root, config, candidate, runner, rootless=rootless)
            quarantine_test_artifacts(self.store, self.configuration, log)
            (data_root(self.store.root, config) / 'runtime/gateway-closed').touch(mode=0o600)
            self.store.write('compose', candidate)
            start_database(self.store, runner)
            log('Applying native migrations, canonical seeders, and pricing initialization.')
            for command in (['migrate', '--force'], ['db:seed', '--force']):
                runner.run(compose_command(self.store, 'run', '--rm', '--no-deps', 'pricing', 'php', 'artisan', *command), timeout=240)
            provision_pricing(self.store, self.configuration, runner, log)
            self.store.write('compose', self.render_candidate(config, self.configuration.ensure_credentials(), targets, rootless=rootless))
            self.import_datasets(config, targets, runner, log)
            start_applications(self.store, runner, log, config=config, rootless=rootless)
            if not self.store.read('real-operation-configured', False):
                configure_real_station(self.store, runner)
            log('Preparing cached French/English OCR models on CPU; initial downloads may take several minutes.')
            try:
                runner.run(compose_command(self.store, 'exec', '-T', 'ocr', 'python', '-c', "import easyocr; easyocr.Reader(['fr','en'], gpu=False, verbose=False)"), timeout=1200)
            except RuntimeError as error:
                raise RuntimeError('OCR model preparation failed. Check connectivity and available disk space; cached models are preserved for retry. ' + str(error)) from error
            log('OCR models ready. Checking native backend, pricing and camera API connectivity.')
            request_native(config, '/api/settings/operation')
            request_native(config, '/api/vehicles/marques')
            request_native(config, '/api/cameras')
            self.store.write('real-operation-configured', True)
            self.store.write('installed', targets)
            self.store.write('installed-configuration', config.model_dump())
            self.configuration.save({})
            self.store.write('updates', {'components': [{**item, 'installed': targets[item['key']], 'update_available': False} for item in updates['components']], 'updates_available': False})
            if manager_update:
                self.store.write('manager-next', manager_update)
            if self.store.read('correction', None):
                correction = self.store.read('correction')
                self.store.write('correction', {**correction, 'phase': 'completed'})
            self.store.write('services-stopped', False)
            self.store.write('transaction', None)
            committed = True
            try:
                resume(config, self.configuration.ensure_credentials())
            except OSError:
                log('Deployment committed; use Start services to resume gateway admission.')
            log('All applications installed. Hardware readiness is reported separately.')
        except Exception:
            if committed:
                raise
            (self.store.root / 'manager-next.json').unlink(missing_ok=True)
            if backup:
                log('Deployment failed; restoring the previous application and database backup.')
                runner.run(compose_command(self.store, 'stop'), timeout=120)
                restore_backup(self.store, runner, backup, log)
                self.store.write('transaction', None)
            elif previous:
                if backend_stopped:
                    runner.run(compose_command(self.store, 'up', '-d', '--no-deps', '--wait', 'backend'), timeout=180)
                self.store.write('transaction', None)
            elif self.store.read('transaction', None):
                runner.run(compose_command(self.store, 'stop'), timeout=120)
                self.store.write('transaction', None)
            raise
        finally:
            if drained and not self.store.read('transaction', None):
                try:
                    resume(config if self.store.read('installed', {}) == targets else previous_config, self.configuration.ensure_credentials())
                except OSError:
                    log('Gateway unavailable; use recovery or start services to resume admission.')

    def import_datasets(self, config, revisions, runner, log):
        source = self.store.root / 'sources/autoestimate' / revisions['autoestimate']['sha'] / 'data'
        paths = [(path, '/imports/bundled/' + path.name) for path in source.glob('*.zip')]
        paths += [(Path(path), f'/imports/custom-{index}') for index, path in enumerate(config.dataset_paths)]
        imported = self.store.read('imports', {})
        for path, container_path in paths:
            files = [path] if path.is_file() else sorted(path.rglob('*.json'))
            digest = hashlib.sha256()
            for item in files:
                digest.update(item.name.encode())
                with item.open('rb') as stream:
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
            key = digest.hexdigest()
            if key in imported:
                continue
            log('Validating and importing dataset: ' + path.name)
            command = compose_command(self.store, 'run', '--rm', '--no-deps', 'pricing', 'php', 'artisan', 'observations:import', container_path)
            runner.run([*command, '--dry-run'], timeout=600)
            runner.run([*command, '--yes'], timeout=900)
            imported[key] = path.name
            self.store.write('imports', imported)

    def recover_interrupted_update(self, log):
        transaction = self.store.read('transaction', None)
        if not transaction:
            raise ValueError('No interrupted operation requires recovery.')
        runner = self.create_runner(log)
        runner.run(compose_command(self.store, 'stop'), timeout=120)
        if transaction.get('backup'):
            folder = Path(transaction['backup']).resolve()
            if not folder.is_relative_to(self.store.root / 'backups') or not folder.is_dir():
                raise ValueError('Recovery backup is missing or outside this installation.')
            restore_backup(self.store, runner, folder, log)
            if 'gateway' in self.store.read('compose', {}).get('services', {}):
                resume(self.active_configuration(), self.configuration.ensure_credentials())
        elif not transaction.get('first_install', True):
            start_database(self.store, runner)
            start_applications(self.store, runner, log, config=self.active_configuration())
            resume(self.active_configuration(), self.configuration.ensure_credentials())
        (self.store.root / 'manager-next.json').unlink(missing_ok=True)
        self.store.write('transaction', None)
        log('Recovery complete; installation data preserved.')
