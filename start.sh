#!/usr/bin/env bash
# Bootstrap the local manager API; depends on Python 3.11+, Docker, and GitHub access.
set -euo pipefail
unset CABEK_GITHUB_TOKEN
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
case "${1:-}" in
    --reset|--uninstall) exec python3 -m manager.cleanup "$@" ;;
esac
source ./system_setup.sh
provision_system
if [[ "${CABEK_NEW_DOCKER_GROUP:-0}" == 1 ]]; then
    command -v sg >/dev/null 2>&1 || { printf 'Log out and back in to activate Docker group access.\n' >&2; exit 1; }
    printf -v launch_command '%q ' "$PWD/start.sh" "$@"
    exec sg docker -c "$launch_command"
fi
exec "$CABEK_SYSTEM_PYTHON" bootstrap.py "$@"
