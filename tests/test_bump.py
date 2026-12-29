"""scripts/bump.py: which number rises for which change, and the entry it starts."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("bump", ROOT / "scripts" / "bump.py")
bump = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bump)


class Kinds(unittest.TestCase):
    def test_letters(self):
        self.assertEqual([bump.next_letter(x) for x in ("", "a", "y", "z", "az", "zz")], ["a", "b", "z", "aa", "ba", "aaa"])

    def test_what_a_path_counts_as(self):
        for path, kind in (("pdfmd.py", "code"), ("lib/pdfmd_mdz/share.py", "code"), ("scripts/pdfmd", "code"), ("pyproject.toml", "code"),
                           ("gui/web/js/app.js", "colophon"), ("gui/mac/build.sh", "colophon"), ("gui/mac/Sources/Checks/PDFSmoke.swift", "unshipped"),
                           ("tests/test_bump.py", "unshipped"), ("scripts/bump.py", "unshipped"), (".github/workflows/test.yml", "unshipped"),
                           ("gui/mac/README.md", "docs"), ("docs/generated/x.html", "docs"), ("TODO.md", "docs")):
            with self.subTest(path):
                self.assertEqual(bump.kind(path), kind)

    def test_the_repository_names_each_number_once(self):
        for place in (bump.PDFMD, bump.COLOPHON):
            self.assertRegex(bump.read(ROOT, place), f"^{bump.NUMBER}$")


@unittest.skipUnless(shutil.which("git"), "needs git")
class Bump(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name, text in (("pdfmd.py", 'PDFMD_VERSION = "3.9.9"\n'), ("gui/web/index.html", '<meta name="colophon-version" content="0.6.9">\n'),
                           ("lib/a.py", "a\n"), ("tests/t.py", "t\n"), ("README.md", "r\n"), ("CHANGELOG.md", "# Changelog\n\n## v3.9.9 — 2026-01-01\n\nOld.\n")):
            self.put(name, text)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "first")

    def git(self, *arguments):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["git", *arguments], cwd=self.root, check=True, capture_output=True, encoding="utf-8", env=env).stdout

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def text(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def run_bump(self, *arguments):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(bump.main(list(arguments), self.root), 0)
        return said.getvalue()

    def test_which_number_rises(self):
        for name, says in (("lib/a.py", "v3.9.10  "), ("lib/new file.py", "v3.9.10  "), ("tests/t.py", "v3.9.9a  "), ("README.md", "documentation only"),
                           ("gui/web/new.js", "v3.9.9a (Colophon 0.6.10)")):
            with self.subTest(name):
                self.put(name, "changed\n")
                self.assertTrue(self.run_bump().startswith(says), self.run_bump())
                self.git("checkout", "-q", "--", ".")
                self.git("clean", "-fdq")
        self.assertIn("documentation only, or no change", self.run_bump())

    def test_code_and_page_together_raise_both_and_start_the_entry(self):
        self.put("lib/a.py", "b\n")
        self.put("gui/web/app.js", "b\n")
        self.put("words.txt", "**What changed.**\n")
        parent = self.git("rev-parse", "--short=8", "HEAD").strip()
        self.assertEqual(self.run_bump("--write", "--entry", str(self.root / "words.txt")), "v3.9.10 (Colophon 0.6.10)\n")
        self.assertEqual(self.text("pdfmd.py"), 'PDFMD_VERSION = "3.9.10"\n')
        self.assertIn('content="0.6.10"', self.text("gui/web/index.html"))
        self.assertRegex(self.text("CHANGELOG.md"), r"\A# Changelog\n\n## v3\.9\.10 — \d{4}-\d\d-\d\d — Colophon 0\.6\.10\n\nPre-edit state: commit `"
                         + parent + r"`\.\n\n\*\*What changed\.\*\*\n\n## v3\.9\.9 — 2026-01-01\n")
        with self.assertRaises(SystemExit) as twice:
            self.run_bump("--write")
        self.assertIn("nothing is changed", str(twice.exception))
        self.assertEqual(self.text("pdfmd.py"), 'PDFMD_VERSION = "3.9.10"\n')

    def test_a_number_that_is_named(self):
        self.put("lib/a.py", "b\n")
        self.assertEqual(self.run_bump("--write", "--pdfmd", "3.10.0"), "v3.10.0\n")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            bump.main(["--pdfmd", "four"], self.root)

    def test_a_moved_file_counts_with_both_names(self):
        self.git("mv", "lib/a.py", "tests/a.py")
        self.assertTrue(self.run_bump().startswith("v3.9.10  "))


if __name__ == "__main__":
    unittest.main()
