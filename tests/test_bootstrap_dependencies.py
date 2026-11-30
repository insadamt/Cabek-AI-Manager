"""Exercise startup repair with disposable environments and local test wheels.

Depends only on system Python, venv, pip, and the Manager launcher files.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def write_wheel(directory, version):
    dist = f"uvicorn-{version}.dist-info"
    with zipfile.ZipFile(directory / f"uvicorn-{version}-py3-none-any.whl", "w") as wheel:
        wheel.writestr("uvicorn/__init__.py", f"__version__ = '{version}'\n")
        wheel.writestr(f"{dist}/METADATA", f"Metadata-Version: 2.1\nName: uvicorn\nVersion: {version}\n")
        wheel.writestr(f"{dist}/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        wheel.writestr(f"{dist}/RECORD", "")


class StartupDependencyTests(unittest.TestCase):
    def test_fresh_broken_outdated_and_healthy_startup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, wheels, state = root / "checkout", root / "wheels", root / "state"
            checkout.mkdir()
            wheels.mkdir()
            state.mkdir()
            (state / "station-data").write_text("preserve me")
            for name in ("start.sh", "bootstrap.py", "dependency_setup.py"):
                shutil.copy(ROOT / name, checkout / name)
            (checkout / "system_setup.sh").write_text("provision_system() { CABEK_SYSTEM_PYTHON=python3; }\n")
            (checkout / "manager").mkdir()
            if (ROOT / "manager/installation.py").exists():
                shutil.copy(ROOT / "manager/installation.py", checkout / "manager/installation.py")
            shutil.copy(ROOT / "manager/credential_compatibility.py", checkout / "manager/credential_compatibility.py")
            (checkout / "manager/__init__.py").write_text("")
            (checkout / "manager/__main__.py").write_text("import uvicorn\nprint('STARTED ' + uvicorn.__version__)\n")
            (checkout / "requirements.txt").write_text("uvicorn==1.0\n")
            environment = dict(os.environ, CABEK_MANAGER_HOME=str(state), PIP_NO_INDEX="1", PIP_FIND_LINKS=str(wheels))

            def start():
                return subprocess.run([str(checkout / "start.sh")], env=environment, text=True, capture_output=True)

            failed = start()
            self.assertNotEqual(failed.returncode, 0)
            self.assertTrue((checkout / ".venv/.setup-pending").exists())
            write_wheel(wheels, "1.0")
            fresh = start()
            self.assertEqual(fresh.returncode, 0, fresh.stderr)
            self.assertIn("STARTED 1.0", fresh.stdout)
            site = next((checkout / ".venv/lib").glob("python*/site-packages"))
            shutil.rmtree(site / "uvicorn")
            repaired = start()
            self.assertEqual(repaired.returncode, 0, repaired.stderr)
            self.assertIn("STARTED 1.0", repaired.stdout)
            write_wheel(wheels, "2.0")
            (checkout / "requirements.txt").write_text("uvicorn==2.0\n")
            outdated = start()
            self.assertEqual(outdated.returncode, 0, outdated.stderr)
            self.assertIn("STARTED 2.0", outdated.stdout)
            candidate = root / "candidate"
            candidate.mkdir()
            (candidate / "requirements.txt").write_text("uvicorn==9.0\n")
            (state / "manager-next.json").write_text(json.dumps({
                "source": str(candidate), "python": str(root / "candidate-env/bin/python"),
                "revision": {"tag": "v9.0"},
            }))
            rolled_back = start()
            self.assertEqual(rolled_back.returncode, 0, rolled_back.stderr)
            self.assertIn("Restoring the previous manager", rolled_back.stdout)
            self.assertIn("STARTED 2.0", rolled_back.stdout)
            (state / ".env").write_text("CABEK_GITHUB_TOKEN=preserved\n")
            (state / "manager-active.json").write_text(json.dumps({"source": str(candidate), "python": str(root / "candidate-env/bin/python")}))
            recovered = start()
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertIn("Restoring the previous manager", recovered.stdout)
            self.assertEqual((state / ".env").read_text(), "CABEK_GITHUB_TOKEN=preserved\n")
            shutil.rmtree(wheels)
            normal = start()
            self.assertEqual(normal.returncode, 0, normal.stderr)
            self.assertNotIn("Repairing Manager dependencies", normal.stdout)
            self.assertEqual((state / "station-data").read_text(), "preserve me")


if __name__ == "__main__":
    unittest.main()
