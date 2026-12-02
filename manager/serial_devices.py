"""Reconcile ESP32 hotplug and startup using the installed Compose project.

Live changes wait for idle and replace only lighting. Failed passthrough can
fall back to software-only lighting while retaining the operator's selection.
"""
from manager.backend import drain, request_native, resume
from manager.configuration import Configuration, SiteConfig
from manager.native_idle import idle_station
from manager.serial_hardware import mapped_serial_source, select_serial_port, serial_mapping
from manager.system import compose_command, docker_is_rootless


def device_signature(config):
    port, _ = select_serial_port(config.serial_device)
    return port.signature() if port else None


def needs_attachment(store):
    if any(store.read(key, None) for key in ('services-stopped', 'transaction', 'manager-next')):
        return False
    services = store.read('compose', {}).get('services', {})
    if 'lighting' not in store.read('installed', {}) or not {'gateway', 'lighting'} <= services.keys():
        return False
    config = SiteConfig.model_construct(**store.read('installed-configuration', {}))
    signature = device_signature(config)
    saved_source = mapped_serial_source(services['lighting'])
    if signature:
        return saved_source != signature['source'] or signature != store.read('serial-attachment')
    return saved_source is not None


def write_serial_mapping(store, signature, *, rootless):
    compose = store.read('compose')
    lighting = compose['services']['lighting']
    # Only the new source needs escaping. The saved service is already escaped.
    escaped = {**signature, 'source': signature['source'].replace('$', '$$')} if signature else None
    updated = serial_mapping(lighting, escaped, rootless=rootless)
    if lighting != updated:
        compose['services']['lighting'] = updated
        store.write('compose', compose)


def start_lighting(store, runner, config, log, *, rootless=None, force=False):
    signature = device_signature(config)
    if signature and rootless is None:
        rootless = docker_is_rootless(runner)
    write_serial_mapping(store, signature, rootless=rootless)
    recreate = force or (signature and signature != store.read('serial-attachment'))
    command = ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '120']
    options = ['--force-recreate'] if recreate else []
    try:
        runner.run(compose_command(store, *command, *options, 'lighting'), timeout=150)
    except (RuntimeError, OSError):
        if not signature:
            raise
        log(f"ESP32 passthrough failed for {signature['path']}. Starting lighting without hardware; see ESP32 diagnostics.")
        write_serial_mapping(store, None, rootless=rootless)
        runner.run(compose_command(store, *command, '--force-recreate', 'lighting'), timeout=150)
        signature = None
    store.write('serial-attachment', signature)
    return signature


def attach_serial(store, runner, log):
    if not needs_attachment(store):
        return
    config = SiteConfig.model_construct(**store.read('installed-configuration', {}))
    credentials = Configuration(store).ensure_credentials()
    try:
        # A background hardware change should release admission quickly if the station is busy.
        drain(config, credentials, log, 10)
        with idle_station(store.root, config, lambda path: request_native(config, path), log, 5):
            connected = start_lighting(store, runner, config, log, force=True)
        if connected:
            log('ESP32 mapping refreshed. Verify physical output with the Cabek controls.')
        else:
            log('Lighting is running without an ESP32 mapping.')
    finally:
        try:
            resume(config, credentials)
        except OSError:
            log('Gateway unavailable; resume admission after recovering its connection.')
