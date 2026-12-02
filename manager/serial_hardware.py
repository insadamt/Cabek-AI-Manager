"""Discover Linux serial devices and grant only the lighting container access.

Discovery depends on devtmpfs, udev aliases and the USB serial driver in sysfs.
"""
from dataclasses import dataclass
from pathlib import Path
from os import major, minor, stat_result
import re
import stat


DEVICE_ROOT = Path('/dev')
TTY_SYSFS = Path('/sys/class/tty')
UDEV_DATA = Path('/run/udev/data')
USB_TTY = re.compile(r'tty(?:USB|ACM)[0-9]+')
USB_PROPERTIES = ('ID_VENDOR_ID', 'ID_MODEL_ID', 'ID_PATH', 'ID_SERIAL_SHORT')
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

    def usb_identity(self):
        try:
            number = self.details.st_rdev
            lines = (UDEV_DATA / f"c{major(number)}:{minor(number)}").read_text(errors="replace").splitlines()
        except OSError:
            return None
        properties = dict(line[2:].split('=', 1) for line in lines if line.startswith('E:') and '=' in line)
        vendor, product, path, serial = (properties.get(key, '') for key in USB_PROPERTIES)
        if (re.fullmatch(r'[a-fA-F0-9]{4}', vendor) and re.fullmatch(r'[a-fA-F0-9]{4}', product)
                and re.fullmatch(r'[a-zA-Z0-9_.:+-]+', path) and re.fullmatch(r'[a-zA-Z0-9_.:+-]*', serial)):
            return [vendor, product, path, serial]
        return None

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
                'owner': self.details.st_uid, 'mode': stat.S_IMODE(self.details.st_mode),
                'changed': self.details.st_ctime_ns, 'boot': boot}


def serial_port(path):
    try:
        node = path.resolve(strict=True)
        if node.parent != DEVICE_ROOT or not USB_TTY.fullmatch(node.name):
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


def select_serial_port(setting, *, identity=None):
    if identity:
        candidates = [port for port in serial_ports() if port.usb_identity() == identity]
        return (candidates[0] if len(candidates) == 1 else None), len(candidates) > 1
    if setting not in ('', 'auto'):
        return serial_port(Path(setting)), False
    ports = serial_ports()
    candidates = [port for port in ports if port.is_cp210x] or ports
    return (candidates[0] if len(candidates) == 1 else None), len(candidates) > 1


def station_serial_port(config, store, *, remember=False):
    setting = config.serial_device
    raw_node = Path(setting)
    if store is None or raw_node.parent != DEVICE_ROOT or not USB_TTY.fullmatch(raw_node.name):
        return select_serial_port(setting)
    saved = store.read('serial-selection') or {}
    identity = saved.get(setting)
    if identity:
        return select_serial_port(setting, identity=identity)
    port, ambiguous = select_serial_port(setting)
    if port and remember and (identity := port.usb_identity()):
        # A tty number can be inherited by another adapter after a disconnect.
        store.write('serial-selection', {**saved, setting: identity})
        port, ambiguous = select_serial_port(setting, identity=identity)
    return port, ambiguous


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
