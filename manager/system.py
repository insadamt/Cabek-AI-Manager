"""Inspect local prerequisites and Docker state without changing existing projects.

Depends on the host Docker socket, GitHub credentials, and Linux serial devices.
Only the manager's explicitly named Compose project is controlled.
"""
import json
from pathlib import Path
import platform
import socket

from manager.serial_hardware import serial_ports


def preflight(runner, check_github):
    checks = []
    for name, command in (("docker", ["docker", "info", "--format", "{{.ServerVersion}}"]),
                          ("compose", ["docker", "compose", "version", "--short"]),
                          ("buildx", ["docker", "buildx", "version"])):
        try:
            text = runner.run(command, timeout=15, quiet=True).strip()
            checks.append({"name": name, "ok": True, "detail": text})
        except (RuntimeError, OSError) as error:
            checks.append({"name": name, "ok": False, "detail": str(error) + (". Check the Docker daemon and operator access." if name == "docker" else ". Install or repair the Docker " + name + " plugin.")})
    try:
        detail = check_github()
        checks.append({"name": "github", "ok": True, "detail": detail})
    except (ValueError, RuntimeError, OSError) as error:
        checks.append({"name": "github", "ok": False, "detail": str(error)})
    checks.append({"name": "linux", "ok": platform.system() == "Linux", "detail": platform.system()})
    return {"ready": all(item["ok"] for item in checks), "checks": checks,
            "serial_devices": [str(port.alias) for port in serial_ports()]}


def docker_is_rootless(runner):
    """Detect rootless Docker via the daemon's security options, not host UID.

    In rootless Docker, container UID 0 maps to the unprivileged daemon owner;
    container UID equal to the host user's UID maps to a subordinate host UID.
    """
    raw = runner.run(["docker", "info", "--format", "{{json .SecurityOptions}}"],
                     timeout=15, quiet=True).strip()
    if not raw:
        raise RuntimeError('Docker returned empty security options; cannot determine rootless mode.')
    try:
        options = json.loads(raw)
    except ValueError:
        raise RuntimeError("Docker returned invalid security options; cannot determine rootless mode.") from None
    if not isinstance(options, list) or not all(isinstance(option, str) for option in options):
        raise RuntimeError("Docker returned unexpected security options; cannot determine rootless mode.")
    return "name=rootless" in options


def loopback_addresses():
    try:
        interfaces = Path('/proc/net/if_inet6').read_text().splitlines()
    except OSError:
        interfaces = []
    ipv6_loopback = any(line.split()[0] == '0' * 31 + '1' for line in interfaces if line.strip())
    return ('127.0.0.1', '::1') if ipv6_loopback else ('127.0.0.1',)


def require_free_ports(config):
    for address in loopback_addresses():
        family = socket.AF_INET6 if ':' in address else socket.AF_INET
        for port in (config.app_port, config.api_port):
            with socket.socket(family) as listener:
                try:
                    listener.bind((address, port))
                except OSError:
                    raise ValueError(f"Port {port} is already in use or unavailable on {address}. Choose a free port in setup.") from None


def compose_command(store, *arguments):
    project = store.read("compose", {}).get("name", "cabek-ai-manager")
    return ["docker", "compose", "--project-name", project, "--file", str(store.root / "compose.json"), *arguments]


def service_status(store, runner):
    if not (store.root / "compose.json").exists():
        return []
    output = runner.run(compose_command(store, "ps", "--all", "--format", "json"), timeout=20, quiet=True)
    if not output.strip():
        return []
    if output.lstrip().startswith("["):
        return json.loads(output)
    return [json.loads(line) for line in output.splitlines() if line.strip()]
