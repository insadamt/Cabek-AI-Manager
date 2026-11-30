# Cabek AI Manager installation investigation

This report explains why installation can fail before downloading, appear stalled during a transfer, or give misleading guidance after a failure. It covers Manager v0.3.3 at `bcc23b5` and depends on the checked-out implementation, [deployment architecture](architecture.md), [November deployment audit](deployment-audit-2026-11.md), and the local checks below. Application and deployment code were reviewed without modifying them.

## What blocked a live installation

- **Docker access.** The default Docker context and the Desktop context both returned permission errors in this session. Manager checks the Docker daemon before requesting application archives, so it cannot begin an installation with these permissions.
- **GitHub connectivity.** The session could not resolve `api.github.com`. Both the GitHub CLI request and a direct HTTPS probe failed. The CLI also reported that its saved login was invalid, but there was no authenticated response to confirm that verdict. The failure to reach GitHub and the status of the credential need to be checked separately on the station.
- **Station state.** This checkout had no `.local` installation state or Manager virtual environment. The custom state home, running Manager version on the affected station, and the first failed job from that station were unavailable. Its exact failure remains unverified.

## Confirmed Manager defects

| Priority | Finding | Evidence |
| --- | --- | --- |
| P1 | Install loses actionable prerequisite errors. A saved GitHub token also passes preflight without contacting GitHub or checking repository access. | An isolated install job received Docker permission and GitHub 401 errors and persisted only `Prerequisites failed: docker; github`. With a fake saved token, the GitHub row reported OK without making a request. [Preflight](../manager/system.py#L13) · [Install](../manager/orchestrator.py#L99) |
| P1 | Saved-token downloads provide no byte progress. A transient failure stops the operation without a retry inside the job. | A valid test archive extracted successfully with zero progress events. An interrupted stream made one request and reported raw `IncompleteRead`. The temporary transfer was cleaned up, and no partial archive entered the revision cache. [Downloader](../manager/releases.py#L66) |
| P1 | Retrying startup after dependency installation fails can skip dependency installation. | A copied launcher with a simulated pip failure created `.venv/bin/python`. The next invocation went directly to bootstrap using the incomplete environment. [Launcher](../start.sh#L5) |
| P1 | The primary action can contradict a known failure. | After a failed job and a known release error, the state helper returned **Ready to install the ecosystem**. A known Docker error returned **Checking application health**. A container whose health was `starting` was labeled **Running**. [Station state](../manager/web/view-state.mjs#L44) |
| P2 | The CLI transfer uses two copies of the compressed archive, and the free-space check can measure the wrong filesystem. | Code review found that CLI stdout is written to a temporary file then copied to the archive staging path. The check measures only the current working directory, even when archive storage or configured station data is on a different filesystem. No disk exhaustion was observed. [Command runner](../manager/commands.py#L24) · [Free-space check](../manager/system.py#L28) |
| P2 | Several failures lose context at the operator interface. | Code review found that per-repository release details are only in a hover tooltip, Activity uses the newest raw log excerpt as its summary, and the API client tries to parse every response as JSON. A plain-text or HTML server error can surface as a JSON parsing error. [Release rows](../manager/web/rendering.mjs#L55) · [Activity](../manager/web/rendering.mjs#L191) · [API client](../manager/web/app.js#L19) |
| P2 | A recovery failure can hide the original deployment error. | By inspection, a failure while stopping the candidate or restoring the backup can replace the original exception. The job exposes only the final exception string. This branch was not exercised live. [Deployment recovery](../manager/orchestrator.py#L219) · [Job status](../manager/jobs.py#L49) |

GitHub archive downloads, Docker pulls and builds, and EasyOCR model downloads are distinct stages. The archive tests above exercise the first stage. They do not establish where a previous station operation stopped. Existing revision cache entries and temporary extraction are useful safeguards to retain.

## Proposed repair order

1. Make startup retry dependency setup after a failure. Put system checks next to the Install action. Report DNS, authentication, repository access, Docker socket access, and actual storage locations with a concrete next action for each failure.
2. Give both GitHub authentication paths a consistent download experience with per-component progress, bounded retry for transient failures, and clear messages for authorization failures and bad archives. Preserve atomic cache publication and reuse already completed revisions.
3. Show the current install stage, component, and permitted next action in the main screen. Keep the operator summary visible and put command output in the technical log. Distinguish starting, unhealthy, missing, and unavailable services. Preserve both the initial deployment failure and the recovery outcome.

## Verification in this session

- Reproduced startup, download, install error, and UI state issues with temporary files, simulated responses, direct Manager API handler calls, and Node state assertions. No browser automation was used.
- Six existing Node state tests and JavaScript syntax checks passed. The Python subset returned 66 passed and 10 opt-in Docker checks skipped. One migration test hit the inaccessible Docker socket because it calls real daemon detection. Its assertion passed separately with daemon detection stubbed.
- The full Python run stalled in HTTP test client startup using an existing sibling virtual environment with versions different from Manager's pins. The Python subset excluded the three files using that client. A live GitHub install, browser layout review, and actual station acceptance are pending.
- Verified the existing Git ignore rules cover the assistant directories and instruction-file spellings used in this workspace.

## Manual test checklist

Run install and recovery scenarios in a disposable station with separate state, ports, and database volume. Use the same operator account and Docker context that will run Manager.

- [ ] Run `docker info`, `docker compose version`, and `docker buildx version`. Confirm Manager reports the same Docker access. With an inaccessible daemon, confirm the installer shows the socket cause and a retry action before any downloads.
- [ ] Check GitHub connectivity and release access for every managed repository with both authentication methods. Test an expired token, one inaccessible repository, and a DNS failure. Verify the UI distinguishes all three and credentials stay out of the log.
- [ ] Start from a fresh Manager checkout, interrupt its dependency setup, restore connectivity, and retry. Verify the launcher completes setup and Manager becomes reachable.
- [ ] Install on a slow connection and watch the active stage and component. Interrupt one archive transfer. Verify bounded retry, reuse of earlier completed archives, and removal of incomplete data. Repeat with a full storage destination and check that Manager names the affected path.
- [ ] Trigger a build or health-check failure and find the failed stage and next action on both desktop and narrow layouts. Check keyboard access to the full cause and the copyable technical log. Verify the primary card never repeats a ready message while the failure still blocks installation.
- [ ] Complete a fresh install and verify all nine software services become healthy, the Cabek frontend opens, and the required APIs respond. Confirm that disconnected NVR, ESP32, and Shelly are reported separately from software health.
- [ ] On an isolated copy of an installed station, fail and interrupt an update. Verify recovery preserves existing MariaDB data, dossiers, credentials, and the OCR cache. Confirm Manager records both deployment and recovery errors if recovery also fails.

## Suggested commit messages

- Report: `docs(manager): record installer reliability and diagnostics findings`
- Future repair: `fix(manager): recover installer startup and retry interrupted downloads`
- Future repair: `fix(manager): surface installation blockers and accurate service health`
