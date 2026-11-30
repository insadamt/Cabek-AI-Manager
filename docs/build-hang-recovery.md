# Docker build hang investigation and recovery

This report describes build supervision and recovery in Manager. It depends on the
command runner, Docker Compose, local Docker storage, and the deployment transaction.

The runner previously waited up to one hour for builds. Repeated BuildKit session
healthcheck messages counted as output without ending the operation. A blocking
stdin write occurred before the timer, and an exception in the logging callback
could leave a subprocess unreaped. The job worker did not record non-Exception
worker exits. Store and job locks are reentrant and their acquisition order was
reviewed; no lock inversion was established. Disk-backed progress logging remains
synchronous, so a kernel-level filesystem stall can still delay supervision.

Manager now sends stdin through a temporary file, supervises process groups in a
finally block, reaps the child, bounds build inactivity to ten minutes and total
build time to one hour, and fails after five reported healthcheck failures. The
latter is a diagnostic threshold, not proof of a particular Docker daemon cause.
Build concurrency is capped using available memory, cgroup memory headroom and
CPU affinity, with a maximum of four Compose operations. This does not limit
parallel operations internal to an individual BuildKit build. Manager checks the actual source, Docker, temporary, station-data, and backup
filesystems using the thresholds described in [GitHub authentication and storage
preflight](github-authentication-and-storage.md). The thresholds are safeguards, not a
prediction that a build will fit. Docker must report a locally accessible data
root; remote or inaccessible roots fail with an explanation. No caches, images,
containers, volumes, or station data are removed to create space.

Build failure occurs before gateway drain or the deployment transaction; retry
can reuse downloaded sources and build cache. After a Manager restart, a running
job becomes interrupted. If a later deployment transaction exists, use its
existing recovery action before retrying. A restarted Manager cannot guarantee
termination of an orphaned Docker daemon-side build. Check daemon activity before
retrying; do not prune or remove station resources as a recovery shortcut.

## Verification and manual checklist

Controlled local subprocesses reproduce repeated healthcheck errors, inactivity,
and a non-reading child with large input. Tests check termination and reaping,
failed job state, resource selection, disk failure and the build-before-drain
barrier. Docker access was denied in this environment, so the original station
incident and an actual Compose build have not been reproduced or validated here.

- [ ] On a disposable station with a local Docker daemon, run an installation and
      verify build progress, chosen concurrency and successful completion.
- [ ] Simulate repeated BuildKit session healthcheck failures and a silent build;
      verify the job fails and the Docker client is reaped, then retry.
- [ ] Reduce free space on an isolated build filesystem and verify the named
      capacity error appears before any service is stopped.
- [ ] Interrupt Manager during a build and restart it; verify the interrupted job
      is visible and check Docker daemon activity before retrying.
- [ ] Interrupt an update after its transaction starts, recover it, and verify
      existing containers, database, dossiers and credentials remain intact.
