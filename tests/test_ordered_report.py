"""Keep the selected order even when chapter order would be different."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401

from test_outside import Core, Folder, command  # noqa: E402


class Order(Folder):
    def setUp(self):
        super().setUp()
        self.root = self.top / "project"
        self.root.mkdir()
        self.files = ["z.md", "c.md", "a.md"]
        for name in self.files:
            (self.root / name).write_text(f"---\nchapter: {sorted(self.files).index(name) + 1}\n---\n\nChapter {name}", encoding="utf8")
        self.core = Core(self.root, build_command=command)
        self.addCleanup(self.core.close)

    @unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
    def test_report_order(self):
        for option, wanted in [([], sorted(self.files)), (["--report-in-order"], self.files)]:
            out = self.root / ("custom.txt" if option else "normal.txt")
            run = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "pdfmd.py"),
                                  "--json", "-r", "--to", "plain", *option, "--out=" + str(out), *self.files],
                                 cwd=self.root, capture_output=True, stdin=subprocess.DEVNULL, timeout=90)
            self.assertEqual(run.returncode, 0, run.stderr[-500:])
            text = out.read_text(encoding="utf8")
            self.assertEqual(sorted(self.files, key=text.index), wanted)

    def test_no_silent_omissions(self):
        (self.top / "private.md").write_text("outside", encoding="utf8")
        for paths in ([], ["z.md", "z.md"], ["z.md", "../private.md"], ["z.md", "missing.md"],
                      ["z.md", "a.md", 2], ["c.md", "z.md"]):
            status, answer = self.core.handle("POST", "/api/build", {
                "file": "z.md", "format": "txt", "output": "z.txt", "chapters": paths})
            self.assertIn(status, (400, 403, 404), answer)
            self.assertIn(answer["code"], ("chapters", "outside", "no_file"))
