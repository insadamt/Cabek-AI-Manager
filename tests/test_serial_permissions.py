"""Exercise ESP32 authorization, persistent rule generation and a real tty open.

Uses fake udev/package commands and an isolated pseudo-terminal. The host rule
directory and OS authorization service are never changed by these tests.
"""
import fcntl
import os
from pathlib import Path
import pty
import shutil
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from manager import serial_permissions, serial_probe
from manager.commands import CommandFailure
from manager.storage import Store


IDENTITY = ['10c4', 'ea60', 'pci-0000:00:14.0-usb-0:2:1.0', 'cabek-esp32']
NODE = Path('/dev/ttyUSB0')


class PermissionRunner:
    def __init__(self, *, outcome='rule-applied', installed=False):
        self.outcome = outcome
        self.installed = installed
        self.commands = []
        self.logged = []

    def log(self, message):
        self.logged.append(message)

    def run(self, arguments, **options):
        self.commands.append(arguments)
        if arguments[1] == 'check':
            return 'rule-present\n' if self.installed else 'rule-required\n'
        if isinstance(self.outcome, Exception):
            raise self.outcome
        self.installed = True
        return 'package progress\n' + self.outcome + '\n'


@pytest.fixture
def permission_ports(tmp_path, monkeypatch):
    authority = tmp_path / 'pkexec'
    authority.touch()
    monkeypatch.setattr(serial_permissions, 'PKEXEC', authority)
    monkeypatch.setattr(serial_permissions, 'docker_permission_scope',
                        lambda runner, *, rootless: ['/run/docker.sock', 1000 if rootless else 0, rootless])
    return SimpleNamespace(node=NODE, usb_identity=lambda: IDENTITY), authority


@pytest.mark.parametrize('rootless', [False, True])
def test_only_explicit_authorization_installs_a_scoped_rule(tmp_path, permission_ports, rootless):
    port, authority = permission_ports
    store = Store(tmp_path / 'station')
    runner = PermissionRunner()
    check = serial_permissions.check_serial_permissions
    assert 'administrator prompt' in check(store, runner, port, rootless=rootless)
    assert len(runner.commands) == 1
    assert check(store, runner, port, rootless=rootless, authorize=True) is None
    assert runner.commands[2] == [authority, '--disable-internal-agent', serial_permissions.SETUP_HELPER,
                                  'apply', NODE, *IDENTITY]
    port.node = NODE.with_name('ttyUSB7')
    assert check(store, runner, port, rootless=rootless) is None
    assert check(store, runner, port, rootless=rootless, authorize=True) is None
    assert sum(command[0] == authority for command in runner.commands) == 1


@pytest.mark.parametrize(('code', 'detail'), [(126, 'cancelled'), (127, 'station desktop')])
def test_cancelled_or_unavailable_authorization_remains_actionable(tmp_path, permission_ports, code, detail):
    port, authority = permission_ports
    store = Store(tmp_path / 'station')
    runner = PermissionRunner(outcome=CommandFailure('polkit did not authorize', code))
    check = serial_permissions.check_serial_permissions
    assert detail in check(store, runner, port, rootless=True, authorize=True)
    assert detail in check(store, runner, port, rootless=True)
    assert sum(command[0] == authority for command in runner.commands) == 1
    runner.outcome = 'rule-applied'
    assert check(store, runner, port, rootless=True, authorize=True) is None


def test_repair_reapplies_present_rule_only_after_docker_denial(tmp_path, permission_ports):
    port, authority = permission_ports
    store = Store(tmp_path / 'station')
    store.write('serial-verification', {'signature': {'usb': IDENTITY}, 'verdict': 'denied'})
    runner = PermissionRunner(installed=True)
    check = serial_permissions.check_serial_permissions
    assert check(store, runner, port, rootless=True) is None
    assert check(store, runner, port, rootless=True, authorize=True) is None
    assert sum(command[0] == authority for command in runner.commands) == 1


def test_rootless_permission_scope_follows_selected_socket_owner(monkeypatch):
    endpoint = '/run/user/1234/docker.sock'
    socket_details = SimpleNamespace(st_uid=1234, st_mode=stat.S_IFSOCK | 0o660)
    monkeypatch.setenv('DOCKER_HOST', 'ssh://remote')
    monkeypatch.setenv('DOCKER_CONTEXT', 'station')
    monkeypatch.setattr(serial_permissions, 'Path', lambda path: SimpleNamespace(stat=lambda: socket_details))
    monkeypatch.setattr(serial_permissions.os, 'getuid', lambda: socket_details.st_uid)
    runner = SimpleNamespace(run=lambda *args, **kwargs: f'unix://{endpoint}\n')
    assert serial_permissions.docker_permission_scope(runner, rootless=True)[1:] == [1234, True]
    monkeypatch.setattr(serial_permissions.os, 'getuid', lambda: 5678)
    with pytest.raises(ValueError, match='owns the rootless Docker socket'):
        serial_permissions.docker_permission_scope(runner, rootless=True)
    monkeypatch.delenv('DOCKER_CONTEXT')
    with pytest.raises(ValueError, match='local Docker context'):
        serial_permissions.docker_permission_scope(runner, rootless=False)


@pytest.mark.parametrize(('change', 'expected'), [('none', 'accessible'), ('wrong-device', 'missing'),
                                                  ('permission', 'denied'), ('locked', 'busy')])
def test_container_program_opens_real_tty_and_distinguishes_errors(change, expected):
    with_patched_open = """\
import errno, os
def denied(*args, **kwargs):
    raise PermissionError(errno.EACCES, 'Permission denied')
os.open = denied
"""
    master, slave = pty.openpty()
    try:
        if change == 'locked':
            fcntl.flock(slave, fcntl.LOCK_EX | fcntl.LOCK_NB)
        number = os.fstat(slave).st_rdev + (change == 'wrong-device')
        program = (with_patched_open if change == 'permission' else '') + serial_probe.PROBE
        result = subprocess.check_output([sys.executable, '-c', program, os.ttyname(slave), str(number)], text=True)
        assert result.strip() == f'cabek-serial:{expected}'
    finally:
        os.close(slave)
        os.close(master)


def test_probe_requires_unambiguous_docker_verdict(tmp_path):
    store = Store(tmp_path)
    runner = SimpleNamespace(run=lambda *args, **kwargs: 'Compose progress\ncabek-serial:denied\n')
    assert serial_probe.verify_serial_access(store, runner, {'device': 1}) == 'denied'
    runner.run = lambda *args, **kwargs: 'cabek-serial:denied\ncabek-serial:accessible'
    assert serial_probe.verify_serial_access(store, runner, {'device': 1}) == 'container-unavailable'


def test_udev_helper_installs_once_and_reloads_only_the_selected_tty(tmp_path):
    def stub(name, code):
        command = commands / name
        command.write_text('#!/bin/bash\n' + code + '\n')
        command.chmod(0o755)
        return command

    commands = tmp_path / 'bin'
    commands.mkdir()
    rules = tmp_path / 'rules.d'
    rules.mkdir()
    events = tmp_path / 'events'
    sysfs = tmp_path / 'sys/devices/pci/tty'
    sysfs.mkdir(parents=True)
    stubs = f'printf "%s\\n" "$*" >> {events}'
    stub('udevadm', stubs + f'''
if [[ $1 == info ]]; then
    printf '%s\\n' DEVPATH=/devices/pci/tty ID_VENDOR_ID={IDENTITY[0]} ID_MODEL_ID={IDENTITY[1]} \\
        ID_PATH={IDENTITY[2]} ID_SERIAL_SHORT={IDENTITY[3]}
fi''')
    uid = os.getuid() or 1000
    acl = stub('setfacl', 'exit 0')
    acl_reader = stub('getfacl', f'printf "user:{uid}:rw-\\n"')
    helper = serial_permissions.SETUP_HELPER.read_text()
    helper = (helper.replace('export PATH=', f'export PATH={commands}:')
              .replace('(( EUID == 0 ))', 'true')
              .replace('^/dev/tty(USB|ACM)[0-9]+$', '^/dev/null$')
              .replace('/etc/udev/rules.d', str(rules))
              .replace('/sys$device_path', f'{tmp_path}/sys$device_path')
              .replace('/usr/bin/setfacl', str(acl))
              .replace('/usr/bin/getfacl', str(acl_reader))
              .replace("'0:644'", f"'{os.getuid()}:644'"))
    script = tmp_path / 'setup.sh'
    script.write_text(helper)
    args = ['/bin/bash', '-p', str(script), 'apply', '/dev/null', *IDENTITY]
    env = dict(os.environ, PKEXEC_UID=str(uid))
    rejected = subprocess.run(args[:-1] + ['replacement'], env=env, capture_output=True, text=True)
    assert rejected.returncode != 0 and 'identity changed' in rejected.stderr
    assert not list(rules.glob('*.rules'))
    unauthorized = subprocess.run(args, env=dict(env, PKEXEC_UID=''), capture_output=True, text=True)
    assert unauthorized.returncode and 'Administrator authorization' in unauthorized.stderr
    assert not list(rules.glob('*.rules'))
    assert subprocess.check_output(args, env=env, text=True).strip() == 'rule-applied'
    rule, = rules.glob('*.rules')
    inode = rule.stat().st_ino
    assert subprocess.check_output(args, env=env, text=True).strip() == 'rule-applied'
    assert list(rules.glob('*.rules')) == [rule] and rule.stat().st_ino == inode
    text = rule.read_text()
    assert all(value in text for value in IDENTITY)
    assert 'MODE:="0660"' in text and f'-m u:{uid}:rw $devnode' in text
    assert events.read_text().splitlines().count(f'trigger --action=change {sysfs}') == 2
    if shutil.which('udevadm') and 'verify' in subprocess.check_output(['udevadm', '--help'], text=True):
        subprocess.run(['udevadm', 'verify', str(rule)], check=True)
