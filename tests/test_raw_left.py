"""Raw LaTeX that an HTML, slide or EPUB output leaves out is named once, with the number of places and the first line."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
PANDOC = shutil.which("pandoc")
LOST = ("---\ntitle: T\nabstract: 'As \\textbf{x}.'\n---\n\n# One\n\nWritten as `\\textbf{x}`, it is\n\\textbf{x} here.\n\n"
        "```\n\\begin{tikzpicture}\n```\n\n\\begin{tikzpicture}\n\\draw (0,0)--(1,1);\n\\end{tikzpicture}\n")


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
        path.write_text(text, encoding="utf-8", newline="\n")

    def build(self, *arguments, code=0):
        self.count += 1
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *arguments, "-o", f"out{self.count}.x"], cwd=self.root,
                              env={**os.environ, "PDFMD_CONFIG": "off", "PDFMD_NO_PROMPT": "1"}, stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf-8")
        output = done.stdout + done.stderr
        self.assertEqual(done.returncode, code, output)
        return output, [line for line in output.splitlines() if "raw LaTeX" in line]

    def said(self, text, *arguments):
        self.write("d.md", text)
        return self.build("d.md", *(arguments or ("--to", "html")))[1]

    def test_one_warning_for_every_output_that_loses_it(self):
        for target in ("html", "epub", "revealjs", "pptx"):
            with self.subTest(target=target):
                lines = self.said("One \\textbf{x}.\n\n\\begin{theorem}\ny\n\\end{theorem}\n", "--to", target)
                self.assertEqual(len(lines), 1, lines)
                self.assertRegex(lines[0], r"^WARN  d\.md:1: 2 pieces of raw LaTeX are left out")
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

    def test_nothing_is_said_where_nothing_is_lost(self):
        for text in ("Maths $\\alpha$, \\(b\\) and\n\n\\begin{align}\na &= b\n\\end{align}\n\n\\begin{equation*}c\\end{equation*}\n",
                     "Raw <b>HTML</b> and `<i>x</i>`{=html}, `\\textbf{code}`.\n",
                     "\\newcommand{\\q}[1]{\\alpha_{#1}}\n\\def\\z{y}\n\nMaths $\\q{2}$.\n",
                     "Text.\n\n\\newpage\n\n\\vspace*{1cm} \\noindent Text.\\label{x}\n\n\\setlength{\\parindent}{0pt}\n",
                     "---\ntitle: T\nheader-includes: |\n  \\usepackage{x}\n  \\foo\n---\n\nText.\n",
                     "`% only a comment`{=latex}\n", "`#text(red)[x]`{=typst}\n"):
            with self.subTest(text=text):
                self.assertEqual(self.said(text), [])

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


if __name__ == "__main__":
    unittest.main()
