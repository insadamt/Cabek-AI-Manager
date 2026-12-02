"""Regress ESP32 discovery, generated Compose mappings and scoped recovery.

Temporary device metadata and a recording Compose runner replace real hardware.
"""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from manager import serial_hardware
from manager.catalog import enabled_components
from manager.compose import render_compose
from manager.configuration import Configuration, SiteConfig
from manager.serial_devices import attach_serial, needs_attachment, start_lighting
from manager.serial_diagnostics import lighting_hardware
from manager.storage import Store


SIGNATURE = {'path': '/dev/ttyUSB0', 'source': '/dev/ttyUSB0', 'device': 48128, 'inode': 456, 'group': 20,
             'owner': 0, 'mode': 0o660, 'boot': 'boot-a', 'changed': 200, 'usb': None}
LEGACY_MAPPING = '/dev/ttyUSB0:/dev/cabek-esp32'


@pytest.fixture
def usb_devices(tmp_path, monkeypatch):
    dev = tmp_path / 'dev'
    by_id = dev / 'serial/by-id'
    by_id.mkdir(parents=True)
    sysfs = tmp_path / 'sys'
    driver = tmp_path / 'drivers/cp210x'
    driver.mkdir(parents=True)
    original_stat = Path.stat
    monkeypatch.setattr(serial_hardware, 'DEVICE_ROOT', dev)
    monkeypatch.setattr(serial_hardware, 'TTY_SYSFS', sysfs)

    def stat_device(path, **kwargs):
        details = original_stat(path, **kwargs)
        if path.parent == dev and path.name.startswith(('ttyUSB', 'ttyACM')):
            return SimpleNamespace(st_mode=0o20660, st_rdev=48128,
                                   st_ino=details.st_ino, st_gid=20, st_uid=0,
                                   st_ctime_ns=details.st_ctime_ns)
        return details

    monkeypatch.setattr(Path, 'stat', stat_device)

    def add(name, *, cp210x=False, alias=None):
        node = dev / name
        node.touch()
        if cp210x:
            device = sysfs / name / 'device'
            device.mkdir(parents=True)
            (device / 'driver').symlink_to(driver)
        if alias:
            (by_id / alias).symlink_to(node)
        return node

    return add, by_id


def test_auto_finds_bare_cp2102_and_prefers_it_over_a_different_serial_adapter(usb_devices):
    add, by_id = usb_devices
    esp = add('ttyUSB0', cp210x=True)
    (by_id / 'stale-link').symlink_to(esp.with_name('removed'))
    add('ttyACM0', alias='Other')
    port, ambiguous = serial_hardware.select_serial_port('auto')
    assert port.node == esp
    assert port.alias == esp
    assert not ambiguous


def test_stable_alias_deduplicates_tty_nodes_and_reconnects_after_renumber(usb_devices):
    add, by_id = usb_devices
    esp = add('ttyUSB0', cp210x=True, alias='ESP32')
    path = by_id / 'ESP32'
    assert [port.alias for port in serial_hardware.serial_ports()] == [path]
    previous = serial_hardware.select_serial_port(str(path))[0].signature()
    esp.unlink()
    assert serial_hardware.select_serial_port(str(path)) == (None, False)
    replacement = add('ttyUSB1', cp210x=True)
    path.unlink()
    path.symlink_to(replacement)
    assert serial_hardware.select_serial_port(str(path))[0].signature() != previous


def test_pci_by_path_alias_with_colons_resolves_for_docker(usb_devices):
    add, by_id = usb_devices
    esp = add('ttyUSB0', cp210x=True)
    by_path = by_id.with_name('by-path')
    by_path.mkdir()
    alias = by_path / 'pci-0000:00:14.0-usb-0:2:1.0-port0'
    alias.symlink_to(esp)

    port, ambiguous = serial_hardware.select_serial_port('auto')
    assert not ambiguous
    assert port.alias == alias
    assert port.compose_source == esp


def test_multiple_preferred_adapters_require_explicit_selection(usb_devices):
    add, by_id = usb_devices
    add('ttyUSB0', cp210x=True, alias='ESP-A')
    add('ttyUSB1', cp210x=True, alias='ESP-B')
    assert serial_hardware.select_serial_port('auto') == (None, True)
    assert serial_hardware.select_serial_port(str(by_id / 'ESP-B'))[0].node.name == 'ttyUSB1'


@pytest.mark.parametrize('rootless', [False, True])
def test_rendered_mapping_is_scoped_to_lighting(tmp_path, usb_devices, rootless):
    add, _ = usb_devices
    add('ttyUSB0', cp210x=True, alias='ESP32')
    port = usb_devices[1] / 'ESP32'
    credentials = Configuration(Store(tmp_path)).ensure_credentials()
    revisions = {component.key: {'sha': 'a' * 40} for component in enabled_components()}
    services = render_compose(tmp_path, SiteConfig(), credentials, revisions, rootless=rootless)['services']
    lighting = services['lighting']
    assert lighting['environment']['CABEK_LIGHTS_PORT'] == '/dev/cabek-esp32'
    assert lighting['cap_drop'] == ['ALL']
    assert not lighting.get('privileged')
    assert all('devices' not in service and 'group_add' not in service
               for name, service in services.items() if name != 'lighting')
    if rootless:
        assert lighting['volumes'] == [{'type': 'bind', 'source': str(port),
                                       'target': '/dev/cabek-esp32', 'bind': {'create_host_path': False}}]
        assert 'devices' not in lighting
        assert 'group_add' not in lighting
    else:
        assert lighting['devices'] == [f'{port}:/dev/cabek-esp32:rw']
        assert lighting['group_add'] == ['20']


def installed_station(tmp_path, mapping=None):
    store = Store(tmp_path)
    Configuration(store).ensure_credentials()
    store.write('installed', {'lighting': {'sha': 'a' * 40}})
    store.write('installed-configuration', SiteConfig().model_dump())
    lighting = {'image': 'pinned-release'}
    if mapping:
        lighting.update(devices=[mapping], group_add=['20'])
    store.write('compose', {'name': 'cabek-test', 'services': {'gateway': {},
                                                              'lighting': lighting,
                                                              'backend': {'image': 'untouched'}}})
    return store


def test_reconciliation_covers_missing_mapping_reboot_and_detach(tmp_path, monkeypatch):
    store = installed_station(tmp_path)
    store.write('serial-attachment', SIGNATURE)
    monkeypatch.setattr('manager.serial_devices.attachment_signature', lambda port: SIGNATURE)
    assert needs_attachment(store)
    store = installed_station(tmp_path, LEGACY_MAPPING)
    assert needs_attachment(store)  # Upgrade from a deployment without a real verification.
    store.write('serial-verification', {'signature': SIGNATURE, 'verdict': 'denied'})
    assert not needs_attachment(store)  # Avoid repeated jobs and authorization prompts.
    monkeypatch.setattr('manager.serial_devices.attachment_signature', lambda port: {**SIGNATURE, 'boot': 'boot-b'})
    assert needs_attachment(store)
    monkeypatch.setattr('manager.serial_devices.station_serial_port', lambda *args, **kwargs: (None, False))
    monkeypatch.setattr('manager.serial_devices.attachment_signature', lambda port: None)
    assert needs_attachment(store)
    for blocked_by in ('services-stopped', 'transaction', 'manager-next'):
        store.write(blocked_by, True)
        assert not needs_attachment(store)
        store.write(blocked_by, None)


@pytest.mark.parametrize('failure', [False, True])
def test_recreate_lighting_only_with_safe_fallback(tmp_path, monkeypatch, failure):
    store = installed_station(tmp_path, LEGACY_MAPPING)
    selected = {**SIGNATURE, 'path': '/dev/ttyUSB1', 'source': '/dev/ttyUSB1'}
    monkeypatch.setattr('manager.serial_devices.station_serial_port', lambda *args, **kwargs: (object(), False))
    monkeypatch.setattr('manager.serial_devices.attachment_signature', lambda port: selected)
    monkeypatch.setattr('manager.serial_devices.check_serial_permissions', lambda *args, **kwargs: None)
    monkeypatch.setattr('manager.serial_devices.verify_serial_access', lambda *args: 'accessible')
    monkeypatch.setattr('manager.serial_devices.docker_is_rootless', lambda runner: True)
    monkeypatch.setattr('manager.serial_devices.drain', lambda *args: None)
    monkeypatch.setattr('manager.serial_devices.resume', lambda *args: None)
    monkeypatch.setattr('manager.serial_devices.idle_station', lambda *args: nullcontext())

    class Runner:
        commands = []

        def run(self, command, **kwargs):
            self.commands.append(command[7:])
            if len(self.commands) == 1:
                lighting = store.read('compose')['services']['lighting']
                assert lighting['volumes'][0]['source'] == '/dev/ttyUSB1'
                assert 'group_add' not in lighting
                if failure:
                    raise RuntimeError('Device disappeared')

    runner = Runner()
    attach_serial(store, runner, lambda message: None)
    services = store.read('compose')['services']
    assert services['backend'] == {'image': 'untouched'}
    assert services['lighting']['image'] == 'pinned-release'
    if failure:
        assert services['lighting'] == {'image': 'pinned-release'}
        assert store.read('serial-attachment') is None
        assert len(runner.commands) == 2
    else:
        assert store.read('serial-attachment') == selected
        assert len(runner.commands) == 1
    assert not needs_attachment(store)
    assert all(command[-1] == 'lighting' and '--force-recreate' in command and '--no-deps' in command
               for command in runner.commands)


def test_start_without_hardware_removes_stale_mapping_but_keeps_lighting(tmp_path, monkeypatch):
    store = installed_station(tmp_path, LEGACY_MAPPING)
    monkeypatch.setattr('manager.serial_devices.station_serial_port', lambda *args, **kwargs: (None, False))
    monkeypatch.setattr('manager.serial_devices.attachment_signature', lambda port: None)
    runner = SimpleNamespace(run=lambda *args, **kwargs: None)
    start_lighting(store, runner, SiteConfig(), lambda message: None)
    assert store.read('compose')['services']['lighting'] == {'image': 'pinned-release'}
    assert not needs_attachment(store)


def test_hardware_check_reports_container_permissions(tmp_path, usb_devices, monkeypatch):
    add, _ = usb_devices
    add('ttyUSB0', cp210x=True)
    store = installed_station(tmp_path)
    config = SiteConfig()
    runner = SimpleNamespace(run=lambda *args, **kwargs: 'cabek-serial:denied\n')
    monkeypatch.setattr('manager.serial_devices.check_serial_permissions', lambda *args, **kwargs: None)
    assert 'Waiting for Docker' in lighting_hardware(config, store)['message']
    start_lighting(store, runner, config, lambda message: None, rootless=True)
    denied = lighting_hardware(config, store)
    assert denied['state'] == 'attention'
    assert denied['action'] == 'authorize'
    assert 'Docker serial access denied' in denied['message']
    runner.run = lambda *args, **kwargs: 'cabek-serial:accessible\n'
    start_lighting(store, runner, config, lambda message: None, rootless=True)
    assert lighting_hardware(config, store)['state'] == 'detected'
    assert lighting_hardware(config, store, running=False)['state'] == 'attention'


def test_bare_tty_selection_follows_usb_identity_when_number_is_reused(tmp_path, usb_devices, monkeypatch):
    add, _ = usb_devices
    first = add('ttyUSB0', cp210x=True)
    identity = ['10c4', 'ea60', 'port-1', 'cabek']
    identities = {'ttyUSB0': identity}
    monkeypatch.setattr(serial_hardware.SerialPort, 'usb_identity', lambda port: identities[port.node.name])
    config = SiteConfig.model_construct(serial_device=str(first))
    store = Store(tmp_path)
    assert serial_hardware.station_serial_port(config, store, remember=True)[0].node == first
    second = add('ttyUSB1', cp210x=True)
    identities.update(ttyUSB0=['10c4', 'ea60', 'port-2', 'other'], ttyUSB1=identity)
    assert serial_hardware.station_serial_port(config, store)[0].node == second
    second.unlink()
    assert serial_hardware.station_serial_port(config, store) == (None, False)
