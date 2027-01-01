"""The PDF reader and its print window in a browser without a window: the node scripts that lie beside this file.

Needs what tests/test_mdz_browser.py needs, without Pandoc, and Playwright for node; the order of the printed sides needs node only."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
import test_mdz_browser  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class Reader(unittest.TestCase):
    def script(self, name: str, browser: bool = True, args=()) -> None:
        if browser:
            if lacks := test_mdz_browser.missing(pandoc=False):
                self.skipTest(lacks)
            if importlib.util.find_spec("pypdf") is None:
                self.skipTest("needs pypdf")
            if subprocess.run([shutil.which("node"), "-e", "require('playwright')"], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode:
                self.skipTest("needs Playwright (NODE_PATH names its folder)")
        elif not shutil.which("node"):
            self.skipTest("needs node")
        env = {**os.environ, **({"EDGE_EXE": test_mdz_browser.browser()} if browser else {})}
        done = subprocess.run([shutil.which("node"), str(ROOT / "tests" / name), sys.executable, *args], cwd=ROOT, env=env, timeout=240,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_order_of_the_printed_sides(self):
        self.script("reader-sides.cjs", browser=False)

    def test_scans_and_locked_files_can_be_printed(self):
        self.script("reader-print.cjs")

    def test_no_native_colour_inputs(self):
        for folder in ("js", "css"):
            for path in (ROOT / "gui/web" / folder).glob("*." + folder):
                self.assertNotRegex(path.read_text(encoding="utf8"), r"""type\s*[:=]\s*["']?color\b""", path.name)
        self.assertNotRegex((ROOT / "gui/web/index.html").read_text(encoding="utf8"), r"""type\s*=\s*["']?color\b""")

    def test_colour_calculations(self):
        self.script("colour.cjs", browser=False)

    def test_colour_pipette(self):
        self.script("reader-browser.cjs", args=("", "--pipette"))

    def test_pens_at_the_side(self):
        self.script("reader-browser.cjs", args=("", "--side-pens"))

    def test_tool_options(self):
        self.script("reader-browser.cjs", args=("", "--options"))

    def test_colour_picker(self):
        self.script("reader-browser.cjs", args=("", "--colour"))

    def test_reader_page_menu(self):
        self.script("reader-browser.cjs", args=("", "--pages"))

    def test_the_readers_controls(self):
        self.script("reader-browser.cjs")


if __name__ == "__main__":
    unittest.main()
