"""Raw LaTeX that an HTML, Typst, slide or EPUB output leaves out is named once, with the number of places and the first line."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PANDOC = shutil.which("pandoc")
TYPST = shutil.which("typst")
LUALATEX = shutil.which("lualatex")
PDFTOCAIRO = shutil.which("pdftocairo")
LOST = ("---\ntitle: T\nabstract: 'As \\textbf{x}.'\n---\n\n# One\n\nWritten as `\\textbf{x}`, it is\n\\textbf{x} here.\n\n"
        "```\n\\begin{tikzpicture}\n```\n\n\\begin{tikzpicture}\n\\draw (0,0)--(1,1);\n\\end{tikzpicture}\n")


class RawLeftArguments(unittest.TestCase):
    """Unit checks that need no Pandoc."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def test_typst_gets_raw_left_filter_when_source_may_hold_raw_latex(self):
        import pdfmd  # noqa: F401
        from pdfmd_filters import raw_left

        doc = self.root / "d.md"
        doc.write_text("One \\textbf{x}.\n", encoding="utf-8")
        args = raw_left.arguments([doc], "typst")
        self.assertTrue(args)
        self.assertEqual(args[0], "-V")
        self.assertTrue(args[1].startswith("pdfmd-raw-left="))
        self.assertEqual(args[-2], "--lua-filter")
        self.assertTrue(args[-1].endswith("raw_left.lua"))

        plain = self.root / "p.md"
        plain.write_text("Just plain text.\n", encoding="utf-8")
        self.assertEqual(raw_left.arguments([plain], "typst"), [])

        for writer in ("latex", "beamer", "docx", "lualatex"):
            with self.subTest(writer=writer):
                self.assertEqual(raw_left.arguments([doc], writer), [])


@unittest.skipUnless(PANDOC, "needs Pandoc")
class RawLatexLeftOut(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.count = 0

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def build(self, *arguments, code=0, suffix=".x", env=None):
        self.count += 1
        environment = {**os.environ, "PDFMD_CONFIG": "off", "PDFMD_NO_PROMPT": "1", **(env or {})}
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *arguments, "-o", f"out{self.count}{suffix}"],
                              cwd=self.root, env=environment, stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf-8", errors="replace")
        output = done.stdout + done.stderr
        self.assertEqual(done.returncode, code, output)
        return output, [line for line in output.splitlines() if "raw LaTeX" in line], done

    def said(self, text, *arguments, suffix=".x", env=None):
        self.write("d.md", text)
        return self.build("d.md", *(arguments or ("--to", "html")), suffix=suffix, env=env)[1]

    def test_one_warning_for_every_output_that_loses_it(self):
        for target in ("html", "epub", "revealjs", "pptx", "typst"):
            with self.subTest(target=target):
                lines = self.said("One \\textbf{x}.\n\n\\begin{theorem}\ny\n\\end{theorem}\n", "--to", target)
                self.assertEqual(len(lines), 1, lines)
                self.assertRegex(lines[0], rf"^WARN  d\.md:1: 2 pieces of raw LaTeX are left out, {target} has no place for them:")
                self.assertIn("\\textbf{x}", lines[0])

    def test_the_line_is_that_of_the_first_piece_in_the_text(self):
        lines = self.said(LOST.replace("abstract: 'As \\textbf{x}.'\n", ""))
        self.assertRegex(lines[0], r"^WARN  d\.md:8: 2 pieces")
        lines = self.said("# One\n\n```\n\\begin{tikzpicture}\n```\n\n\\begin{tikzpicture}\n\\draw (0,0)--(1,1);\n\\end{tikzpicture}\n")
        self.assertRegex(lines[0], r"^WARN  d\.md:7: 1 piece of raw LaTeX is left out")
        lines = self.said("---\ntitle: T\n---\n\nA `\\foo`{=latex} b.\n\n```{=latex}\n\\foo\n```\n")
        self.assertRegex(lines[0], r"^WARN  d\.md:5: 2 pieces")
        lines = self.said("<!--\n\\foo\n-->\n\n~~~{=latex}\n\\foo\n~~~\n")
        self.assertRegex(lines[0], r"^WARN  d\.md:6: 1 piece")

    def test_a_part_and_a_chapter_are_named(self):
        self.write("s.md", "---\ntitle: T\npdfmd-options: {parts: true}\n---\n\nStart.\n")
        self.write("parts/01.md", "# P\n\nT \\textbf{x}.\n")
        self.assertRegex(self.build("s.md", "--to", "html")[1][0].replace("\\", "/", 1), r"^WARN  parts/01\.md:3: 1 piece")
        self.write("a.md", "# A\n\nText.\n")
        self.write("b.md", "# B\n\nText.\n\n\\textbf{x}\n")
        self.assertRegex(self.build("-r", "a.md", "b.md", "--to", "html")[1][0], r"^WARN  b\.md:5: 1 piece")

    def test_report_mode_warns_for_typst(self):
        for mode in ("route", "patch"):
            with self.subTest(report_build=mode):
                self.write("a.md", f"---\nchapter: 1\npdfmd-options: {{report-build: {mode}}}\n---\n\n# A\n\nText.\n")
                self.write("b.md", "---\nchapter: 2\n---\n\n# B\n\nText.\n\n\\textbf{x}\n")
                _, lines, _ = self.build("-r", "a.md", "b.md", "--to", "typst")
                self.assertEqual(len(lines), 1, lines)
                self.assertRegex(lines[0], r"^WARN  b\.md:9: 1 piece of raw LaTeX is left out, typst has no place for it:")

    def test_nothing_is_said_where_nothing_is_lost(self):
        for text in ("Maths $\\alpha$, \\(b\\) and\n\n\\begin{align}\na &= b\n\\end{align}\n\n\\begin{equation*}c\\end{equation*}\n",
                     "Raw <b>HTML</b> and `<i>x</i>`{=html}, `\\textbf{code}`.\n",
                     "\\newcommand{\\q}[1]{\\alpha_{#1}}\n\\def\\z{y}\n\nMaths $\\q{2}$.\n",
                     "Text.\n\n\\newpage\n\n\\vspace*{1cm} \\noindent Text.\\label{x}\n\n\\setlength{\\parindent}{0pt}\n",
                     "---\ntitle: T\nheader-includes: |\n  \\usepackage{x}\n  \\foo\n---\n\nText.\n",
                     "`% only a comment`{=latex}\n", "`#text(red)[x]`{=typst}\n"):
            with self.subTest(text=text):
                self.assertEqual(self.said(text), [])

    def test_typst_is_silent_when_nothing_is_lost(self):
        for text in ("Maths $\\alpha$, \\(b\\) and\n\n\\begin{align}\na &= b\n\\end{align}\n\n\\begin{equation*}c\\end{equation*}\n",
                     "One \\md{*x*} two.\n",
                     "\\begin{md}\n*x*\n\\end{md}\n",
                     "Water is \\ce{H2O}.\n",
                     "::: {.hide}\n\\textbf{x}\n:::\n\nText.\n",
                     "---\npdfmd-options: {raw: {typst: [typst]}}\n---\n\nOne \\textbf{x}.\n",
                     "\\newcommand{\\q}[1]{\\alpha_{#1}}\n\\def\\z{y}\n\nMaths $\\q{2}$.\n",
                     "Text.\n\n\\newpage\n\n\\vspace*{1cm} \\noindent Text.\\label{x}\n\n\\setlength{\\parindent}{0pt}\n",
                     "`% only a comment`{=latex}\n",
                     "`#text(red)[x]`{=typst}\n"):
            with self.subTest(text=text):
                self.assertEqual(self.said(text, "--to", "typst"), [])
        self.assertEqual(self.said("One \\textbf{x}.\n\n\\begin{tabular}{ll}\na & b \\\\\n\\end{tabular}\n", "--to", "typst", "--raw"), [])

    def test_outputs_and_filters_that_carry_it_say_nothing(self):
        text = "One \\textbf{x}.\n"
        for target in ("latex", "docx", "beamer"):
            with self.subTest(target=target):
                self.assertEqual(self.said(text, "--to", target), [])
        self.write("bold.lua", "function RawInline(el) if el.format == 'tex' then return pandoc.Strong('x') end end\n")
        self.assertEqual(self.said(text, "--to", "html", "--lua-filter", "bold.lua"), [])
        self.assertEqual(self.said("::: {.hide}\n\\textbf{x}\n:::\n\nText.\n"), [])
        self.assertEqual(self.said("One \\md{*x*} two.\n"), [])
        self.assertEqual(self.said("---\npdfmd-options: {raw: {html: [html]}}\n---\n\nOne \\textbf{x}.\n"), [])      # said on purpose

    def test_strict_and_mute(self):
        self.write("d.md", "One \\textbf{x}.\n")
        self.build("d.md", "--to", "html", "--strict", code=1)
        self.build("d.md", "--to", "html", "--strict", "--mute", "raw-latex-left-out")
        self.build("d.md", "--to", "typst", "--strict", code=1)
        self.build("d.md", "--to", "typst", "--strict", "--mute", "raw-latex-left-out")
        _, _, done = self.build("d.md", "--to", "typst", "--json")
        payload = json.loads(done.stdout)
        self.assertIn("raw-latex-left-out", [item["id"] for item in payload["warnings"]])

    @unittest.skipUnless(TYPST, "needs Typst")
    def test_typst_engine_warns_when_raw_latex_is_dropped(self):
        self.write("d.md", "A `\\foo`{=latex} b.\n")
        _, lines, _ = self.build("d.md", "-e", "typst", suffix=".pdf")
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("typst has no place for it", lines[0])
        self.build("d.md", "-e", "typst", "--strict", code=1, suffix=".pdf")
        self.build("d.md", "-e", "typst", "--strict", "--mute", "raw-latex-left-out", suffix=".pdf")

        self.write("meta.md", "---\ntitle: T\nabstract: 'As \\textbf{x}.'\n---\n\nText.\n")
        _, meta_lines, _ = self.build("meta.md", "-e", "typst", suffix=".pdf")
        self.assertEqual(len(meta_lines), 1, meta_lines)
        self.assertRegex(meta_lines[0], r"^WARN  meta\.md:3: 1 piece of raw LaTeX is left out, typst has no place for it:")

        self.write("off.md", "One \\textbf{x}.\n")
        _, off_lines, _ = self.build("off.md", "-e", "typst", "--no-auto", "officelatex", suffix=".pdf")
        self.assertEqual(len(off_lines), 1, off_lines)
        self.build("off.md", "-e", "typst", "--no-auto", "officelatex", "--strict", code=1, suffix=".pdf")

        self.write("opt.md", "---\ntitle: T\npdfmd-options: {office: {latex: off}}\n---\n\nOne \\textbf{x}.\n")
        _, opt_lines, _ = self.build("opt.md", "-e", "typst", suffix=".pdf")
        self.assertEqual(len(opt_lines), 1, opt_lines)

    @unittest.skipUnless(TYPST, "needs Typst")
    def test_typst_engine_is_silent_for_converted_raw_latex(self):
        for name, text in (("bold.md", "One \\textbf{x}.\n"),
                           ("tab.md", "\\begin{tabular}{ll}\na & b \\\\\n\\end{tabular}\n"),
                           ("md.md", "One \\md{*x*} two.\n")):
            with self.subTest(name=name):
                self.write(name, text)
                _, lines, _ = self.build(name, "-e", "typst", "--strict", suffix=".pdf")
                self.assertEqual(lines, [])
        if LUALATEX and PDFTOCAIRO:
            self.write("tikz.md", "\\begin{tikzpicture}\n\\draw (0,0)--(1,1);\n\\end{tikzpicture}\n")
            _, lines, _ = self.build("tikz.md", "-e", "typst", "--strict", suffix=".pdf")
            self.assertEqual(lines, [])

    @unittest.skipUnless(TYPST and sys.platform != "win32", "needs Typst and POSIX shell for fake lualatex")
    def test_fallback_from_latex_to_typst_warns_once(self):
        bindir = self.root / "fake-bin"
        bindir.mkdir()
        fake = bindir / "lualatex"
        fake.write_text("#!/bin/sh\necho '! Undefined control sequence.'\nexit 1\n", encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        env = {"PATH": str(bindir) + os.pathsep + os.environ.get("PATH", "")}

        self.write("macro.md", "One \\foo{x}.\n")
        output, lines, _ = self.build("macro.md", "-e", "lualatex,typst", suffix=".pdf", env=env)
        self.assertIn("LaTeX the Typst output could not express", output)
        self.assertEqual(lines, [])

        self.write("off.md", "One \\textbf{x}.\n")
        _, off_lines, _ = self.build("off.md", "-e", "lualatex,typst", "--no-auto", "officelatex", suffix=".pdf", env=env)
        self.assertEqual(len(off_lines), 1, off_lines)
        self.build("off.md", "-e", "lualatex,typst", "--no-auto", "officelatex", "--strict", code=1, suffix=".pdf", env=env)

        self.write("bold.md", "One \\textbf{x}.\n")
        _, bold_lines, _ = self.build("bold.md", "-e", "lualatex,typst", suffix=".pdf", env=env)
        self.assertEqual(bold_lines, [])


if __name__ == "__main__":
    unittest.main()
