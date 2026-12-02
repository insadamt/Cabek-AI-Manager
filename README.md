# Cabek AI Manager

Install, configure, run, and update the complete Cabek station on one Ubuntu/Linux PC.
Manager owns the Docker recipes, configuration, update gateway, and private state;
application repositories retain their original source and startup workflows.
On Ubuntu, startup can install missing Python 3.11+, venv, Docker Engine,
Compose, Buildx, and polkit tools using apt.

## Start

```bash
git clone https://github.com/insadamt/Cabek-AI-Manager.git
cd Cabek-AI-Manager
./start.sh
```

On first launch, `./start.sh` installs missing Ubuntu packages and asks for sudo
only when system changes are needed. A new Docker installation adds the operator
to the `docker` group, which grants root-equivalent access. Existing Docker
installations and their daemon settings are retained. Network access and enabled
Ubuntu package repositories are required. See [system setup](docs/system-provisioning.md).

The launcher checks the selected Manager environment against its pinned dependencies
on each start and repairs missing or outdated packages automatically. Repair requires
access to the configured Python package source; retry after restoring access if it fails.
Station configuration and data are retained.

Open **http://localhost:8179**. Set up GitHub access on the station, then import
existing station settings or enter the NVR, ESP32, and Shelly settings. Select
**Install ecosystem**.

Every application is included: Cabek backend, Cabek frontend, Tiandy cameras,
ESP32 lighting, E-Constat OCR, and AutoEstimate backend with MariaDB and Nginx.
AutoEstimate Scrapper, its separate frontend, and legacy Streamlit remain excluded.
There is no Manager demo profile or application-selection switch.

Disconnected hardware remains configured and its application stays installed.
Runtime health and physical readiness are reported separately. A detected USB
device does not prove that LEDs respond; verify actual output on the station.
Auto detection prefers a CP210x device and can use `/dev/ttyUSB*` or
`/dev/ttyACM*` when udev has no alias. If the selection is ambiguous, choose the
ESP32's `/dev/serial/by-id/` or `/dev/serial/by-path/` entry. Approve the
station's administrator prompt during setup or use **Allow ESP32 access** in the
ESP32 connection card. Manager verifies a real serial open in Docker and reuses
the approved permissions on reconnect. See the
[ESP32 deployment report and station checklist](docs/esp32-deployment.md).

Application and API ports default to **8180** and **8181**. Private configuration,
credentials, exact source archives, backups, and station data live under `.local/`.
A custom data directory can be selected before installation. Existing dotenv
settings are read without modifying their files. Leave the NVR password blank
to retain it.

## GitHub access

In **Configuration**, enter the station's GitHub personal access token and select
**Validate and save token**. Grant the token read access to the contents and releases
of every repository listed in `manager/catalog.py`, including Manager itself.
Manager authenticates the token and checks each published stable release and source
archive before saving it. Installation is blocked until validation succeeds and
checks access again before deployment. Expired, revoked, or underprivileged tokens
must be replaced using the same form. A failed replacement leaves the previous token
untouched. Connection failures also require a successful retry.

Manager stores the token in `.local/.env` (or `$CABEK_MANAGER_HOME/.env`) with mode
`0600`; it stays outside application settings and backups and survives Manager
updates, reset, and uninstall. Only the station operator should have access to this
directory. Remove `.local/.env` manually if you want to delete the saved token. GitHub CLI is not required.
Historical backups from older versions may contain retired credentials; revoke them
after validating their replacements.

## Reset or uninstall

Stop Manager using its terminal or service. Open an interactive terminal in the
checkout, use the same Docker context and `CABEK_MANAGER_HOME` as the installed
station, then choose one command:

```bash
./start.sh --reset
./start.sh --uninstall
```

Both commands preview what they will erase and require the exact confirmation
shown. They permanently erase the station database, dossiers, settings, local
backups, downloaded revisions, and other Manager-owned data. Copy anything you
want to retain to a separate location before confirming. Uninstall also removes
the launcher's `.venv`. Both preserve the Git checkout, host GitHub credentials,
and shared system tools. If cleanup is interrupted, run the same command again.
Run `./start.sh` after cleanup to set up a fresh station.

## Updates

Only **published stable semantic-version releases** produce update notices.
Commits, plain tags, drafts, and prereleases do not. **Update All** checks the
entire ecosystem and installs each application's latest published version.

Manager builds before interruption, closes new writes at its own gateway, waits
for accepted native work, backs up data, and replaces containers. It uses the
apps' existing APIs and locks; no application management endpoints are required.
Failed deployments restore the previous stack and data. Manager self-updates use
the host bootstrap and a prepared environment, retaining the installation state.

AutoEstimate initializes through its existing migrations, canonical seeders,
`api:token:create`, and `observations:import`. Saved credentials and completed
imports are retained across repeated setup and updates.

## Development checks

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q
node --check manager/web/app.js
```

See [architecture and acceptance checks](docs/architecture.md). Tests and deployment
recipes belong to Manager. Run original application regression tests without
editing their repositories. Physical capture and lighting checks require connected
hardware; simulated unit-test inputs do not establish station readiness.

## Private demo dossiers and additive imports

Native private administration, secure password initialization, sample storage, guarded E-Constat imports, backup/recovery, validation and the stable-release deployment order are documented in [the consolidated technical report](docs/private-demo-system.md). Deployment recipes remain owned by Manager.

## Rootless Docker and installation recovery

Manager detects Rootless Docker using the daemon security options before rendering
Compose. Its Manager-owned Python services use container UID/GID `0:0` **only in
rootless mode**, where namespace UID 0 maps to the unprivileged host Docker user.
On a conventional Docker daemon the services retain the host UID/GID. This lets
OCR create `/models/model` and `/app/output/api_uploads`, and lets the backend
secure `/data/private-demo` with mode 0700 without granting world-write access.
Do not apply `chmod 777` to private station directories.

The installer removes only this project's application containers, with namespace
consumers before their gateway, and retains the existing MariaDB container and
named volume. A scoped initializer repairs writable ownership and verifies the
daemon's actual host mapping; application containers drop all capabilities.
Health checks use quoted `CMD-SHELL` Python programs and cover all nine services.
Backups include OCR models and are validated before rollback. See the
[deployment audit, verification matrix and safe upgrade procedure](docs/deployment-audit-2026-11.md).

This change requires a newly published stable Manager release and an updated
host Manager process before a station can use it. A successful unit test does
not replace an end-to-end installation on both rootless and rootful Docker.
