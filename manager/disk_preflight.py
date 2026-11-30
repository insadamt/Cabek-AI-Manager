"""Check free space on filesystems used by downloads, builds and station data.

Depends on the local Docker data root, Manager state, temporary files and data path.
"""
from pathlib import Path
import shutil
import tempfile

GIB = 1024 ** 3


def existing_ancestor(path):
    path = Path(path).absolute()
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def require_space(label, path, minimum):
    path = Path(path)
    try:
        free = shutil.disk_usage(existing_ancestor(path)).free
    except OSError as error:
        raise RuntimeError(f'Cannot check {label} storage at {path}: {error}. Check the mount and permissions.') from error
    if free < minimum:
        raise RuntimeError(f'Insufficient {label} storage at {path}: {free / GIB:.1f} GiB free; reserve at least {minimum / GIB:.1f} GiB. Free space or select another storage location, then retry.')
    return f'{free / GIB:.1f} GiB free at {path} (reserve {minimum / GIB:.1f} GiB)'


def download_capacity(root):
    return require_space('source download', root, 2 * GIB)


def data_capacity(data):
    return require_space('station data and OCR models', data, 2 * GIB)


def build_capacity(runner, root):
    docker_root = runner.run(['docker', 'info', '--format', '{{.DockerRootDir}}'], timeout=15, quiet=True).strip()
    if not docker_root or not Path(docker_root).is_dir():
        raise RuntimeError('Cannot check Docker build storage at its reported data root. Use an accessible local Docker daemon and retry.')
    return [require_space('source and build state', root, 2 * GIB),
            require_space('Docker build', docker_root, 8 * GIB),
            require_space('temporary output', tempfile.gettempdir(), GIB)]


def backup_capacity(root, data):
    import os
    from manager.runtime_storage import WRITABLE_DIRECTORIES
    size = 0
    def fail(error):
        raise error
    try:
        for name in WRITABLE_DIRECTORIES:
            directory_root = Path(data) / name
            if not directory_root.exists():
                continue
            for directory, _, files in os.walk(directory_root, followlinks=False, onerror=fail):
                for filename in files:
                    path = Path(directory) / filename
                    if not path.is_symlink():
                        size += path.stat().st_size
    except OSError as error:
        raise RuntimeError(f'Cannot estimate backup size at {data}: {error}. Check station data permissions and retry.') from error
    return [require_space('backup destination', root, size + GIB),
            require_space('temporary database dump', tempfile.gettempdir(), GIB)]
