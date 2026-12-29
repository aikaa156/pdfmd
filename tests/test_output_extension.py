"""An output ending that neither pdfmd nor Pandoc knows is an error naming the nearest one."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pdfmd  # noqa: E402
from pdfmd_base import UsageError  # noqa: E402

PANDOC = shutil.which("pandoc")
TYPST = shutil.which("typst")
DOCUMENT = "---\ntitle: Doc\n---\n\n# One\n\nText.\n"


class OutputFormatUnit(unittest.TestCase):
    def test_known_extensions_resolve_case_insensitively(self):
        from pdfmd_output import COMPOUND_EXTENSION_FORMAT, EXTENSION_FORMAT, FORMAT_EXTENSION, PANDOC_EXTENSION_FORMAT

        for suffix, expected in EXTENSION_FORMAT.items():
            with self.subTest(suffix=suffix):
                self.assertEqual(pdfmd.format_from_output(Path(f"doc{suffix}")), expected)
                self.assertEqual(pdfmd.format_from_output(Path(f"DOC{suffix.upper()}")), expected)

        for suffix, expected in COMPOUND_EXTENSION_FORMAT.items():
            with self.subTest(compound=suffix):
                self.assertEqual(pdfmd.format_from_output(Path(f"doc{suffix}")), expected)
                self.assertEqual(pdfmd.format_from_output(Path(f"DOC{suffix.upper()}")), expected)

        for suffix, expected in PANDOC_EXTENSION_FORMAT.items():
            with self.subTest(pandoc_ext=suffix):
                found = pdfmd.format_from_output(Path(f"doc{suffix}"))
                self.assertIsNotNone(found)
                self.assertEqual(pdfmd.format_from_output(Path(f"DOC{suffix.upper()}")), found)
                if suffix == ".xml":
                    self.assertIn(found, ("xml", "docbook"))
                else:
                    self.assertEqual(found, expected)

        for name in ("beamer", "plain", "gfm", "docbook", "html5", "epub3"):
            self.assertIn(name, FORMAT_EXTENSION)
            with self.subTest(format_key=name):
                self.assertEqual(pdfmd.format_from_output(Path(f"doc.{name}")), name)
                self.assertEqual(pdfmd.format_from_output(Path(f"DOC.{name.upper()}")), name)

        self.assertEqual(pdfmd.format_from_output(Path("notes.ascii.txt")), "ascii")
        self.assertEqual(pdfmd.format_from_output(Path("NOTES.ASCII.TXT")), "ascii")
        self.assertEqual(pdfmd.format_from_output(Path("notes.ascii.gfm.md")), "ascii:gfm")
        self.assertEqual(pdfmd.format_from_output(Path("notes.ascii.rst")), "ascii:rst")

    def test_unknown_and_missing_endings_return_none(self):
        for name in ("a.dox", "a.DOX", "a.tar.gz", "a.html.bak", "a.ascii.dox", "a.unknown",
                     "metadata.yaml", "data.csv", "writer.lua", "report", ".hidden"):
            with self.subTest(name=name):
                self.assertIsNone(pdfmd.format_from_output(Path(name)))

    def test_require_output_format_allows_none_no_ending_directories_and_assembled(self):
        from pdfmd_output import ASSEMBLED_FORMAT, require_output_format

        self.assertIsNone(require_output_format(None))
        self.assertIsNone(require_output_format(Path("report")))
        self.assertIsNone(require_output_format(Path(".hidden")))
        self.assertEqual(require_output_format(Path("book.assembled.md")), ASSEMBLED_FORMAT)
        self.assertEqual(require_output_format(Path("BOOK.ASSEMBLED.MD")), ASSEMBLED_FORMAT)

        with tempfile.TemporaryDirectory() as tmp:
            plain_dir = Path(tmp) / "outdir"
            dotted_dir = Path(tmp) / "out.dox"
            plain_dir.mkdir()
            dotted_dir.mkdir()
            self.assertIsNone(require_output_format(plain_dir))
            self.assertIsNone(require_output_format(dotted_dir))

    def test_require_output_format_rejects_unknown_endings_with_suggestions(self):
        from pdfmd_output import require_output_format

        cases = (
            ("a.dox", ".dox", "did you mean .docx?"),
            ("a.DOX", ".DOX", "did you mean .docx?"),
            ("a.htl", ".htl", "did you mean .html?"),
            ("a.tpy", ".tpy", "did you mean .typ?"),
            ("a.ascii.dox", ".dox", "did you mean .docx?"),
            ("a.html.bak", ".bak", None),
        )
        for name, ending, suggestion in cases:
            with self.subTest(name=name):
                with self.assertRaises(UsageError) as raised:
                    require_output_format(Path(name))
                message = str(raised.exception)
                self.assertIn(ending, message)
                self.assertIn("-t/--to", message)
                if suggestion:
                    self.assertIn(suggestion, message)

        with self.assertRaises(UsageError) as raised:
            require_output_format(Path("a.tar.gz"))
        gz_message = str(raised.exception)
        self.assertIn(".gz", gz_message)
        self.assertNotIn("did you mean", gz_message)

    def test_pandoc_output_formats_cache_skips_failures(self):
        from pdfmd_output import _PANDOC_OUTPUT_FORMATS, pandoc_output_formats

        fake_bin = "/fake/bin/pandoc"
        key = os.path.abspath(fake_bin)
        _PANDOC_OUTPUT_FORMATS.pop(key, None)
        self.addCleanup(_PANDOC_OUTPUT_FORMATS.pop, key, None)
        with mock.patch.object(pdfmd, "which", return_value=fake_bin), \
                mock.patch.object(pdfmd, "run_probe", return_value=subprocess.CompletedProcess([], 1, "", "boom")):
            self.assertEqual(pandoc_output_formats(), frozenset())
            self.assertNotIn(key, _PANDOC_OUTPUT_FORMATS)
        with mock.patch.object(pdfmd, "which", return_value=fake_bin), \
                mock.patch.object(pdfmd, "run_probe", return_value=subprocess.CompletedProcess([], 0, "jira\nxwiki\n", "")):
            self.assertEqual(pandoc_output_formats(), frozenset({"jira", "xwiki"}))
            self.assertIn(key, _PANDOC_OUTPUT_FORMATS)


class CliBase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        (self.folder / "a.md").write_text(DOCUMENT, encoding="utf-8")

    def run_pdfmd(self, *arguments, env=None):
        environment = {**os.environ, "PDFMD_NO_PROMPT": "1", **(env or {})}
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *map(str, arguments)],
                              cwd=self.folder, env=environment, capture_output=True,
                              encoding="utf-8", errors="replace")
        done.said = done.stdout + done.stderr
        return done


class WithoutPandocCli(CliBase):
    def test_unknown_ending_is_an_error_naming_the_nearest_one(self):
        for name, ending, suggestion in (("a.dox", ".dox", "did you mean .docx?"),
                                         ("a.DOX", ".DOX", "did you mean .docx?"),
                                         ("a.tar.gz", ".gz", None)):
            with self.subTest(name=name):
                done = self.run_pdfmd("a.md", "-o", name)
                self.assertEqual(done.returncode, 1, done.said)
                self.assertFalse((self.folder / name).exists())
                self.assertIn(ending, done.stderr)
                if suggestion:
                    self.assertIn(suggestion, done.stderr)
                else:
                    self.assertNotIn("did you mean", done.stderr)

    def test_unknown_ending_with_json_and_dry_run(self):
        done = self.run_pdfmd("a.md", "-o", "a.dox", "--json")
        self.assertEqual(done.returncode, 2, done.said)
        payload = json.loads(done.stdout)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["exit_code"], 2)
        self.assertEqual(payload["error"]["id"], "usage-error")
        self.assertIn("did you mean .docx?", payload["error"]["message"])
        self.assertFalse((self.folder / "a.dox").exists())

        dry = self.run_pdfmd("a.md", "-o", "a.dox", "--dry-run")
        self.assertEqual(dry.returncode, 2, dry.said)
        self.assertIn(".dox", dry.stderr)
        self.assertIn("did you mean .docx?", dry.stderr)

        dry_json = self.run_pdfmd("a.md", "-o", "a.dox", "--dry-run", "--json")
        self.assertEqual(dry_json.returncode, 2, dry_json.said)
        dry_payload = json.loads(dry_json.stdout)
        self.assertEqual(dry_payload["status"], "failed")
        self.assertEqual(dry_payload["exit_code"], 2)
        self.assertEqual(dry_payload["error"]["id"], "usage-error")
        self.assertIn("did you mean .docx?", dry_payload["error"]["message"])

    def test_no_ending_and_dotted_directory_succeed(self):
        done = self.run_pdfmd("a.md", "-o", "report", "-e", "inkmd")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertTrue((self.folder / "report.pdf").is_file())

        dotted = self.folder / "out.dox"
        dotted.mkdir()
        done = self.run_pdfmd("a.md", "-o", "out.dox", "-e", "inkmd")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertTrue((dotted / "a.pdf").is_file())

    def test_batch_dotted_directory_and_bad_filename(self):
        dotted = self.folder / "out.v1"
        dotted.mkdir()
        done = self.run_pdfmd("-b", ".", "-o", "out.v1", "-e", "inkmd")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertTrue((dotted / "a.pdf").is_file())

        bad = self.run_pdfmd("-b", ".", "-o", "a.dox")
        self.assertNotEqual(bad.returncode, 0, bad.said)
        self.assertIn("output directory", bad.said)

    def test_explicit_t_pdf_writes_pdf_to_any_ending(self):
        done = self.run_pdfmd("a.md", "-t", "pdf", "-o", "a.dox", "-e", "inkmd")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertTrue((self.folder / "a.dox").read_bytes().startswith(b"%PDF-"))

    def test_pdf_input_and_crop_reject_unknown_ending_before_running_tool(self):
        (self.folder / "paper.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        marker = self.folder / "batchocr-ran"
        tool = self.folder / "fake_batchocr.py"
        tool.write_text(
            "import sys\nfrom pathlib import Path\n"
            "if '--version' in sys.argv:\n    print('batchocr 9.9.9')\n    raise SystemExit(0)\n"
            f"Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n",
            encoding="utf-8",
        )
        env = {"PDFMD_BATCHOCR": f'"{sys.executable}" "{tool}"'}
        done = self.run_pdfmd("paper.pdf", "-o", "paper.dox", env=env)
        self.assertEqual(done.returncode, 1, done.said)
        self.assertIn("did you mean .docx?", done.stderr)
        self.assertFalse(marker.exists())

        cropped = self.run_pdfmd("paper.pdf", "--crop", "-o", "paper.dox", env=env)
        self.assertEqual(cropped.returncode, 1, cropped.said)
        self.assertIn("did you mean .docx?", cropped.stderr)
        self.assertFalse(marker.exists())


@unittest.skipUnless(PANDOC, "needs Pandoc")
class WithPandocCli(CliBase):
    def test_unknown_ending_does_not_fall_back_to_html(self):
        done = self.run_pdfmd("a.md", "-o", "a.dox")
        self.assertEqual(done.returncode, 1, done.said)
        self.assertFalse((self.folder / "a.dox").exists())
        self.assertIn(".dox", done.stderr)
        self.assertIn("did you mean .docx?", done.stderr)

    def test_explicit_t_html_accepts_unknown_ending(self):
        done = self.run_pdfmd("a.md", "-t", "html", "-o", "a.dox")
        self.assertEqual(done.returncode, 0, done.said)
        content = (self.folder / "a.dox").read_text(encoding="utf-8")
        self.assertIn("<h1", content)

    @unittest.skipUnless(TYPST, "needs Typst")
    def test_explicit_t_pdf_with_pandoc_engine_writes_pdf_not_html(self):
        done = self.run_pdfmd("a.md", "-t", "pdf", "-e", "typst", "-o", "a.dox")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertTrue((self.folder / "a.dox").read_bytes().startswith(b"%PDF-"))

    def test_report_rejects_unknown_ending_and_allows_explicit_to(self):
        chapters = self.folder / "book"
        chapters.mkdir()
        (chapters / "01-ch.md").write_text("---\nchapter: 1\n---\n\n# One\n\nText.\n", encoding="utf-8")
        bad = self.run_pdfmd("-r", str(chapters), "-o", "book.dox")
        self.assertEqual(bad.returncode, 1, bad.said)
        self.assertIn("did you mean .docx?", bad.stderr)
        self.assertFalse((self.folder / "book.dox").exists())

        good = self.run_pdfmd("-r", str(chapters), "-t", "html", "-o", "book.dox")
        self.assertEqual(good.returncode, 0, good.said)
        self.assertIn("<h1", (self.folder / "book.dox").read_text(encoding="utf-8"))

    def test_custom_lua_writer_keeps_case_and_unknown_lua_without_t_fails(self):
        writer = self.folder / "MyWriter.lua"
        writer.write_text('function Writer(doc, opts)\n  return "CUSTOM:" .. pandoc.utils.stringify(doc.blocks)\nend\n',
                          encoding="utf-8")
        good = self.run_pdfmd("a.md", "-t", "./MyWriter.lua", "-o", "a.custom")
        self.assertEqual(good.returncode, 0, good.said)
        self.assertTrue((self.folder / "a.custom").read_text(encoding="utf-8").startswith("CUSTOM:"))

        bad = self.run_pdfmd("a.md", "-o", "a.lua")
        self.assertEqual(bad.returncode, 1, bad.said)
        self.assertIn(".lua", bad.stderr)
        self.assertFalse((self.folder / "a.lua").exists())

    def test_every_pandoc_output_format_and_extension_is_accepted(self):
        from pdfmd_output import PANDOC_EXTENSION_FORMAT, require_output_format

        listing = subprocess.run([PANDOC, "--list-output-formats"], check=True,
                                 capture_output=True, text=True, encoding="utf-8")
        formats = listing.stdout.split()
        self.assertTrue(formats)
        for fmt in formats:
            with self.subTest(pandoc_format=fmt):
                self.assertIsNotNone(pdfmd.format_from_output(Path(f"a.{fmt}")))
                self.assertIsNotNone(require_output_format(Path(f"a.{fmt}")))
                self.assertIsNotNone(require_output_format(Path(f"A.{fmt.upper()}")))
        for ext in PANDOC_EXTENSION_FORMAT:
            with self.subTest(pandoc_ext=ext):
                self.assertIsNotNone(pdfmd.format_from_output(Path(f"a{ext}")))
                self.assertIsNotNone(require_output_format(Path(f"a{ext}")))
                self.assertIsNotNone(require_output_format(Path(f"A{ext.upper()}")))

    def test_pandoc_only_endings_build_real_formats(self):
        checks = (
            ("a.ipynb", '"cells"'),
            ("a.1", ".SH"),
            ("a.man", ".SH"),
            ("a.jira", "h1."),
            ("a.xhtml", "<h1"),
            ("a.wiki", "= One ="),
            ("a.fb2", "<FictionBook"),
            ("a.dj", "# One"),
        )
        known = subprocess.run([PANDOC, "--list-output-formats"], check=True, capture_output=True, text=True, encoding="utf-8").stdout.split()
        for name, marker in checks:
            with self.subTest(name=name):
                if name == "a.dj" and "djot" not in known:
                    self.skipTest("this Pandoc has no djot")        # 3.1.3
                done = self.run_pdfmd("a.md", "-o", name)
                self.assertEqual(done.returncode, 0, done.said)
                text = (self.folder / name).read_text(encoding="utf-8")
                self.assertIn(marker, text)
                if not name.endswith(".xhtml"):
                    self.assertNotIn("<!DOCTYPE html>", text)


if __name__ == "__main__":
    unittest.main()
