"""Supervise commands, bound their lifetime, and redact private operation output.

Depends on local subprocesses and temporary files; commands run in process groups.
"""
import os
import re
import signal
import subprocess
import tempfile
import time
from urllib.parse import quote, quote_plus


class CommandFailure(RuntimeError):
    def __init__(self, message, returncode):
        super().__init__(message)
        self.returncode = returncode


class CommandRunner:
    def __init__(self, private_values=(), log=None):
        self.private_values = [variant for value in private_values if value for variant in (value, value.replace("$", "$$"), quote(value, safe=""), quote_plus(value))]
        self.log = log or (lambda message: None)

    def redact(self, value):
        for secret in self.private_values:
            value = value.replace(secret, "[redacted]")
        return value

    @staticmethod
    def stop_process(process):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()

    def run(self, arguments, *, cwd=None, timeout=300, env=None, input_text=None, quiet=False, output_path=None, progress_label=None, idle_timeout=None, detect_buildkit_failure=False):
        environment = {**os.environ, **(env or {})}
        environment.pop("CABEK_GITHUB_TOKEN", None)
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as input_file:
            if input_text is not None:
                input_file.write(input_text.encode())
                input_file.seek(0)
            process = subprocess.Popen(
                [str(arg) for arg in arguments], cwd=cwd, env=environment,
                stdin=input_file if input_text is not None else subprocess.DEVNULL,
                stdout=output, stderr=errors if output_path is not None else subprocess.STDOUT, start_new_session=True,
            )
            started = last_progress = last_change = time.monotonic()
            observed_size = logged_size = scanned_size = 0
            healthcheck_failures = 0
            scan_tail = ""
            try:
                while process.poll() is None:
                    now = time.monotonic()
                    size = os.fstat(output.fileno()).st_size
                    if size != observed_size:
                        observed_size, last_change = size, now
                    if detect_buildkit_failure and size > scanned_size:
                        chunk = os.pread(output.fileno(), size - scanned_size, scanned_size).decode(errors="replace")
                        scanned_size = size
                        lines = (scan_tail + chunk).split('\n')
                        scan_tail = lines.pop()[-4096:]
                        for line in lines:
                            if re.search(r'healthcheck.*fail|fail.*healthcheck', line, re.I):
                                healthcheck_failures += 1
                        if healthcheck_failures >= 5:
                            raise RuntimeError('Docker build repeatedly reported BuildKit session healthcheck failures. Check Docker daemon logs and available resources before retrying.')
                    if now - started > timeout or (idle_timeout and now - last_change > idle_timeout):
                        reason = "inactive" if idle_timeout and now - last_change > idle_timeout else "timed out"
                        raise RuntimeError(f"Command {reason}: {arguments[0]}")
                    if (not quiet or progress_label) and now - last_progress >= 8:
                        if progress_label:
                            self.log(f"{progress_label} · {size // 1024**2} MiB received")
                        elif size > logged_size:
                            start = max(logged_size, size - 5000)
                            self.log(self.redact(os.pread(output.fileno(), size - start, start).decode(errors="replace")))
                            logged_size = size
                        else:
                            self.log(f"Still running {arguments[0]} · {int(now - started)} seconds")
                        last_progress = now
                    time.sleep(0.1)
                output.seek(0)
                if output_path is not None and process.returncode:
                    errors.seek(0)
                    detail = self.redact(errors.read().decode(errors="replace")[-1500:])
                    raise RuntimeError(f"Private data transfer failed ({arguments[0]}, exit {process.returncode}): " + detail)
                if output_path is not None:
                    import shutil
                    with open(output_path, "wb") as destination:
                        shutil.copyfileobj(output, destination)
                    os.chmod(output_path, 0o600)
                    return str(output_path)
                text = output.read().decode(errors="replace")
                if not quiet and text.strip():
                    self.log(self.redact(text[-12000:]))
                if process.returncode:
                    raise CommandFailure(self.redact(text[-5000:]) or f"Command failed: {arguments[0]} (exit {process.returncode})", process.returncode)
                return text
            finally:
                if process.poll() is None:
                    self.stop_process(process)
                else:
                    process.wait()
