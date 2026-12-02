"""Reconcile ESP32 access and hotplug in the installed Compose project.

Depends on the saved configuration, gateway admission and Linux USB identity.
Live changes wait for idle and replace only lighting.
"""
import os

from manager.backend import drain, request_native, resume
from manager.configuration import Configuration, SiteConfig
from manager.native_idle import idle_station
from manager.serial_hardware import mapped_serial_source, serial_mapping, station_serial_port
from manager.serial_permissions import check_serial_permissions, prepare_serial_permissions
from manager.serial_probe import verify_serial_access
from manager.system import compose_command, docker_is_rootless


def installed_serial_config(store):
    services = store.read('compose', {}).get('services', {})
    if 'lighting' in store.read('installed', {}) and {'gateway', 'lighting'} <= services.keys():
        return SiteConfig.model_construct(**store.read('installed-configuration', {}))
    return None


def attachment_signature(port):
    if not port:
        return None
    return {**port.signature(), 'usb': port.usb_identity()}


def needs_attachment(store):
    if any(store.read(key, None) for key in ('services-stopped', 'transaction', 'manager-next')):
        return False
    config = installed_serial_config(store)
    if config is None:
        return False
    port, _ = station_serial_port(config, store)
    signature = attachment_signature(port)
    service = store.read('compose')['services']['lighting']
    saved_source = mapped_serial_source(service)
    if not signature:
        return saved_source is not None or bool(store.read('serial-verification'))
    verification = store.read('serial-verification') or {}
    if verification.get('signature') == signature and verification.get('verdict') == 'mapping-failed':
        return False
    return (saved_source != signature['source'] or signature != store.read('serial-attachment')
            or signature != verification.get('signature'))


def write_serial_mapping(store, signature, *, rootless):
    compose = store.read('compose')
    lighting = compose['services']['lighting']
    # Only the new source needs escaping. The saved service is already escaped.
    escaped = {**signature, 'source': signature['source'].replace('$', '$$')} if signature else None
    updated = serial_mapping(lighting, escaped, rootless=rootless)
    if rootless is not None and 'user' in lighting:
        updated['user'] = '0:0' if rootless else f'{os.getuid()}:{os.getgid()}'
    if lighting != updated:
        compose['services']['lighting'] = updated
        store.write('compose', compose)


def start_lighting(store, runner, config, log, *, rootless=None):
    port, _ = station_serial_port(config, store, remember=True)
    signature = attachment_signature(port)
    permission = None
    if port:
        if rootless is None:
            rootless = docker_is_rootless(runner)
        permission = check_serial_permissions(store, runner, port, rootless=rootless)
    write_serial_mapping(store, signature, rootless=rootless)
    recreate = signature and signature != store.read('serial-attachment')
    command = ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '120']
    options = ['--force-recreate'] if recreate else []
    store.write('serial-verification', None)
    try:
        runner.run(compose_command(store, *command, *options, 'lighting'), timeout=150)
    except (RuntimeError, OSError):
        if not signature:
            raise
        log(f"ESP32 passthrough failed for {signature['path']}. Starting lighting without hardware.")
        write_serial_mapping(store, None, rootless=rootless)
        runner.run(compose_command(store, *command, '--force-recreate', 'lighting'), timeout=150)
        store.write('serial-attachment', None)
        store.write('serial-verification', {'signature': signature, 'verdict': 'mapping-failed', 'permission': permission})
        return None
    store.write('serial-attachment', signature)
    if signature:
        verdict = verify_serial_access(store, runner, signature)
        store.write('serial-verification', {'signature': signature, 'verdict': verdict, 'permission': permission})
        if verdict == 'accessible':
            log('Verified ESP32 serial access inside Docker. Test the lights in Cabek.')
        else:
            log(f"ESP32 serial check: {verdict}. {permission or 'See the ESP32 connection in Manager.'}")
    return signature


def attach_serial(store, runner, log, *, authorize=False, retry=False):
    config = installed_serial_config(store)
    if config is None or any(store.read(key, None) for key in ('transaction', 'manager-next')):
        return
    pending = needs_attachment(store)
    verification = store.read('serial-verification') or {}
    verified = verification.get('verdict') == 'accessible' and not verification.get('permission')
    if not pending and not retry and (not authorize or verified):
        return
    rootless = None
    port, _ = station_serial_port(config, store)
    if authorize and port:
        rootless = docker_is_rootless(runner)
        prepare_serial_permissions(store, runner, config, rootless=rootless, log=log)
    if store.read('services-stopped'):
        log('Start services to verify ESP32 access.')
        return

    credentials = Configuration(store).ensure_credentials()
    try:
        # Wait for authorization before draining so a dialog cannot interrupt native work.
        drain(config, credentials, log, 10)
        with idle_station(store.root, config, lambda path: request_native(config, path), log, 5):
            start_lighting(store, runner, config, log, rootless=rootless)
    finally:
        try:
            resume(config, credentials)
        except OSError:
            log('Gateway unavailable; resume admission after recovering its connection.')
