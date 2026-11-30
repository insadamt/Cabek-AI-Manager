# GitHub authentication and storage preflight

This report explains the post-install authentication failure and the safeguards
for Manager updates and storage checks. It depends on the launcher, private
station state, Docker Compose, and published Manager source archives.

## Cause and recovery

The checkout reports version 0.3.3, but contains changes newer than the published
`v0.3.3` archive. Previously, a successful installation queued that archive as
an update solely because its version matched. The published revision reads the
old configuration token or GitHub CLI, not the private `.env` token. The token
file survives; the restarted Manager can nevertheless report GitHub failure.
The exact affected station was not inspected, so this is a reproduced code path,
not confirmation that every authentication failure has this cause.

With this fix, the same-version archive does not replace the running Manager.
A different published revision must declare `GITHUB_CREDENTIAL_FORMAT = 1` in
`manager/github_credentials.py` to indicate that it reads the private station
credential format. Incompatible revisions are rejected before deployment changes.
When upgrading from the older settings format, Manager moves a valid legacy
token into the private file before removing the old copies. If that file is
unsafe or invalid, the legacy value is retained until the credential is repaired.
The fixed checkout launcher also detects an already-active incompatible revision
and returns to the checkout. Install this fix in the launcher's checkout and
restart `./start.sh` with the original operator and `CABEK_MANAGER_HOME`; the
saved token remains in that same private state directory. Check its owner and
mode 0600 if Manager reports a file permission error. Avoid copying the token
into command lines, logs, or configuration files. Releases of Manager must retain
the declaration only while honoring the format and the shared state directory.

GitHub 401, 403, 404, connectivity, and missing stable release failures now retain
their distinct cause and recovery guidance. A failed replacement retains the
old token. Release polling errors do not invalidate a previously validated token;
installation still revalidates access. GitHub can revoke access independently.

## Capacity checks

Requirements check the actual filesystem for each operation: 2 GiB at the source
and Manager state location for downloads/build state, 8 GiB at Docker's reported
local data root for builds, 1 GiB at the Python temporary directory, and 2 GiB
at the configured station data location for models and runtime data. Update
backup checks reserve the current uncompressed managed data size plus 1 GiB at
the backup destination, and 1 GiB for the temporary database dump. These are
conservative minimums, not guarantees: image sizes, archive expansion, SQL dump
size, compression, concurrent use, and future data growth vary. Missing data
directories are checked against their nearest existing ancestor; a later mount
change can change the filesystem. The backup estimate does not measure the live
SQL database, which can require additional space. Docker storage must be locally
accessible for a reliable check; remote Docker roots cannot be measured here.
No data, image, container, or volume is deleted by these checks.

## Verification and manual checklist

Automated tests use synthetic credentials and temporary station state. They
exercise the published-format mismatch, same-version handoff, compatible and
incompatible updates, launcher rollback, token preservation, redacted API errors,
individual GitHub failures, and filesystem-specific capacity checks. A real
station token, live GitHub authentication, actual Docker builds, and the target
station's filesystems were not tested here.

- [ ] Update the launcher's checkout and restart with the original account and
      state directory; confirm the saved token validates without re-entering it.
- [ ] Validate a replacement token, then try an expired token, missing repository
      access, and disconnected network; confirm the message names the cause and
      the previous token remains usable.
- [ ] On a disposable station, test a compatible Manager update and an
      incompatible candidate; verify no token, database, container, or station
      file is lost.
- [ ] Put source state, Docker, temporary files, and station data on separate
      filesystems; constrain each in turn and check the named path and recovery
      instructions before deployment.
- [ ] Test an update with representative production-sized station data and SQL;
      ensure enough additional space remains for a complete validated backup.
