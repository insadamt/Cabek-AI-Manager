"""Keep the local manager available across its own published-release updates.

Depends on system Python and the installation lock. Each published Manager
revision uses the same private station state with its own Python environment.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import urlopen
from manager.installation import host_lock, installation_home, require_cleanup_finished
from dependency_setup import prepare_environment
from manager.credential_compatibility import supports_station_credentials


ROOT = Path(__file__).resolve().parent
STATE_HOME = installation_home(ROOT)


def read(name):
    path = STATE_HOME / (name + ".json")
    return json.loads(path.read_text()) if path.exists() else None


def main():
    STATE_HOME.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with host_lock(STATE_HOME, "launcher"):
        require_cleanup_finished(STATE_HOME)
        prepare_launcher()
        return run_manager()


def prepare_launcher():
    prepare_environment(ROOT, ROOT / ".venv/bin/python")


def run_manager():
    STATE_HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    initial = {"source": str(ROOT), "python": str(ROOT / ".venv/bin/python")}
    while True:
        active = read("manager-active") or initial
        if active["source"] != initial["source"] and not supports_station_credentials(active["source"]):
            restore_previous(initial)
            active = initial
        previous = active
        pending = STATE_HOME / "manager-next.json"
        candidate_update = pending.exists()
        if candidate_update:
            (STATE_HOME / "manager-previous.json").write_text(json.dumps(previous))
            pending.replace(STATE_HOME / "manager-active.json")
            active = read("manager-active")
            if not supports_station_credentials(active["source"]):
                restore_previous(previous)
                continue
        try:
            if active["source"] != initial["source"] or active["python"] != initial["python"]:
                prepare_environment(Path(active["source"]), Path(active["python"]))
        except (OSError, subprocess.CalledProcessError):
            if not candidate_update:
                raise
            restore_previous(previous)
            continue
        environment = dict(os.environ, CABEK_MANAGER_HOME=str(STATE_HOME), CABEK_MANAGER_BOOTSTRAP="1")
        process = subprocess.Popen([active["python"], "-m", "manager", *sys.argv[1:]],
                                   cwd=active["source"], env=environment)
        if not candidate_update:
            code = process.wait()
            if code == 42 and pending.exists():
                continue
            return code
        port = 8179
        if "--port" in sys.argv:
            port = int(sys.argv[sys.argv.index("--port") + 1])
        healthy = False
        for _ in range(60):
            if process.poll() is not None:
                break
            try:
                with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
                    payload = json.load(response)
                    healthy = payload["version"] == active["revision"]["tag"].lstrip("v")
                if healthy:
                    break
            except OSError:
                pass
            time.sleep(1)
        if not healthy:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)
            restore_previous(previous)
            continue
        code = process.wait()
        if code == 42 and pending.exists():
            continue
        return code


def restore_previous(previous):
    (STATE_HOME / "manager-active.json").write_text(json.dumps(previous))
    installed = read("installed") or {}
    if previous.get("revision"):
        installed["manager"] = previous["revision"]
    else:
        installed.pop("manager", None)
    (STATE_HOME / "installed.json").write_text(json.dumps(installed))
    print("The new manager did not become healthy. Restoring the previous manager.", flush=True)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None
