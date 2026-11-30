"""Validate and repair Manager environments without changing station data.

Depends on Python's standard library, pip, and the selected revision's pinned requirements.
"""
import importlib
import importlib.metadata
from pathlib import Path
import subprocess
import sys


IMPORT_NAMES = {
    "pydantic-core": "pydantic_core", "annotated-types": "annotated_types",
    "annotated-doc": "annotated_doc", "typing-extensions": "typing_extensions",
    "typing-inspection": "typing_inspection", "opentelemetry-api": "opentelemetry",
    "python-dotenv": "dotenv",
}


def dependencies_healthy(requirements):
    for line in requirements.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, required = line.partition("==")
        if not separator:
            raise ValueError(f"Expected a pinned dependency: {line}")
        try:
            if importlib.metadata.version(name) != required:
                return False
            importlib.import_module(IMPORT_NAMES.get(name, name.replace("-", "_")))
        except (importlib.metadata.PackageNotFoundError, ImportError, OSError):
            return False
    return True


def prepare_environment(source, python):
    requirements = source / "requirements.txt"
    environment = python.parent.parent
    pending = environment / ".setup-pending"
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True)
    check = [str(python), str(Path(__file__).resolve()), "--check", str(requirements)]
    if not pending.exists() and subprocess.run(check, check=False).returncode == 0:
        return
    pending.touch()
    print(f"Repairing Manager dependencies in {environment}...", flush=True)
    subprocess.run([str(python), "-m", "ensurepip", "--upgrade"], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--force-reinstall", "-r", str(requirements)], check=True)
    subprocess.run(check, check=True)
    pending.unlink()


if __name__ == "__main__":
    try:
        raise SystemExit(0 if dependencies_healthy(Path(sys.argv[2])) else 1)
    except (ValueError, OSError):
        raise SystemExit(1) from None
