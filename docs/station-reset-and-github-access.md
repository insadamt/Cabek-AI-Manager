# Station reset, uninstall, and GitHub access

This report records the new cleanup commands, the GitHub credential boundary, and verification. It depends on the Linux host launcher, local Docker and Compose labels, saved station paths, and published GitHub releases.

## Operator commands

Stop the Manager process or service. From the checkout, use the same operator account, Docker context, and `CABEK_MANAGER_HOME` used for installation.

| Command | Removes | Keeps |
| --- | --- | --- |
| `./start.sh --reset` | Station containers, verified networks and volumes, eligible Cabek images, settings, managed data, local backups, and downloaded source and Manager revisions. | Checkout, launcher Python environment, and station GitHub token. |
| `./start.sh --uninstall` | The reset targets and the checkout's launcher Python environment. | Checkout and station GitHub token. |

The confirmation is `RESET <project>` or `UNINSTALL <project>`. Both commands stop at the preview or fail closed when they cannot verify ownership. After a confirmed failure, rerun the same command. A pending cleanup blocks normal startup until it is finished.

Cleanup removes only the recorded Cabek project and the Manager-owned paths associated with it. Docker uses the selected local Unix socket. Manager checks saved Compose paths and resource labels, and retains images in use by other containers. An older installation whose Docker resources no longer establish ownership may require its original Docker context. Custom storage cleanup leaves sibling files, separately stored backups, and imported dataset sources in place. A nested checkout, symlink target, overlapping protected path, or mount point in a deletion target blocks cleanup. The commands use no global pruning or package removal.

## GitHub setup and upgrade

Manager validates a station PAT through Configuration and stores it in the owner-only `.local/.env` (or `$CABEK_MANAGER_HOME/.env`). It authenticates the account and checks every managed stable release and source archive. Installation repeats validation before deployment; replace expired or revoked tokens through the same form. A failed replacement preserves the previous token. Manager updates retain the installation directory, and reset and uninstall retain the token. Delete `.local/.env` manually to remove it. Settings and new backups exclude the token; older backups may contain retired tokens. GitHub CLI is not required.

The private [OCR fork v0.1.2 release](https://github.com/insadamt/Cabek-AI-OCR/releases/tag/v0.1.2) is published at `fcba4bc3ffb98ca340d4d8da59ada00195e863dc`, matching the CDMA release commit. An authenticated HEAD request verified that GitHub serves the source archive. The unchanged commit SHA preserves compatibility with existing OCR source caches.

## Verification

- **Python:** 102 passed and 10 opt-in station integration tests skipped. The tests used an existing local Python environment with a Starlette test client deprecation warning.
- **JavaScript:** six UI-state tests passed. Shell and JavaScript syntax checks passed. No browser automation was run.
- **Docker:** Engine 29.9.3 and Compose 5.8.0 accepted both commands against disposable Compose projects. The real terminal flow exercised cancellation, a running gateway with a namespace consumer, uninstall after stopping all services, a named volume, a custom bind mount, and an unrelated container. Confirmed cleanup removed the target resources and preserved unrelated paths and the other container.
- Full Cabek installation, production data, physical hardware, and target-station Rootless Docker were outside the smoke test.

## Manual station checklist

- [ ] On a disposable station, cancel at the prompt and confirm both the data and project are untouched.
- [ ] Confirm reset removes local backups, database data, dossiers, settings, and cached source archives. Relaunch Manager and complete a fresh Cabek install.
- [ ] Confirm uninstall removes the launcher environment while keeping the checkout and host GitHub configuration.
- [ ] With a custom storage location, verify an unrelated file and an external dataset survive. Retry after an interrupted cleanup and try the command with an unavailable Docker engine.
- [ ] Verify the operator's GitHub credential can read all managed releases. Check that the OCR fork resolves to the expected SHA, the UI never displays the saved token, and the token does not appear in logs or new backups.
- [ ] Verify all nine services after reinstall and check station hardware separately.

Suggested commit messages:

- `feat(manager): add confirmed ecosystem reset and uninstall`
- `fix(manager): download OCR releases from the private fork`
- `fix(manager): move GitHub credentials out of station settings`
