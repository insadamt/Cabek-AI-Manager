"""Inventory only Manager-owned filesystem paths for offline station cleanup.

Depends on saved Compose bind mounts, station settings and Linux mount information.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil

from manager.installation import WRITABLE_DIRECTORIES


MANAGED_MOUNTS = {name: f"/data/{name}" for name in WRITABLE_DIRECTORIES}
MANAGED_MOUNTS.update({"ocr-models": "/models", "ocr-output": "/app/output"})

STATE_TREES = ("sources", "manager-envs", "backups")
STATE_FILES = (
    "configuration", "installed-configuration", "credentials", "compose", "candidate-compose",
    "installed", "updates", "job", "transaction", "correction", "imports", "pricing-client",
    "real-operation-configured", "serial-attachment", "services-stopped", "deployment-engine",
    "manager-active", "manager-next", "manager-previous",
    "serial-selection", "serial-permission", "serial-verification",
)


@dataclass(frozen=True)
class LocalPaths:
    erase: tuple[Path, ...]
    prune_empty: tuple[Path, ...]
    retain: tuple[Path, ...]


def bind_sources(definition):
    for service in definition.get("services", {}).values():
        for mount in service.get("volumes", []):
            if isinstance(mount, str):
                source, _, target = mount.partition(":")
                if source.startswith("/"):
                    yield Path(source.replace("$$", "$")), target.split(":", 1)[0]
            elif isinstance(mount, dict) and mount.get("type") == "bind":
                yield Path(mount["source"]), mount["target"]


def station_mounts(definition):
    for source, target in bind_sources(definition):
        if MANAGED_MOUNTS.get(source.name) == target or (source.name, target) == ("runtime", "/state"):
            yield source


def existing_mounts():
    return tuple(
        Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), line.split()[4]))
        for line in Path("/proc/self/mountinfo").read_text().splitlines()
    )


def validate_root(root, checkout):
    if root != root.resolve() or root in (Path("/"), Path.home()) or root in checkout.parents or root == checkout:
        raise ValueError(f"Unsafe Manager state directory: {root}")
    if checkout in root.parents and root != checkout / ".local":
        if root.relative_to(checkout).parts[0] in (".git", ".venv", "manager", "deploy", "tests", "docs"):
            raise ValueError(f"Unsafe Manager state directory: {root}")
    if (root / ".git").exists():
        raise ValueError(f"Manager state points to a Git checkout: {root}")
    if root.exists() and (not root.is_dir() or root.stat().st_uid != os.getuid()):
        raise ValueError(f"The Manager state must be a directory owned by the station user: {root}")


def inventory_paths(checkout, root, store, definitions, uninstall):
    default_data = root / "data"
    targets = {root / name for name in STATE_TREES}
    targets.update(root / (name + ".json") for name in STATE_FILES)
    targets.update(default_data / name for name in WRITABLE_DIRECTORIES)
    data_roots = {default_data}
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    protected = {config_home / "cabek-ai-manager"}
    for definition in definitions:
        managed = set(station_mounts(definition))
        for source, target in bind_sources(definition):
            if source in managed:
                data_roots.add(source.parent)
                targets.add(source)
            elif target.startswith("/imports/custom-"):
                protected.add(source)
    for setting in ("configuration", "installed-configuration"):
        config = store.read(setting, {})
        protected.update(Path(path) for path in config.get("dataset_paths", []))
    if root != checkout / ".local" and root.is_dir() and not definitions:
        known = any((root / f"{name}.json").exists() for name in (
            "configuration", "installed-configuration", "job", "manager-active", "cleanup-plan",
        ))
        if not known and any(os.path.lexists(path) for path in targets):
            raise ValueError(f"Cannot verify Manager ownership of custom state directory {root}.")
    for state in ("transaction", "correction"):
        backup = (store.read(state) or {}).get("backup")
        if backup:
            path = Path(backup)
            if not path.is_relative_to(root / "backups"):
                protected.add(path)
    for data in data_roots:
        recovery = data / "recovery"
        if recovery.is_dir() and not recovery.is_symlink():
            targets.update(
                entry for entry in recovery.iterdir()
                if re.fullmatch(r"[0-9a-f]{32}", entry.name)
                and (entry.is_symlink() or (entry.is_dir() and set(item.name for item in entry.iterdir()) <= set(WRITABLE_DIRECTORIES)))
            )
    if uninstall:
        targets.add(checkout / ".venv")

    existing = tuple(sorted(path for path in targets if os.path.lexists(path)))
    validate_targets(existing, checkout, root, protected)
    reject_nested_checkouts(existing)
    prunable = {root, default_data, *(data / "recovery" for data in data_roots)}
    retained = {
        entry for parent in data_roots | {root} if parent.is_dir() and not parent.is_symlink()
        for entry in parent.iterdir()
        if entry not in targets and entry not in prunable and entry.name not in ("cleanup-plan.json", "operation.lock")
    }
    return LocalPaths(existing, tuple(sorted(prunable, key=lambda path: (-len(path.parts), path))), tuple(sorted(retained)))


def validate_targets(targets, checkout, root, protected):
    mounts = existing_mounts()
    protected = {path.resolve() for path in protected}
    for path in targets:
        in_checkout = path.is_relative_to(checkout) and not path.is_relative_to(root) and path != checkout / ".venv"
        if in_checkout or path in checkout.parents or path == checkout or path != path.resolve():
            raise ValueError(f"Unsafe cleanup path: {path}")
        if path.stat().st_uid != os.getuid():
            raise ValueError(f"Cleanup path is owned by another user: {path}")
        if any(mount.is_relative_to(path) for mount in mounts):
            raise ValueError(f"Unmount filesystems inside {path} before cleanup.")
        if any(other != path and path.is_relative_to(other) for other in targets):
            raise ValueError(f"Overlapping cleanup path: {path}")
        if any(item.is_relative_to(path) or path.is_relative_to(item) for item in protected):
            raise ValueError(f"Cleanup path overlaps a retained dataset or backup: {path}")


def reject_nested_checkouts(targets):
    def fail(error):
        raise error

    for path in targets:
        if path.is_dir():
            for parent, directories, files in os.walk(path, onerror=fail):
                if ".git" in directories or ".git" in files:
                    raise ValueError(f"Cleanup would remove a Git checkout inside {parent}.")


def remove_local_path(path):
    # rmtree does not follow symlinks inside a tree. The inventory rejects symlink targets.
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
