#!/usr/bin/env bash
# Provision missing Ubuntu packages for Manager; depends on apt and sudo when needed.
set -euo pipefail

find_python() {
    local candidate
    for candidate in python3 python3.14 python3.13 python3.12 python3.11; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
            command -v "$candidate"
            return 0
        fi
    done
    return 1
}

venv_works() {
    local temporary status=0
    temporary=$(mktemp -d)
    "$1" -m venv "$temporary/env" >/dev/null 2>&1 || status=$?
    rm -rf -- "$temporary"
    return "$status"
}

provision_system() {
    local python='' version='' fresh_docker=0 package venv_ok=0
    local -a packages=() elevate=()
    local docker_pending=".venv/.docker-install-pending"
    [[ ! -e "$docker_pending" ]] || fresh_docker=1
    python=$(find_python) || true
    if [[ -z "$python" ]]; then
        if [[ -r /etc/os-release ]] && ( . /etc/os-release; [[ "${VERSION_ID:-}" == 22.04 ]] ); then
            packages+=(python3.11 python3.11-venv)
        else
            packages+=(python3 python3-venv)
        fi
    elif venv_works "$python"; then
        venv_ok=1
    else
        version=$("$python" -c 'import sys; print("%s.%s" % sys.version_info[:2])')
        packages+=("python${version}-venv")
    fi
    if ! command -v docker >/dev/null 2>&1; then
        packages+=(docker.io docker-compose-v2 docker-buildx)
        fresh_docker=1
    else
        local compose_package=docker-compose-v2 buildx_package=docker-buildx
        if command -v dpkg-query >/dev/null 2>&1 && dpkg-query -W -f='${Status}' docker-ce-cli 2>/dev/null | grep -Fxq 'install ok installed'; then
            compose_package=docker-compose-plugin
            buildx_package=docker-buildx-plugin
        fi
        docker compose version >/dev/null 2>&1 || packages+=("$compose_package")
        docker buildx version >/dev/null 2>&1 || packages+=("$buildx_package")
    fi

    if ! command -v pkexec >/dev/null 2>&1 && [[ -r /etc/os-release ]] &&
        ( . /etc/os-release; [[ "${ID:-}" == ubuntu ]] ); then
        packages+=(pkexec)
    fi

    if ((${#packages[@]})); then
        if [[ ! -r /etc/os-release ]] || ! ( . /etc/os-release; [[ "${ID:-}" == ubuntu ]] ); then
            printf 'Missing system dependencies: %s. Automatic installation requires Ubuntu.\n' "${packages[*]}" >&2
            return 1
        fi
        command -v apt-get >/dev/null 2>&1 || { printf 'apt-get is required to install system dependencies.\n' >&2; return 1; }
        if (( EUID != 0 )); then
            command -v sudo >/dev/null 2>&1 || { printf 'sudo is required to install system dependencies.\n' >&2; return 1; }
            elevate=(sudo)
        fi
        if (( fresh_docker )); then
            mkdir -p -- .venv
            : > "$docker_pending"
        fi
        printf 'Installing missing Ubuntu packages: %s\n' "${packages[*]}"
        "${elevate[@]}" apt-get update
        "${elevate[@]}" apt-get install -y --no-remove --no-upgrade "${packages[@]}"
    fi
    python=$(find_python) || { printf 'Python 3.11 or newer is unavailable after installation.\n' >&2; return 1; }
    (( venv_ok )) || venv_works "$python" || { printf 'Python venv is unavailable for %s. Check its Ubuntu package.\n' "$python" >&2; return 1; }
    for package in docker; do
        command -v "$package" >/dev/null 2>&1 || { printf '%s is unavailable after installation.\n' "$package" >&2; return 1; }
    done
    docker compose version >/dev/null || return 1
    docker buildx version >/dev/null || return 1
    if (( fresh_docker )) && (( EUID != 0 )); then
        local operator
        operator=$(id -un)
        if ! id -nG "$operator" | tr ' ' '\n' | grep -Fxq docker; then
            printf 'Adding %s to the docker group (this grants root-equivalent access).\n' "$operator"
            if ((${#elevate[@]} == 0)); then
                command -v sudo >/dev/null 2>&1 || { printf 'sudo is required to configure Docker access.\n' >&2; return 1; }
                elevate=(sudo)
            fi
            "${elevate[@]}" usermod -aG docker "$operator"
        fi
        if ! id -nG | tr ' ' '\n' | grep -Fxq docker; then
            CABEK_NEW_DOCKER_GROUP=1
        fi
    fi
    if (( fresh_docker )); then
        rm -f -- "$docker_pending"
    fi
    CABEK_SYSTEM_PYTHON=$python
}
