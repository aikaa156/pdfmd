"""Test the published Windows host on a machine without a shared Desktop runtime."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

HOST = os.environ.get("COLOPHON_TEST_PUBLISH")
CSC = Path(os.environ.get("SystemRoot", "")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


@unittest.skipUnless(sys.platform == "win32" and HOST and CSC.exists(), "set COLOPHON_TEST_PUBLISH on Windows")
class FrameworkHost(unittest.TestCase):
    def run_probe(self, mode):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "Қазақша test"
            folder.mkdir()
            for f in Path(HOST).iterdir():
                if f.is_file() and f.suffix in (".exe", ".dll", ".config"):
                    shutil.copyfile(f, folder / f.name)
            shutil.copyfile(Path(__file__).with_name("ColophonNet48.cs"), folder / "Probe.cs")
            built = subprocess.run([CSC, "/nologo", "/codepage:65001", "/platform:x64",
                                    "/r:colophon-win.exe", "Probe.cs"], cwd=folder, capture_output=True, timeout=30)
            self.assertEqual(built.returncode, 0, "The inbox CLR needs a managed host\n" + repr(built.stdout))
            shutil.copyfile(folder / "colophon-win.exe.config", folder / "Probe.exe.config")
            run = subprocess.run([folder / "Probe.exe", mode], cwd=folder, capture_output=True, timeout=25)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_inbox_clr_launch_preserves_every_argument(self):
        self.run_probe("arguments")

    def test_cancelling_a_silent_server_stops_its_worker_before_the_window_closes(self):
        self.run_probe("cancel")
