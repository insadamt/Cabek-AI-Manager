"""Discover Linux serial devices and grant only the lighting container access.

Discovery depends on devtmpfs, udev aliases and the USB serial driver in sysfs.
"""
from dataclasses import dataclass
from pathlib import Path
from os import stat_result
import stat


DEVICE_ROOT = Path('/dev')
TTY_SYSFS = Path('/sys/class/tty')
BOOT_ID = Path('/proc/sys/kernel/random/boot_id')
CONTAINER_PORT = '/dev/cabek-esp32'


@dataclass(frozen=True)
class SerialPort:
    alias: Path
    node: Path
    details: stat_result

    @property
    def is_cp210x(self):
        driver = TTY_SYSFS / self.node.name / 'device/driver'
        try:
            return driver.resolve(strict=True).name == 'cp210x'
        except (OSError, RuntimeError):
            return False

    @property
    def compose_source(self):
        # Docker's device syntax reserves colons, which commonly appear in by-path aliases.
        return self.node if ':' in str(self.alias) else self.alias

    def signature(self):
        try:
            boot = BOOT_ID.read_text().strip()
        except OSError:
            boot = None
        return {'path': str(self.node), 'source': str(self.compose_source), 'device': self.details.st_rdev,
                'inode': self.details.st_ino, 'group': self.details.st_gid,
                'owner': self.details.st_uid, 'mode': stat.S_IMODE(self.details.st_mode), 'boot': boot}


def serial_port(path):
    try:
        node = path.resolve(strict=True)
        if not node.is_relative_to(DEVICE_ROOT) or ':' in str(node):
            return None
        details = node.stat()
    except (OSError, RuntimeError):
        return None
    if stat.S_ISCHR(details.st_mode):
        return SerialPort(path, node, details)
    return None


def serial_ports():
    patterns = ('serial/by-id/*', 'serial/by-path/*', 'ttyUSB*', 'ttyACM*')
    ports = {}
    for pattern in patterns:
        for path in sorted(DEVICE_ROOT.glob(pattern)):
            port = serial_port(path)
            if port:
                ports.setdefault(port.node, port)
    return list(ports.values())


def select_serial_port(setting):
    if setting not in ('', 'auto'):
        return serial_port(Path(setting)), False
    ports = serial_ports()
    candidates = [port for port in ports if port.is_cp210x] or ports
    return (candidates[0] if len(candidates) == 1 else None), len(candidates) > 1


def serial_mapping(service, signature, *, rootless):
    managed_volumes = [mount for mount in service.get('volumes', [])
                       if not (isinstance(mount, dict) and mount.get('target') == CONTAINER_PORT)]
    updated = {key: value for key, value in service.items() if key not in ('devices', 'group_add', 'volumes')}
    if signature:
        source = signature['source']
        if rootless:
            # Bind the original node at the API's fixed path and retain its host permissions.
            managed_volumes.append({'type': 'bind', 'source': source, 'target': CONTAINER_PORT,
                                    'bind': {'create_host_path': False}})
        else:
            updated['devices'] = [f'{source}:{CONTAINER_PORT}:rw']
            updated['group_add'] = [str(signature['group'])]
    if managed_volumes:
        updated['volumes'] = managed_volumes
    return updated


def mapped_serial_source(service):
    for mapping in service.get('devices', []):
        parts = mapping.split(':')
        if len(parts) >= 2 and parts[1] == CONTAINER_PORT:
            return parts[0].replace('$$', '$')
    for mount in service.get('volumes', []):
        if isinstance(mount, dict) and mount.get('target') == CONTAINER_PORT:
            return mount['source'].replace('$$', '$')
    return None
