#!/usr/bin/env bash
# Bootstrap the local manager API; depends on Python 3.11+ and venv.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
exec python3 bootstrap.py "$@"
