"""Read the operator's private GitHub credential without exporting it.

Depends on the Linux file ownership boundary and python-dotenv.
"""
import os
from pathlib import Path
import stat
from io import StringIO

from dotenv import dotenv_values


def github_token():
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = config_home / "cabek-ai-manager" / ".env"
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ""
    except OSError:
        raise ValueError(f"Cannot read {path}. Use an owner-only regular .env file.") from None

    with os.fdopen(descriptor, encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError(f"Set {path} to mode 0600 and own it as the Manager user.")
        try:
            content = stream.read(8193)
        except (UnicodeError, OSError):
            raise ValueError(f"Cannot read GitHub credentials from {path}.") from None
    token = dotenv_values(stream=StringIO(content), interpolate=False).get("CABEK_GITHUB_TOKEN")
    if len(content) > 8192 or not token or len(token) > 4096 or any(character.isspace() for character in token):
        raise ValueError(f"Set CABEK_GITHUB_TOKEN in {path}.")
    return token
