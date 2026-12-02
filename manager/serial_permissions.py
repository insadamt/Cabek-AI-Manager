"""Authorize persistent ESP32 permissions through the local desktop.

Depends on the selected local Docker socket, udev and the OS polkit agent.
The only elevated command receives a validated USB identity and the caller UID.
"""
import os
from pathlib import Path
import stat

from manager.commands import CommandFailure
from manager.serial_hardware import station_serial_port

PKEXEC = Path('/usr/bin/pkexec')
SETUP_HELPER = Path(__file__).resolve().parents[1] / 'setup-serial-permissions.sh'


def docker_permission_scope(runner, *, rootless):
    endpoint = None if os.environ.get('DOCKER_CONTEXT') else os.environ.get('DOCKER_HOST')
    if not endpoint:
        endpoint = runner.run(['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'],
                              timeout=15, quiet=True).strip()
    if not endpoint.startswith('unix:///'):
        raise ValueError('Select a local Docker context to provision the station’s ESP32.')
    socket = Path(endpoint.removeprefix('unix://'))
    info = socket.stat()
    if not stat.S_ISSOCK(info.st_mode):
        raise ValueError('The selected Docker socket is unavailable. Check the station Docker context.')
    if os.getuid() == 0:
        raise ValueError('Run Manager as the station operator to authorize ESP32 access.')
    if rootless and info.st_uid != os.getuid():
        raise ValueError('Open Manager as the station user who owns the rootless Docker socket.')
    return [str(socket), info.st_uid, rootless]


def check_serial_permissions(store, runner, port, *, rootless, authorize=False):
    identity = port.usb_identity()
    message = 'Reconnect the ESP32. Linux has not reported its USB identity.'
    if not identity:
        return message
    try:
        scope = docker_permission_scope(runner, rootless=rootless)
    except (RuntimeError, OSError, ValueError) as error:
        return str(error) if isinstance(error, ValueError) else 'Check that the station’s local Docker socket is available.'
    previous = store.read('serial-permission') or {}
    same_target = previous.get('identity') == identity and previous.get('scope') == scope

    try:
        checked = runner.run([SETUP_HELPER, 'check', port.node, *identity], timeout=10, quiet=True)
        verification = store.read('serial-verification') or {}
        repair = (authorize and verification.get('verdict') in ('denied', 'mapping-failed')
                  and (verification.get('signature') or {}).get('usb') == identity)
        if checked.strip() == 'rule-present' and not repair:
            message = None
        elif not authorize:
            message = (previous.get('message') if same_target else None) or 'Allow ESP32 access and approve the administrator prompt.'
        elif not PKEXEC.is_file():
            message = 'System authorization is unavailable. Open Manager in a desktop session with polkit, then retry.'
        else:
            runner.log('Approve the station’s administrator prompt for ESP32 access.')
            result = runner.run([PKEXEC, '--disable-internal-agent', SETUP_HELPER, 'apply', port.node, *identity],
                                cwd='/', timeout=300, quiet=True)
            message = None if result.strip().splitlines()[-1:] == ['rule-applied'] else 'USB permission setup did not finish. Retry in Manager.'
    except CommandFailure as error:
        if error.returncode == 126:
            message = 'Administrator authorization was cancelled. Select Allow ESP32 access to retry.'
        elif error.returncode == 127:
            message = 'Authorization failed. Sign in to the station desktop with an administrator and retry.'
        else:
            message = (str(error).strip().splitlines() or ['USB permission setup failed. Reconnect and retry.'])[-1]
    except (RuntimeError, OSError):
        message = 'ESP32 permission setup could not finish. Reconnect the ESP32 and retry in Manager.'

    status = {'identity': identity, 'scope': scope, 'message': message}
    if status != previous:
        store.write('serial-permission', status)
    return message


def prepare_serial_permissions(store, runner, config, *, rootless, log):
    port, _ = station_serial_port(config, store, remember=True)
    if port and (message := check_serial_permissions(store, runner, port, rootless=rootless, authorize=True)):
        log(message)
