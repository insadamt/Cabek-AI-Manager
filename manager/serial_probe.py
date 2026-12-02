"""Verify the configured ESP32 can be opened by the real lighting container user.

Depends on the existing Python lighting image and its managed device mapping.
Open once during reconciliation and send no data or serial configuration commands.
"""
from manager.serial_hardware import CONTAINER_PORT
from manager.system import compose_command

PROBE = """\
import errno, fcntl, os, stat, sys, termios
path, device = sys.argv[1], int(sys.argv[2])
errors = {errno.EACCES: 'denied', errno.EPERM: 'denied', errno.ENOENT: 'missing',
          errno.ENODEV: 'missing', errno.ENXIO: 'missing', errno.EBUSY: 'busy',
          errno.EAGAIN: 'busy'}

def matches(info):
    return stat.S_ISCHR(info.st_mode) and info.st_rdev == device

def verify():
    if not matches(os.stat(path)):
        return 'missing'
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not matches(os.fstat(fd)):
            return 'missing'
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        termios.tcgetattr(fd)
        return 'accessible'
    finally:
        os.close(fd)

try:
    print('cabek-serial:' + verify())
except (OSError, termios.error) as error:
    print('cabek-serial:' + errors.get(error.args[0], 'io-error'))
"""


def verify_serial_access(store, runner, signature):
    try:
        result = runner.run(compose_command(store, 'exec', '-T', 'lighting', 'python', '-c',
                                           PROBE, CONTAINER_PORT, str(signature['device'])),
                            timeout=10, quiet=True)
    except (OSError, RuntimeError):
        return 'container-unavailable'
    verdicts = [line.removeprefix('cabek-serial:') for line in result.splitlines()
                if line.startswith('cabek-serial:')]
    return verdicts[0] if len(verdicts) == 1 else 'container-unavailable'
