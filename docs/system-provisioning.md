# Ubuntu system provisioning

This describes how the host launcher installs missing dependencies and preserves
existing installations. It depends on Ubuntu apt repositories, network access,
sudo for system changes, and the selected user's Docker context.

On startup, Manager checks Python 3.11 or newer and verifies that it can create a
virtual environment. On Ubuntu 22.04 it selects Python 3.11 when the default is
too old; it does not replace the system Python. It checks GitHub CLI, Docker,
Compose V2 and Buildx, then installs only missing Ubuntu packages. Apt removal
and upgrades of already installed packages are disabled. A conflicting package or
unavailable repository causes installation to stop with apt's error; resolve the
conflict or enable the appropriate Ubuntu repositories and retry.

When Manager installs Docker itself, it adds the current operator to the `docker`
group and activates that group for the launcher. **Docker group membership grants
root-equivalent access.** If group activation is unavailable, sign out and back in.
Manager does not alter group membership or daemon configuration for an existing
Docker installation. If an existing Docker daemon is inaccessible, use Manager's
requirements check to diagnose the selected context and permissions. Installing
GitHub CLI does not authenticate it: run `gh auth login` or configure the host
credential described in the README.

An interrupted package or Docker group setup can be retried with `./start.sh`.
The launcher retains existing station data, containers, images, volumes, Docker
configuration and credentials. The package manager may start a newly installed
Docker service. Installing packages needs internet access and enabled Ubuntu
repositories; Python package repair also needs access to its configured index.

## Verification and manual checklist

Automated tests simulate a fresh machine, package and group failures, retry,
existing Docker installations and idempotent startup without host changes. They
also exercise Python dependency repair separately. They do not validate apt,
systemd, or Docker on a real Ubuntu installation.

- [ ] On a disposable fresh Ubuntu station with an administrator account, run
      `./start.sh`; confirm the sudo prompt, packages, and Manager startup.
- [ ] Confirm `docker info`, `docker compose version`, `docker buildx version`,
      and `gh --version` work as the operator; sign in to GitHub separately.
- [ ] Run `./start.sh` again and verify no package installation or sudo prompt.
- [ ] Interrupt installation, restore connectivity, and retry.
- [ ] On a separate system with an existing Docker installation, verify its
      context, configuration, containers and volumes remain unchanged.
