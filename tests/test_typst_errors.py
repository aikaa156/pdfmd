"""Typst errors name the document, part or included file and line when uniquely matched."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

import pdfmd  # noqa: E402

PANDOC = shutil.which("pandoc")
TYPST = shutil.which("typst")

REPRO_DOC = "---\ntitle: T\n---\n\n# One\n\n```{=typst}\n#undefinedthing()\n```\n"
REPRO_TYPST = (
    "error: unknown variable: undefinedthing\n"
    "    ┌─ toPdfViaTempFile59469-0.typ:159:1\n"
    "    │\n"
    "159 │ #undefinedthing()\n"
    "    │  ^^^^^^^^^^^^^^\n"
    "\n"
    "Error producing PDF.\n"
)


class TypstErrorUnit(unittest.TestCase):
    """Unit checks requiring no Pandoc or Typst."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()

    def write(self, name: str, text: str) -> Path:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_exact_reproduction_place_and_rewrite(self):
        from pdfmd_tex import failure

        doc = self.write("d.md", REPRO_DOC)
        place = failure.typst_error_place(str(doc), REPRO_TYPST, sources=[doc])
        self.assertEqual(place, (doc, 8, "159", "#undefinedthing()"))

        rewritten, first = failure.rewrite_typst_error(REPRO_TYPST, str(doc), sources=[doc])
        self.assertEqual(first, (doc, 8, "159", "#undefinedthing()"))
        self.assertNotIn("toPdfViaTempFile", rewritten)
        self.assertIn(f"┌─ {pdfmd.display_path(doc)}:8\n", rewritten)
        self.assertIn("  8 │ #undefinedthing()\n", rewritten)
        self.assertIn("    │  ^^^^^^^^^^^^^^\n", rewritten)

    def test_ambiguous_or_missing_matches_never_guess(self):
        from pdfmd_tex import failure

        dup = self.write("dup.md", "---\ntitle: T\n---\n\n# One\n\n```{=typst}\n#undefinedthing()\n```\n\n```{=typst}\n#undefinedthing()\n```\n")
        self.assertIsNone(failure.typst_error_place(str(dup), REPRO_TYPST, sources=[dup]))
        rewritten, first = failure.rewrite_typst_error(REPRO_TYPST, str(dup), sources=[dup])
        self.assertIsNone(first)
        self.assertEqual(rewritten, REPRO_TYPST)

        p1 = self.write("parts/01.md", "# A\n\n#undefinedthing()\n")
        p2 = self.write("parts/02.md", "# B\n\n#undefinedthing()\n")
        self.assertIsNone(failure.typst_error_place("REPORT", REPRO_TYPST, sources=[p1, p2]))
        rewritten, first = failure.rewrite_typst_error(REPRO_TYPST, "REPORT", sources=[p1, p2])
        self.assertIsNone(first)
        self.assertEqual(rewritten, REPRO_TYPST)

        template_err = (
            "error: unknown variable: nope\n"
            "    ┌─ toPdfViaTempFile12-0.typ:40:17\n"
            "    │\n"
            " 40 │ #set text(font: nope)\n"
            "    │                 ^^^^\n"
        )
        doc = self.write("d.md", REPRO_DOC)
        self.assertIsNone(failure.typst_error_place(str(doc), template_err, sources=[doc]))
        rewritten, first = failure.rewrite_typst_error(template_err, str(doc), sources=[doc])
        self.assertIsNone(first)
        self.assertEqual(rewritten, template_err)

    def test_inline_caret_fallback_and_short_span_guard(self):
        from pdfmd_tex import failure

        doc = self.write("inline.md", "---\ntitle: T\n---\n\n# One\n\nHello `#undefinedinline()`{=typst} world.\n")
        inline_err = (
            "error: unknown variable: undefinedinline\n"
            "    ┌─ toPdfViaTempFile99-0.typ:159:7\n"
            "    │\n"
            "159 │ Hello #undefinedinline() world.\n"
            "    │        ^^^^^^^^^^^^^^^\n"
        )
        place = failure.typst_error_place(str(doc), inline_err, sources=[doc])
        self.assertEqual(place, (doc, 7, "159", "Hello #undefinedinline() world."))

        dup_inline = self.write("dup_inline.md", "A `#undefinedinline()`{=typst}\nB `#undefinedinline()`{=typst}\n")
        self.assertIsNone(failure.typst_error_place(str(dup_inline), inline_err, sources=[dup_inline]))

        short_err = (
            "error: expected expression\n"
            "    ┌─ toPdfViaTempFile99-0.typ:159:8\n"
            "    │\n"
            "159 │ #let x = \n"
            "    │         ^\n"
        )
        short_doc = self.write("short.md", "a = 1\nb = 2\n")
        self.assertIsNone(failure.typst_error_place(str(short_doc), short_err, sources=[short_doc]))

    def test_multiline_snippet_uses_failing_line(self):
        from pdfmd_tex import failure

        doc = self.write("multi.md", "---\ntitle: T\n---\n\n# One\n\n```{=typst}\n#let ok = 1\n#badcall()\n```\n")
        err = (
            "error: unknown variable: badcall\n"
            "    ┌─ toPdfViaTempFile55-0.typ:160:1\n"
            "    │\n"
            "159 │ #let ok = 1\n"
            "160 │ #badcall()\n"
            "    │  ^^^^^^^\n"
        )
        rewritten, place = failure.rewrite_typst_error(err, str(doc), sources=[doc])
        self.assertEqual(place, (doc, 9, "160", "#badcall()"))
        self.assertIn(f"┌─ {pdfmd.display_path(doc)}:9\n", rewritten)
        self.assertIn("    │ #let ok = 1\n", rewritten)
        self.assertIn("  9 │ #badcall()\n", rewritten)
        self.assertIn("    │  ^^^^^^^\n", rewritten)

    def test_real_included_typ_file_is_kept_verbatim(self):
        from pdfmd_tex import failure

        helper = self.write("helper.typ", "#let ok = 1\n#badhelper()\n")
        doc = self.write("d.md", '```{=typst}\n#include "helper.typ"\n```\n')
        err = (
            "error: unknown variable: badhelper\n"
            "  ┌─ helper.typ:2:1\n"
            "  │\n"
            "2 │ #badhelper()\n"
            "  │  ^^^^^^^^^\n"
            "\n"
            "  while including `helper.typ` at toPdfViaTempFile59648-0.typ:159:1\n"
            '    include "helper.typ"\n'
        )
        old_cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, old_cwd)
        place = failure.typst_error_place(str(doc), err, sources=[doc])
        self.assertEqual(place, (helper, 2, "2", "#badhelper()"))
        rewritten, _ = failure.rewrite_typst_error(err, str(doc), sources=[doc])
        self.assertIn("┌─ helper.typ:2:1\n", rewritten)

    def test_report_engine_failure_emits_typst_error_location_once(self):
        from pdfmd_tex import failure

        failure.SHOWN_LOCATIONS.clear()
        doc = self.write("d.md", REPRO_DOC)
        result = subprocess.CompletedProcess(["pandoc"], 43, "", REPRO_TYPST)
        first_out = StringIO()
        with redirect_stderr(first_out):
            failure.report_engine_failure(str(doc), "typst", result, [], False, sources=[doc])
        second_out = StringIO()
        with redirect_stderr(second_out):
            failure.report_engine_failure(str(doc), "typst", result, [], False, sources=[doc])
        self.assertIn("Typst line 159, line 8 of", first_out.getvalue())
        self.assertIn("d.md: #undefinedthing()", first_out.getvalue())
        self.assertNotIn("Typst line 159", second_out.getvalue())

    def test_summary_and_engine_failure_reason(self):
        from pdfmd_result.summary import summary

        rewritten = (
            "error: unknown variable: undefinedthing\n"
            "    ┌─ d.md:8\n"
            "    │\n"
            "  8 │ #undefinedthing()\n"
        )
        self.assertEqual(summary(rewritten), "d.md:8: unknown variable: undefinedthing")
        self.assertEqual(summary(REPRO_TYPST), "unknown variable: undefinedthing")
        real_file = (
            "error: unknown variable: badhelper\n"
            "  ┌─ helper.typ:2:1\n"
            "  │\n"
            "2 │ #badhelper()\n"
        )
        self.assertEqual(summary(real_file), "helper.typ:2:1: unknown variable: badhelper")
        self.assertEqual(
            summary("Error producing PDF.\nerror: font fallback list must not be empty\n"),
            "font fallback list must not be empty",
        )
        self.assertEqual(pdfmd.engine_failure_reason(REPRO_TYPST), "error: unknown variable: undefinedthing")


@unittest.skipUnless(PANDOC and TYPST, "needs Pandoc and Typst")
class TypstErrorCli(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()

    def write(self, name: str, text: str) -> Path:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_pdfmd(self, *arguments):
        env = {**os.environ, "PDFMD_CONFIG": "off", "PDFMD_NO_PROMPT": "1"}
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *map(str, arguments)],
                              cwd=self.folder, env=env, capture_output=True,
                              encoding="utf-8", errors="replace")
        done.said = done.stdout + done.stderr
        return done

    def test_exact_reproduction_names_line_8_and_keeps_original_in_record(self):
        self.write("d.md", REPRO_DOC)
        done = self.run_pdfmd("d.md", "-e", "typst", "--build-log=on")
        self.assertEqual(done.returncode, 1, done.said)
        self.assertIn("d.md:8", done.stdout)
        self.assertNotIn("toPdfViaTempFile", done.stdout)
        self.assertIn("line 8 of d.md", done.stderr)

        record_match = re.search(r"full record:\s*(.+)", done.said)
        self.assertIsNotNone(record_match, done.said)
        record_path = Path(record_match.group(1).strip()).expanduser()
        record_text = record_path.read_text(encoding="utf-8")
        self.assertIn("toPdfViaTempFile", record_text)
        self.assertRegex(record_text, r"toPdfViaTempFile[^:]*\.typ:\d+:1")

    def test_json_output_reports_source_line_and_summary(self):
        doc = self.write("d.md", REPRO_DOC)
        done = self.run_pdfmd("d.md", "-e", "typst", "--json")
        self.assertEqual(done.returncode, 1, done.said)
        payload = json.loads(done.stdout)
        self.assertEqual(payload["status"], "failed")
        locs = [item for item in payload["warnings"] if item["id"] == "typst-error-location"]
        self.assertEqual(len(locs), 1, done.stdout)
        self.assertEqual(locs[0]["line"], 8)
        self.assertTrue(os.path.samefile(locs[0]["source"], doc))
        self.assertIn("d.md:8", payload["error"]["message"])
        self.assertNotIn("toPdfViaTempFile", payload["error"]["message"])
        self.assertIn("d.md:8", payload["error"]["summary"])
        self.assertIn("unknown variable: undefinedthing", payload["error"]["summary"])

    def test_ambiguous_duplicate_keeps_typst_words(self):
        self.write("dup.md", "---\ntitle: T\n---\n\n# One\n\n```{=typst}\n#undefinedthing()\n#undefinedthing()\n```\n")
        done = self.run_pdfmd("dup.md", "-e", "typst", "--json")
        self.assertEqual(done.returncode, 1, done.said)
        payload = json.loads(done.stdout)
        self.assertEqual([w for w in payload["warnings"] if w["id"] == "typst-error-location"], [])
        self.assertIn("toPdfViaTempFile", payload["error"]["message"])

    def test_parts_and_reports_name_the_right_file_and_line(self):
        self.write("book.md", "---\ntitle: Book\npdfmd-options: {parts: auto}\n---\n\n# Book\n")
        part = self.write("parts/02-body.md", "---\ntitle: Body\n---\n\n# Body\n\n```{=typst}\n#undefinedpart()\n```\n")
        done = self.run_pdfmd("book.md", "-e", "typst", "--json")
        self.assertEqual(done.returncode, 1, done.said)
        payload = json.loads(done.stdout)
        locs = [w for w in payload["warnings"] if w["id"] == "typst-error-location"]
        self.assertEqual(len(locs), 1, done.stdout)
        self.assertEqual(locs[0]["line"], 8)
        self.assertTrue(os.path.samefile(locs[0]["source"], part))
        self.assertIn("02-body.md:8", payload["error"]["message"])

        for mode in ("route", "patch"):
            with self.subTest(report_build=mode):
                self.write("01-intro.md", f"---\nchapter: 1\npdfmd-options: {{report-build: {mode}}}\n---\n\n# Intro\n")
                ch2 = self.write("02-ch.md", "---\nchapter: 2\n---\n\n# Two\n\n```{=typst}\n#undefinedreport()\n```\n")
                rep = self.run_pdfmd("-r", "01-intro.md", "02-ch.md", "-e", "typst", "--build-log=on")
                self.assertEqual(rep.returncode, 1, rep.said)
                self.assertIn(f"{ch2.name}:8", rep.stdout)
                self.assertNotIn("toPdfViaTempFile", rep.stdout)
                match = re.search(r"full record:\s*(.+)", rep.said)
                self.assertIsNotNone(match, rep.said)
                rec = Path(match.group(1).strip()).expanduser().read_text(encoding="utf-8")
                self.assertIn("toPdfViaTempFile", rec)

    def test_included_header_obsidian_note_and_typst_include(self):
        head = self.write("head.typ", "// header\n#let ok = 1\n#badheaderfn()\n")
        self.write("with_head.md", "---\ntitle: T\n---\n\nText.\n")
        done = self.run_pdfmd("with_head.md", "-e", "typst", "-H", str(head))
        self.assertEqual(done.returncode, 1, done.said)
        self.assertIn("head.typ:3", done.stdout)
        self.assertNotIn("toPdfViaTempFile", done.stdout)

        self.write("inc.md", "# Note\n\n```{=typst}\n#badobsidian()\n```\n")
        self.write("main.md", "---\ntitle: T\npdfmd-options: {flavour: obsidian}\n---\n\n![[inc]]\n")
        obs = self.run_pdfmd("main.md", "-e", "typst")
        self.assertEqual(obs.returncode, 1, obs.said)
        self.assertIn("inc.md:4", obs.stdout)
        self.assertNotIn("toPdfViaTempFile", obs.stdout)

        self.write("helper.typ", "#let ok = 1\n#badhelper()\n")
        self.write("incl.md", '---\ntitle: T\n---\n\n```{=typst}\n#include "helper.typ"\n```\n')
        inc = self.run_pdfmd("incl.md", "-e", "typst")
        self.assertEqual(inc.returncode, 1, inc.said)
        self.assertIn("helper.typ:2:1", inc.stdout)


if __name__ == "__main__":
    unittest.main()
