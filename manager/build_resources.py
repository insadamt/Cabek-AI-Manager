"""Choose conservative build parallelism and check local build storage capacity.

Depends on Docker's reported data root, Linux memory limits, and available CPUs.
"""
import os
from pathlib import Path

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
    from manager.disk_preflight import build_capacity
    return build_capacity(runner, root)
