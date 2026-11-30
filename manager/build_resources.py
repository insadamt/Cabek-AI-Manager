"""Choose conservative build parallelism and check local build storage capacity.

Depends on Docker's reported data root, Linux memory limits, and available CPUs.
"""
import os
from pathlib import Path
import shutil

GIB = 1024 ** 3
MINIMUM_FREE = 8 * GIB


def available_memory():
    memory = os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_AVPHYS_PAGES')
    for path in (Path('/sys/fs/cgroup/memory.max'), Path('/sys/fs/cgroup/memory/memory.limit_in_bytes')):
        try:
            value = path.read_text().strip()
            if value != 'max':
                limit = int(value)
                usage_path = path.with_name('memory.current' if path.name == 'memory.max' else 'memory.usage_in_bytes')
                try:
                    limit -= int(usage_path.read_text().strip())
                except (OSError, ValueError):
                    pass
                memory = min(memory, max(0, limit))
        except (OSError, ValueError):
            continue
    return memory


def build_parallelism():
    try:
        cpus = len(os.sched_getaffinity(0))
    except AttributeError:
        cpus = os.cpu_count() or 1
    return max(1, min(4, cpus // 2, available_memory() // (4 * GIB)))


def check_build_capacity(runner, root):
    docker_root = runner.run(['docker', 'info', '--format', '{{.DockerRootDir}}'], timeout=15, quiet=True).strip()
    if not docker_root or not Path(docker_root).is_dir():
        raise RuntimeError('Cannot check Docker build storage at its reported data root; verify Docker is local and accessible.')
    for label, path, minimum in (('Manager', Path(root), MINIMUM_FREE), ('Docker', Path(docker_root), MINIMUM_FREE), ('temporary files', Path(os.environ.get('TMPDIR', '/tmp')), GIB)):
        try:
            free = shutil.disk_usage(path).free
        except OSError as error:
            raise RuntimeError(f'Cannot check {label} storage at {path}: {error}') from error
        if free < minimum:
            raise RuntimeError(f'Insufficient {label} storage at {path}: {free / GIB:.1f} GiB free; at least {minimum // GIB} GiB is required before building.')
