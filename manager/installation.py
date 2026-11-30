"""Coordinate host Manager processes with offline cleanup using Linux file locks."""
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import stat


WRITABLE_DIRECTORIES = ("dossiers", "runtime", "ocr-output", "ocr-models", "demo-photos", "private-demo")
OWNERSHIP_LABEL = "io.cabek.manager.installation"


def installation_id(root):
    return hashlib.sha256(os.fsencode(Path(root).resolve())).hexdigest()


def installation_home(checkout):
    return Path(os.environ.get("CABEK_MANAGER_HOME") or checkout / ".local").absolute()


@contextmanager
def exclusive_lock(path, busy_message, *, create=True):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        descriptor = os.open(path, flags | (os.O_CREAT if create else 0), 0o600)
    except FileNotFoundError:
        if create:
            raise
        yield
        return
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError(f"Unsafe Manager lock: {path}")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(busy_message) from None
        yield
    finally:
        os.close(descriptor)


def host_lock(root, role, *, create=True):
    # Keep the lock inode outside the directory that cleanup removes.
    root = Path(root).resolve()
    name = f".cabek-{installation_id(root)[:16]}-{role}.lock"
    return exclusive_lock(root.parent / name, "Stop Cabek AI Manager before continuing.", create=create)


def require_cleanup_finished(root):
    if (Path(root) / "cleanup-plan.json").exists():
        raise ValueError("Station cleanup is incomplete. Run the same reset or uninstall command again.")
