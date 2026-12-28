"""The page's own self-test (`gui/web/js/selftest.js`) in a browser without a window, on its demo project, in a wide window and in one whose menus fold into one button.

Needs what tests/test_mdz_browser.py needs, without Pandoc."""

from __future__ import annotations

import json
import os
import subprocess
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
import test_mdz_browser  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ENDED = 'while (!document.getElementById("selftest")) await new Promise(r => setTimeout(r, 100)); return document.getElementById("selftest").textContent;'


class Page(unittest.TestCase):
    def test_every_check_passes(self):
        if lacks := test_mdz_browser.missing(pandoc=False):
            self.skipTest(lacks)
        address = (ROOT / "gui" / "web" / "index.html").as_uri() + "#selftest"
        started = [(size, subprocess.Popen([shutil.which("node"), str(ROOT / "tests" / "page_in_browser.js"), test_mdz_browser.browser(), address],
                                           env={**os.environ, "PAGE_SIZE": size, "PAGE_SECONDS": "300"}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True, encoding="utf-8")) for size in ("1400,900", "1280,800")]
        for size, run in started:
            with self.subTest(size=size):
                said, errors = run.communicate(ENDED, timeout=330)
                self.assertEqual(run.returncode, 0, said + errors)
                lines = json.loads(said).splitlines()
                self.assertEqual([line for line in lines if not line.startswith("ok")], ["SELFTEST OK"])
                self.assertGreater(len(lines), 300)


if __name__ == "__main__":
    unittest.main()
