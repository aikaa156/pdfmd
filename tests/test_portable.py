"""Package the staged reader without carrying a local profile into the ZIP."""
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401


class Portable(unittest.TestCase):
    def test_clean_archive(self):
        pack = runpy.run_path(str(Path(__file__).resolve().parents[1] / "gui/portable/package.py"))["pack"]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stage = folder / "stage"
            for name in ("colophon-win.exe", "python/python.exe", "licences/README.txt",
                         "Data/settings.json", "edited.pdf", "python/__pycache__/test.pyc"):
                path = stage / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(b"sample")
            launcher = folder / "launcher.exe"
            launcher.write_bytes(b"launcher")
            archive = folder / "portable.zip"
            pack(stage, launcher, archive)
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(z.read("Colophon Portable/Colophon.exe"), b"launcher")
                self.assertEqual(set(z.namelist()), {
                    "Colophon Portable/Colophon.exe", "Colophon Portable/Read me.txt",
                    "Colophon Portable/App/PortableLauncher.cs", "Colophon Portable/App/colophon-win.exe",
                    "Colophon Portable/App/python/python.exe", "Colophon Portable/App/licences/README.txt"})
