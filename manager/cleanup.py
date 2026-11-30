"""Preview and erase one Cabek installation from the terminal.

Depends only on system Python, the local Docker CLI and saved installation state.
The Git checkout and host GitHub credentials survive both cleanup modes.
"""
import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import re
import subprocess
import sys

from manager.cleanup_docker import DockerInventory, LocalDocker, inventory_docker, remove_docker_resources
from manager.cleanup_paths import STATE_FILES, LocalPaths, inventory_paths, remove_local_path, validate_root
from manager.installation import exclusive_lock, host_lock, installation_home
from manager.storage import Store


JOURNAL = "cleanup-plan"
DEFAULT_PROJECT = "cabek-ai-manager"


@dataclass(frozen=True)
class CleanupPreview:
    project: str
    engine: str
    docker: DockerInventory
    local: LocalPaths

    def has_targets(self):
        return bool(self.local.erase or self.docker.containers or self.docker.networks
                    or self.docker.volumes or self.docker.images)


def require_old_manager_stopped(root):
    # Releases that predate host locks still expose their command and state home to their owner.
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            if process.stat().st_uid != os.getuid():
                continue
            arguments = (process / "cmdline").read_bytes().split(b"\0")
            manager_module = any(arguments[index:index + 2] == [b"-m", b"manager"] for index in range(1, len(arguments)))
            bootstrap = len(arguments) > 1 and Path(os.fsdecode(arguments[1])).name == "bootstrap.py"
            if not (manager_module or bootstrap):
                continue
            working_directory = (process / "cwd").resolve(strict=True)
            if bootstrap and not (working_directory / "manager" / "__main__.py").is_file():
                continue
            environment = (process / "environ").read_bytes().split(b"\0")
            variable = next((entry.split(b"=", 1)[1] for entry in environment
                             if entry.startswith(b"CABEK_MANAGER_HOME=")), None)
            home = (working_directory / os.fsdecode(variable)).resolve() if variable else working_directory / ".local"
            if home == root:
                raise ValueError("Stop the running Cabek AI Manager process or service before cleanup.")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue


@contextmanager
def station_locks(root, *, create):
    with ExitStack() as stack:
        for role in ("launcher", "server"):
            stack.enter_context(host_lock(root, role, create=create))
        stack.enter_context(exclusive_lock(
            root / "operation.lock", "Wait for the active station operation before cleanup.", create=False,
        ))
        require_old_manager_stopped(root)
        yield


def load_definitions(store):
    definitions = tuple(store.read(name) for name in ("compose", "candidate-compose") if (store.root / f"{name}.json").exists())
    projects = {definition.get("name") for definition in definitions}
    if len(projects) > 1 or any(not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) for name in projects):
        raise ValueError("Cannot identify one saved Docker project for this installation.")
    return definitions, next(iter(projects), DEFAULT_PROJECT)


def preview_cleanup(checkout, root, docker, uninstall):
    validate_root(root, checkout)
    for name in (*STATE_FILES, JOURNAL):
        path = root / f"{name}.json"
        if os.path.lexists(path) and (path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid()):
            raise ValueError(f"Unsafe Manager state file: {path}")
    store = Store(root, create=False)
    journal = store.read(JOURNAL, {})
    mode = "uninstall" if uninstall else "reset"
    if journal and journal["mode"] != mode:
        raise ValueError(f"Finish the interrupted cleanup with --{journal['mode']}.")
    recorded_engine = store.read("deployment-engine", {})
    if any(state and state["engine"] != docker.engine for state in (journal, recorded_engine)):
        raise ValueError("Select the Docker engine originally used by this station.")
    definitions, project = load_definitions(store)
    if journal:
        if definitions and project != journal["project"]:
            raise ValueError("The Docker project changed during cleanup.")
        project = journal["project"]
    docker_plan = inventory_docker(docker, project, root, definitions, journal.get("resources", []))
    if (store.read("installed") and not (recorded_engine or journal)
            and not (docker_plan.containers or docker_plan.networks or docker_plan.volumes)):
        raise ValueError("Cannot verify the Docker engine of this older installation. Select its original context.")
    local = inventory_paths(checkout, root, store, definitions, uninstall)
    return CleanupPreview(project, docker.engine, docker_plan, local)


def display_preview(preview, uninstall):
    print(f"{'Uninstall' if uninstall else 'Reset'} Docker project {preview.project}")
    print(f"Containers: {len(preview.docker.containers)} · Networks: {len(preview.docker.networks)}"
          f" · Volumes: {len(preview.docker.volumes)} · Images: {len(preview.docker.images)}")
    for kind, resources in (("Network", preview.docker.networks), ("Volume", preview.docker.volumes)):
        for name, _ in resources:
            print(f"  {kind}: {name}")
    for path in preview.local.erase:
        print(f"  Erase: {path}")
    for path in preview.local.retain:
        print(f"  Keep: {path}")
    for tag in preview.docker.retained_images:
        print(f"  Keep shared image: {tag}")
    print("The Git checkout and GitHub sign-in will be kept.")


def execute_cleanup(root, docker, preview, uninstall):
    store = Store(root)
    previous = store.read(JOURNAL, {}).get("resources", [])
    proof = [list(item) for item in sorted({tuple(item) for item in previous + preview.docker.resource_proof()})]
    store.write(JOURNAL, {"project": preview.project, "engine": docker.engine, "resources": proof,
                          "mode": "uninstall" if uninstall else "reset"})
    remove_docker_resources(docker, preview.docker)
    definitions, _ = load_definitions(store)
    remaining = inventory_docker(docker, preview.project, root, definitions, proof)
    if remaining.containers or remaining.networks or remaining.volumes or remaining.images:
        raise ValueError("Docker resources changed during cleanup. Review the remaining inventory.")

    # Preserve ownership definitions until all persistent directories are removed.
    paths = sorted(preview.local.erase, key=lambda path: (not path.is_dir(), path))
    for path in paths:
        if os.path.lexists(path):
            if path != path.resolve():
                raise ValueError(f"Cleanup path changed: {path}")
            remove_local_path(path)
    for directory in preview.local.prune_empty:
        if directory != root:
            remove_empty_directory(directory)
    (root / "operation.lock").unlink(missing_ok=True)
    (root / (JOURNAL + ".json")).unlink()
    remove_empty_directory(root)
    print(f"Cleanup complete: removed {len(preview.docker.containers)} containers, "
          f"{len(preview.docker.volumes)} volumes and {len(preview.local.erase)} local paths.")
    for path in preview.local.retain:
        print(f"Kept: {path}")
    print("The checkout and GitHub sign-in were kept. Run ./start.sh for fresh setup.")


def remove_empty_directory(directory):
    try:
        directory.rmdir()
    except OSError as error:
        if error.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
            raise


def confirm_cleanup(project, uninstall):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Open an interactive terminal to confirm station data deletion.")
    confirmation = f"{'UNINSTALL' if uninstall else 'RESET'} {project}"
    return input(f"Type {confirmation} to permanently erase the listed data: ").strip() == confirmation


def main():
    parser = argparse.ArgumentParser(description="Erase the local Cabek ecosystem")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--reset", action="store_true")
    modes.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    checkout = Path(__file__).resolve().parents[1]
    return run_cleanup(checkout, installation_home(checkout), args.uninstall)


def run_cleanup(checkout, root, uninstall):
    try:
        validate_root(root, checkout)
        with station_locks(root, create=False):
            first = preview_cleanup(checkout, root, LocalDocker(), uninstall)
        display_preview(first, uninstall)
        if not first.has_targets() and not (root / (JOURNAL + ".json")).exists():
            print("No Cabek installation resources to remove.")
            return 0
        if not confirm_cleanup(first.project, uninstall):
            print("Cancelled. No station data was changed.")
            return 1
        with station_locks(root, create=True):
            docker = LocalDocker()
            current = preview_cleanup(checkout, root, docker, uninstall)
            if current != first:
                raise ValueError("The cleanup inventory changed. Run the command again to review it.")
            execute_cleanup(root, docker, current, uninstall)
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\nCleanup stopped. If removal started, run the same command to continue.", file=sys.stderr)
        return 1
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError) as error:
        print(f"Cleanup did not complete: {error}", file=sys.stderr)
        if (root / (JOURNAL + ".json")).exists():
            print("Resolve the issue and run the same command to continue.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
