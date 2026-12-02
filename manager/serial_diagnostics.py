"""Distinguish ESP32 discovery, Docker forwarding and process permissions.

The container probe uses metadata and access checks without opening the serial port.
"""
from manager.serial_hardware import CONTAINER_PORT, mapped_serial_source, select_serial_port
from manager.system import compose_command


def lighting_hardware(config, store, runner):
    name = 'ESP32 lighting'
    port, ambiguous = select_serial_port(config.serial_device)
    if ambiguous:
        return {'name': name, 'state': 'attention',
                'message': 'Multiple USB serial devices found. Select the ESP32 using its stable device path.'}
    if not port:
        if config.serial_device in ('', 'auto'):
            message = 'No USB serial device detected. Reconnect the ESP32 with a USB data cable.'
        else:
            message = f'{config.serial_device} is unavailable. Reconnect the ESP32 or check the saved device path.'
        return {'name': name, 'state': 'disconnected', 'message': message}
    if store is None:
        return {'name': name, 'state': 'detected', 'message': f'{port.alias} detected on the host.'}
    service = store.read('compose', {}).get('services', {}).get('lighting', {})
    if mapped_serial_source(service) != str(port.compose_source):
        return {'name': name, 'state': 'attention',
                'message': f'{port.alias} detected. Docker mapping pending. Check the ESP32 job or use Start services.'}
    probe = """import os, stat, sys
path = sys.argv[1]
try:
    info = os.stat(path)
    if stat.S_ISCHR(info.st_mode) and info.st_rdev == int(sys.argv[2]):
        print('accessible' if os.access(path, os.R_OK | os.W_OK) else 'denied')
    else:
        print('missing')
except FileNotFoundError:
    print('missing')
except PermissionError:
    print('denied')
"""
    try:
        result = runner.run(compose_command(store, 'exec', '-T', 'lighting', 'python', '-c', probe,
                                           CONTAINER_PORT, str(port.details.st_rdev)), timeout=10, quiet=True)
    except (RuntimeError, OSError):
        return {'name': name, 'state': 'attention',
                'message': 'Lighting container unavailable. Use Start services and check the Manager job log.'}
    verdict = result.splitlines()[-1].strip() if result.strip() else ''
    if verdict == 'denied':
        rootless = any(isinstance(mount, dict) and mount.get('target') == CONTAINER_PORT
                       for mount in service.get('volumes', []))
        fix = (f'Run sudo ./setup-serial-permissions.sh {port.node} on the station and reconnect the ESP32.'
               if rootless else f'Check the owner, group and read/write mode on {port.node}, then reconnect the ESP32.')
        return {'name': name, 'state': 'attention', 'message': f'Docker serial access denied. {fix}'}
    if verdict != 'accessible':
        return {'name': name, 'state': 'attention',
                'message': 'ESP32 device missing or stale inside Docker. Reconnect the ESP32, then check the Manager job log.'}
    return {'name': name, 'state': 'detected',
            'message': 'ESP32 accessible inside Docker. Test the lights in Cabek.'}
