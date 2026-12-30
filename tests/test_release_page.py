"""The page under GitHub's Releases (scripts/release_page.py) and the jobs of publish.yml that make it."""

import hashlib
import io
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import release_page  # noqa: E402


class Page(unittest.TestCase):
    def test_what_it_says(self):
        with tempfile.TemporaryDirectory() as folder:
            setup = Path(folder) / "ColophonSetup-0.7.11.exe"
            setup.write_bytes(b"setup")
            done = subprocess.run([sys.executable, str(ROOT / "scripts/release_page.py"), "3.37.0", str(setup)], stdout=subprocess.PIPE, encoding="utf-8", check=True)
        self.assertIn("Colophon 0.7.11 is", done.stdout)
        self.assertIn("pdfmd 3.37.0", done.stdout)
        self.assertIn("/blob/v3.37.0/CHANGELOG.md", done.stdout)
        self.assertIn(f"| `ColophonSetup-0.7.11.exe` | `{hashlib.sha256(b'setup').hexdigest()}` |", done.stdout)
        anchor = re.search(r"/pdfmd#([a-z-]+)\)", done.stdout)[1]
        self.assertIn(f"## {anchor.replace('-', ' ').capitalize()}\n", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_no_page_without_the_installer(self):
        for files in ([], [Path("other.exe")]):
            with self.subTest(files), self.assertRaises(SystemExit):
                release_page.page("3.37.0", files)

    def test_which_release_it_becomes(self):
        for version, word in (("3.37.0", "--latest"), ("4.0.1", "--latest"), ("4.0.0rc1", "--prerelease"), ("4.1.0.dev2", "--prerelease"), ("4.0.0", "--draft")):
            with self.subTest(version), redirect_stdout(io.StringIO()) as said:
                release_page.main(["--how", version])
                self.assertEqual(said.getvalue(), word + "\n")


class Workflow(unittest.TestCase):
    def test_the_installer_comes_from_the_tried_build(self):
        """The names in the two files have to agree, or the release has no page."""
        publish = (ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8")
        trial = (ROOT / ".github/workflows/gui-win.yml").read_text(encoding="utf-8")
        self.assertIn("\n  workflow_call:", trial)
        self.assertIn("name: ColophonSetup\n", trial)
        job = publish[publish.index("\n  release:"):publish.index("\n  docker:")]
        self.assertIn("name: ColophonSetup\n", job)
        self.assertIn("needs: [version, tag, colophon-win]", job)
        self.assertIn("scripts/release_page.py", job)
        self.assertRegex(publish, r"\n  colophon-win:\n(?:    .*\n)*    uses: \./\.github/workflows/gui-win\.yml\n")


if __name__ == "__main__":
    unittest.main()
