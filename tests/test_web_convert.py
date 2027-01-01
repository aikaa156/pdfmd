"""Convert, the tab of Colophon's page that saves a project file in another format: the node scripts that lie beside this file.

The choice of formats and names needs node only; the tab itself needs a browser, Playwright for node, Pandoc and a PDF engine."""

from __future__ import annotations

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
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "needs node")
class Convert(unittest.TestCase):
    def script(self, name: str, *more: str, env: dict | None = None) -> None:
        done = subprocess.run([NODE, str(ROOT / "tests" / name), *more], cwd=ROOT, env={**os.environ, **(env or {})}, timeout=300,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_studio_colour_picker(self):
        self.open_tab("", "--studio-colours")

    def test_pdf_table_in_a_browser(self):
        self.open_tab("", "--trays")

    def test_arranging_pdf_trays(self):
        self.script("trays.cjs")

    def test_formats_stars_and_names_that_are_taken(self):
        self.script("convert.cjs")

    def test_convert_beside_the_text(self):
        self.open_tab("", "--beside")

    def test_viewer_layout_and_pdf_source(self):
        self.open_tab("", "--viewer")

    def test_file_drops_and_single_launch(self):
        self.open_tab("", "--drops")

    def test_word_actions(self):
        self.open_tab("", "--word")

    def test_programs_in_a_browser(self):
        self.open_tab("", "--programs")

    def test_explorer_in_a_browser(self):
        self.open_tab("", "--explorer")

    def test_outside_in_a_browser(self):
        self.open_tab("", "--outside")

    def test_preview_in_a_browser(self):
        self.open_tab("", "--preview")

    def test_the_tab_in_a_browser(self):
        self.open_tab()

    def test_several_project_files_in_a_browser(self):
        self.open_tab("", "--many")

    def open_tab(self, *args: str):
        if lacks := test_mdz_browser.missing(pandoc=True):
            self.skipTest(lacks)
        if not (shutil.which("xelatex") or shutil.which("lualatex") or shutil.which("typst")):
            self.skipTest("needs a PDF engine")
        if subprocess.run([NODE, "-e", "require('playwright')"], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode:
            self.skipTest("needs Playwright (NODE_PATH names its folder)")
        self.script("convert-browser.cjs", sys.executable, *args, env={"EDGE_EXE": test_mdz_browser.browser()})


if __name__ == "__main__":
    unittest.main()
