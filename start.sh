#!/usr/bin/env bash
# Bootstrap the local manager API; depends on Python 3.11+ and venv.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
source ./system_setup.sh
provision_system
if [[ "${CABEK_NEW_DOCKER_GROUP:-0}" == 1 ]]; then
    command -v sg >/dev/null 2>&1 || { printf 'Log out and back in to activate Docker group access.\n' >&2; exit 1; }
    printf -v launch_command '%q ' "$PWD/start.sh" "$@"
    exec sg docker -c "$launch_command"
fi
exec "$CABEK_SYSTEM_PYTHON" bootstrap.py "$@"
