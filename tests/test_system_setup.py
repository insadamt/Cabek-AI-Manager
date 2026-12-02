"""Exercise Ubuntu provisioning through the launcher with simulated system tools.

Depends on isolated temporary files and shell command stubs, not a real package manager.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SystemSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state = self.root / "state"
        self.state.mkdir()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        for name in ("bash", "dirname", "mktemp", "rm", "mkdir", "tr", "grep"):
            (self.bin / name).symlink_to(shutil.which(name))
        shutil.copy(ROOT / "start.sh", self.checkout / "start.sh")
        release = self.root / "os-release"
        release.write_text('ID=ubuntu\nVERSION_ID="22.04"\n')
        setup = (ROOT / "system_setup.sh").read_text().replace("/etc/os-release", str(release))
        (self.checkout / "system_setup.sh").write_text(setup)
        self.write("dpkg-query", '[[ -e "$TEST_STATE/docker-ce" ]] || exit 1\nprintf "install ok installed"')
        self.write("sudo", 'echo "sudo $*" >> "$TEST_STATE/log"\nexec "$@"')
        self.write("apt-get", '''echo "apt $*" >> "$TEST_STATE/log"
if [[ "$1" == install ]]; then
  [[ ! -e "$TEST_STATE/fail" ]] || exit 42
  touch "$TEST_STATE/python" "$TEST_STATE/venv" "$TEST_STATE/compose" "$TEST_STATE/buildx"
  cp "$TEST_STATE/docker-template" "$TEST_BIN/docker"
  cp "$TEST_STATE/pkexec-template" "$TEST_BIN/pkexec"
  cp "$TEST_STATE/gh-template" "$TEST_BIN/gh"
fi''')
        for name in ("touch", "cp"):
            (self.bin / name).symlink_to(shutil.which(name))
        self.write("python3", '''[[ -e "$TEST_STATE/python" ]] || exit 1
if [[ "$1" == -m ]]; then [[ -e "$TEST_STATE/venv" ]]; exit; fi
if [[ "$1" == -c ]]; then [[ "$2" != *'print('* ]] || echo 3.12; exit 0; fi
echo STARTED''')
        for name in ("python3.11", "python3.12", "python3.13", "python3.14"):
            (self.bin / name).symlink_to(self.bin / "python3")
        self.template("docker", '''case "$1" in
compose) [[ -e "$TEST_STATE/compose" ]];;
buildx) [[ -e "$TEST_STATE/buildx" ]];;
esac''')
        self.template("gh", "exit 0")
        self.template("pkexec", "exit 0")
        shutil.copy(self.state / "pkexec-template", self.bin / "pkexec")
        self.write("id", '''if [[ "$1" == -un ]]; then echo operator; exit; fi
if [[ $# -gt 1 && -e "$TEST_STATE/member" ]] || [[ $# -eq 1 && -e "$TEST_STATE/active" ]]; then echo 'operator docker'; else echo operator; fi''')
        self.write("usermod", 'echo "usermod $*" >> "$TEST_STATE/log"\n[[ ! -e "$TEST_STATE/group-fail" ]] || exit 1\ntouch "$TEST_STATE/member"')
        self.write("sg", 'touch "$TEST_STATE/active"\nexec bash -c "$3"')
        self.env = dict(os.environ, PATH=str(self.bin), TEST_BIN=str(self.bin), TEST_STATE=str(self.state))

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)

    def template(self, name, body):
        path = self.state / (name + "-template")
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)

    def start(self):
        return subprocess.run([str(self.checkout / "start.sh")], env=self.env, text=True, capture_output=True)

    def test_fresh_install_group_activation_and_idempotent_restart(self):
        (self.bin / "pkexec").unlink()
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STARTED", result.stdout)
        log = (self.state / "log").read_text()
        self.assertIn("python3.11 python3.11-venv docker.io docker-compose-v2 docker-buildx pkexec", log)
        self.assertIn("--no-remove --no-upgrade", log)
        self.assertIn("usermod -aG docker operator", log)
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.state / "log").read_text(), log)

    def test_existing_docker_installs_only_missing_plugin(self):
        for name in ("python", "venv", "compose"):
            (self.state / name).touch()
        for name in ("docker", "gh"):
            shutil.copy(self.state / (name + "-template"), self.bin / name)
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        log = (self.state / "log").read_text()
        self.assertIn("--no-upgrade docker-buildx", log)
        self.assertNotIn("usermod", log)
        self.assertNotIn("docker.io", log)

    def test_existing_docker_ce_uses_matching_plugins(self):
        for name in ("python", "venv", "docker-ce"):
            (self.state / name).touch()
        for name in ("docker", "gh"):
            shutil.copy(self.state / (name + "-template"), self.bin / name)
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        log = (self.state / "log").read_text()
        self.assertIn("docker-compose-plugin docker-buildx-plugin", log)
        self.assertNotIn("docker.io", log)

    def test_group_setup_failure_can_retry_after_install(self):
        (self.state / "group-fail").touch()
        self.assertNotEqual(self.start().returncode, 0)
        self.assertTrue((self.checkout / ".venv/.docker-install-pending").exists())
        (self.state / "group-fail").unlink()
        self.assertEqual(self.start().returncode, 0)
        self.assertTrue((self.state / "member").exists())
        self.assertFalse((self.checkout / ".venv/.docker-install-pending").exists())

    def test_failed_install_does_not_start_and_can_retry(self):
        (self.state / "fail").touch()
        result = self.start()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("STARTED", result.stdout)
        (self.state / "fail").unlink()
        self.assertEqual(self.start().returncode, 0)


if __name__ == "__main__":
    unittest.main()
