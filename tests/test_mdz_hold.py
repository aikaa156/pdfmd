"""LaTeX and Typst that came in somebody else's `.mdz` wait for the reader's word (`lib/pdfmd_mdz/latex.py`, `lib/pdfmd_lua/held_tex.lua`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from pandoc_support import needs_pandoc  # noqa: E402
from test_mdz_own_files import OWN, OwnFiles  # noqa: E402
from test_serve_mdz import Served  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import confine, container, latex, manifest, trust  # noqa: E402

archives = OwnFiles.allow, OwnFiles.setUp, OwnFiles.build
del OwnFiles                                        # its tests run in their own file


class Rule(unittest.TestCase):
    """What TeX may have of a piece of LaTeX: the same in Python and in the filter."""

    GOOD = ["a_1^2 \\frac{\\alpha}{\\beta} \\text{for } x", "\\ce{2H2 + O2 -> 2H2O}", "\\SI{5}{\\metre\\per\\second} \\qty{3}{\\kelvin}", "\\newpage", "\\vspace{1cm}\\noindent\\textbf{a}",
            "\\begin{center}\\small a\\end{center}", "\\begin{tabular}{ll}\na & b \\\\ \\hline\n\\end{tabular}", "\\includegraphics[width=0.5\\linewidth]{p/in.png}", "a %\nb",
            "\\usepackage[version=4]{mhchem}", "\\renewcommand{\\arraystretch}{1.5}", "\\pagenumbering{roman}", "\\footnote{a \\% b \\& c}", "\\begin{tcolorbox}[colback=red!5]a\\end{tcolorbox}"]
    BAD = {"\\input{a}": "\\input", "\\input a": "\\input", "\\@@input a": "\\@@input", "\\include{a}": "\\include", "\\directlua{x}": "\\directlua", "\\openin1=a": "\\openin", "\\write18{x}": "\\write",
           "\\csname input\\endcsname a": "\\csname", "\\lccode`\\!=`\\/ \\lowercase{a}": "\\lccode", "\\catcode`\\@=11": "\\catcode", "\\char92": "\\char", "\\^^69nput": "^^", "a^^5cinput": "^^",
           "\\let\\a\\input": "\\let", "\\def\\a{\\input}": "\\a", "\\newcommand{\\a}{\\input{x}}\\a": "\\a", "\\verbatiminput{a}": "\\verbatiminput", "\\lstinputlisting{a}": "\\lstinputlisting",
           "\\includegraphics{a}": "\\includegraphics{a}", "\\includegraphics{a.mps}": "\\includegraphics{a.mps}", "\\includegraphics{\\x}": "\\includegraphics", "\\begin{filecontents}a": "\\begin{filecontents}",
           "\\usepackage{other}": "\\usepackage{other}", "\\usepackage[config=a/b]{caption}": "\\usepackage", "\\begin{tcolorbox}[graphics=a/b.png]a\\end{tcolorbox}": "\\begin{tcolorbox}", "a}b{": "}", "{a": "{",
           "a % b": "%", "\\label{a\\@input{b}}": "\\@input", "\\providecommand{\\input}{x}\\input{a}": None, "\\unknownthing": "\\unknownthing", "\\texté": "\\text"}

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.top = Path(holder.name).resolve() / "top"
        self.folder = self.top / "in" / "project"
        self.folder.mkdir(parents=True)
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("PDFMD_MDZ_CHECKED", None)
        confine.begin(self.top, self.folder, True)
        self.addCleanup(confine.begin, self.top, self.folder, False)

    def test_what_is_known(self):
        for text in self.GOOD:
            self.assertEqual(latex.checked(text), (text, ""), text)
        for text, why in self.BAD.items():
            now, what = latex.checked(text, latex.own_macros([text]))
            if why is None:                         # a name that exists already is no macro of the document: its own one gets another name
                self.assertNotRegex(now, r"\\input(?![A-Za-z])", text)
            else:
                self.assertIsNone(now, text)
                self.assertTrue(what.startswith(why), (text, what))

    def test_a_macro_of_the_document_gets_a_name_of_its_own(self):
        pieces = ["\\newcommand{\\half}{\\frac{1}{2}}", "\\def\\more#1{\\half #1}", "\\newcommand{\\bad}{\\input{a}}", "\\newcommand{\\worse}{\\bad}"]
        own = latex.own_macros(pieces)
        self.assertEqual(own, {"half", "more"})
        now = latex.checked(pieces[1], own)[0]
        self.assertEqual(now, "\\def\\mdzownmore#1{\\mdzownhalf #1}")
        self.assertEqual(latex.checked(now, latex.own_macros([now]))[0], now)            # a second look changes nothing

    def test_a_line_of_text_keeps_the_rest(self):
        self.assertEqual(" ".join(latex.without("Water \\ce{H2O} \\input{a} here").split()), "Water \\ce{H2O} {a} here")

    @needs_pandoc(3, 1, 3)
    def test_the_filter_has_the_same_rule(self):
        pieces = [*self.GOOD, *self.BAD, "\\newcommand{\\half}{\\frac{1}{2}}\\half"]
        for piece in pieces:
            own = latex.own_macros([piece])
            tree = {"pandoc-api-version": [1, 23], "meta": {}, "blocks": [{"t": "RawBlock", "c": ["latex", piece]}]}
            words, environment = confine.command(["pandoc", "-f", "json", "-t", "latex"], dict(os.environ))
            first = [str(word) for word in words if str(word).endswith("held_tex_first.lua")]
            self.assertTrue(first)
            done = subprocess.run(["pandoc", "-f", "json", "-t", "json", "--lua-filter", first[0]], input=json.dumps(tree), env=environment, cwd=self.folder, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, 0, done.stderr)
            block = json.loads(done.stdout)["blocks"][0]
            self.assertEqual(block["c"][1] if block["t"] == "RawBlock" else None, latex.checked(piece, own)[0], (piece, done.stderr))


    @needs_pandoc(3, 1, 3)
    def test_the_filter_says_other_letters_whole(self):
        """On macOS Lua's %a and %s count single bytes of a letter as letters and as spaces (Р is d0 a0, and a0 is a space there), and Pandoc runs its filters
        in the reader's locale."""
        for piece in ("\\input{Рисунок é}", "\\texté{a}"):
            tree = {"pandoc-api-version": [1, 23], "meta": {}, "blocks": [{"t": "RawBlock", "c": ["latex", piece]}]}
            words, environment = confine.command(["pandoc", "-f", "json", "-t", "latex"], {**os.environ, "LC_ALL": "en_US.UTF-8"})
            first = next(str(word) for word in words if str(word).endswith("held_tex_first.lua"))
            done = subprocess.run(["pandoc", "-f", "json", "-t", "json", "--lua-filter", first], input=json.dumps(tree).encode(), env=environment, cwd=self.folder, capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            said = done.stderr.decode("utf-8")
            self.assertIn(f"raw LaTeX {piece}: left out", said)

class Held(unittest.TestCase):
    """Whole builds of an archive that came from somewhere else."""

    allow, setUp, build = archives
    RAW = "\\zzq{1}"
    TEXT = f"""---
title: 'T {RAW}'
subtitle: 'S `{RAW}`{{=latex}}'
abstract: |
  A ${RAW}$
---

# Head {RAW} {{#a\\zzq .b k="{RAW}"}}

Inline {RAW} and `{RAW}`{{=latex}} and `{RAW}`{{=beamer}} and $x {RAW}$ and [l](http://a.b/{RAW} "{RAW}") and ![c {RAW}](p/in.png "{RAW}"){{width="{RAW}"}} note[^1].

$$ {RAW} $$

[^1]: Note {RAW}

{RAW}

```{{=tex}}
{RAW}
```

\\begin{{zzqenv}}
a
\\end{{zzqenv}}

| a {RAW} | b |
|---------|---|
| ${RAW}$ | {RAW} |

: Caption {RAW}

Term {RAW}
:   Words {RAW}

```{{.python caption="{RAW}" escapechar=| firstline="{RAW}"}}
code \\end{{Verbatim}}
```
"""
    KEYS = ("header-includes include-before include-after geometry margin papersize fontsize mainfont mainfontoptions sansfont monofont mathfont CJKmainfont fontfamily fontfamilyoptions fontenc classoption"
            " documentclass lang dir linestretch linkcolor urlcolor toccolor hyperrefoptions microtypeoptions babeloptions pagestyle indent block-headings secnumdepth toc-depth biblio-style natbiboptions"
            " biblatexoptions thanks author date institute keywords subject title-meta author-meta highlighting-macros mainfontfallback theme colortheme aspectratio logo titlegraphic").split()

    @needs_pandoc(3, 1, 3)
    def test_nothing_unknown_of_the_text_reaches_latex(self):
        made, said = self.build({"index.md": self.TEXT, "p/in.png": OWN}, "tex")
        self.assertNotRegex(made, r"\\zzq|\\(begin|end)\{zzq|\\end\{Verbatim\}[^\n]")
        self.assertIn("left out until you allow it", said)
        self.assertIn("LaTeX left out", made)

    def test_a_whole_document_of_latex_is_not_started(self):
        with self.assertRaisesRegex(AssertionError, "is a LaTeX document, which can read files of this computer"):
            self.build({"index.tex": "\\documentclass{article}\\begin{document}Hello\\end{document}"}, "pdf", main="index.tex")

    @needs_pandoc(3, 1, 3)
    def test_nothing_unknown_of_the_settings_reaches_latex(self):
        for shape in (f"'{self.RAW}'", f"['{self.RAW}']", f"'`{self.RAW}`{{=latex}}'"):
            with self.subTest(shape=shape):
                made, said = self.build({"index.md": "---\n" + "".join(f"{key}: {shape}\n" for key in self.KEYS if key not in ("documentclass", "theme")) + "---\n\nHello\n"}, "tex")
                self.assertNotIn("\\zzq", made)
                self.assertIn("Hello", made)
                self.assertIn("left out until you allow it", said)

    @needs_pandoc(3, 1, 3)
    def test_files_that_latex_would_read_wait(self):
        files = {"index.md": "---\nbibliography: b.bib\npdfmd-options: {preamble: pre.tex}\n---\n\nHello [@a]\n", "pre.tex": "\\usepackage{other}\\zzq\n", "index-preamble.tex": "\\zzq", "metadata.yaml": "header-includes: \\zzq\n",
                 "b.bib": "@book{a, title={T \\zzq{1}}, author={A B}, year={2000}}\n"}
        made, said = self.build(files, "tex")
        self.assertNotIn("zzq", re.sub(r"\\textbackslash(\{\})? ?zzq", "", made))
        self.assertIn("pre.tex", said)

    @needs_pandoc(3, 1, 3)
    def test_ordinary_documents_are_as_they_were(self):
        text = ("---\ntitle: Water\ngeometry: margin=2cm\nheader-includes: |\n  \\usepackage{mhchem}\n  \\newcommand{\\half}{\\frac{1}{2}}\n---\n\n# A {#a}\n\nIt is $\\half x$ of $\\ce{H2O}$ at \\SI{5}{\\kelvin}.\n\n"
                "\\newpage\n\n\\begin{center}\nmiddle\n\\end{center}\n\n| a | b |\n|---|---|\n| $x$ | y |\n\n: T {#tbl:a}\n\nPath C:\\\\data and 5 % of {this}.\n")
        made, said = self.build({"index.md": text}, "tex")
        self.assertNotIn("left out", said)
        self.assertNotIn("left out", made)
        own = self.build({"index.md": text}, "tex", "--trust-embedded")[0]
        made = re.sub(r"\\providecommand\{\\mdzownhalf\}\{\}\\renewcommand", r"\\newcommand", made).replace("mdzownhalf", "half")
        self.assertEqual([line.rstrip() for line in made.splitlines()], [line.rstrip() for line in own.splitlines()])

    @needs_pandoc(3, 1, 3)
    def test_what_was_saved_here_is_not_held(self):
        script = ("import sys; from pathlib import Path; sys.path[:0] = [sys.argv[1]]; import pdfmd; from pdfmd_mdz import trust; trust.record_saved(Path(sys.argv[2]))")
        files = {"index.md": "Hello \\zzq{1}\n"}
        self.assertNotIn("\\zzq", self.build(files, "tex")[0])
        subprocess.run([sys.executable, "-c", script, str(ROOT), str(self.root / "x.mdz")], env=self.env, check=True)
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "x.mdz", "-o", "mine.tex"], env=self.env, cwd=self.root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertIn("\\zzq{1}", (self.root / "mine.tex").read_text(encoding="utf-8"), done.stderr)
        self.assertNotIn("left out", done.stderr)

    @needs_pandoc(3, 1, 3)
    def test_typst_waits_too(self):
        call = "#read(\"../far\")"
        text = f"---\ntitle: 'T `{call}`{{=typst}}'\nmainfont: 'x\", read(\"a\"), \"'\nmargin: 'read(\"a\")'\nheader-includes: '`{call}`{{=typst}}'\n---\n\nInline `{call}`{{=typst}}\n\n```{{=typst}}\n{call}\n```\n\n```{{=typst}}\n#pagebreak()\n```\n"
        made, said = self.build({"index.md": text}, "typ")
        self.assertNotRegex(made, r'(?<!\\)#read\(|[:(,] *read\("')
        self.assertIn("Typst left out", made.replace("\\", ""))
        self.assertIn("#pagebreak()", made)
        self.assertIn("left out until you allow it", said)
        for option in ("template: t.typ", "pdfmd-options: {template: t.typ}", "pdfmd-options: {preamble: t.typ}"):       # of a template pdfmd makes a copy of its own
            made, said = self.build({"index.md": f"---\n{option}\n---\n\nHello\n", "t.typ": f"{call}\n$body$\n"}, "typ", "--standalone")
            self.assertNotIn("#read", made, option)
            self.assertIn("Hello", made)
            self.assertIn("t.typ", said)

    @needs_pandoc(3, 1, 3)
    def test_groff_waits_too(self):
        made, said = self.build({"index.md": "---\nheader-includes: '`.so ../far`{=ms}'\n---\n\nHello `.so ../far`{=ms}\n\n```{=ms}\n.so ../far\n```\n"}, "ms")
        self.assertNotIn(".so ../far", made)
        self.assertIn("groff left out", made)
        self.assertIn("left out until you allow it", said)


TEX = unittest.skipUnless(shutil.which("pdflatex") and shutil.which("lualatex") and shutil.which("xelatex") and shutil.which("kpsewhich") and shutil.which("pdftotext") and os.name == "posix",
                          "needs TeX Live and pdftotext")


@TEX
class Engines(unittest.TestCase):
    """The same with the engines themselves, whatever they let a text read."""

    allow, setUp, _ = archives
    ENGINES = ("pdflatex", "lualatex", "xelatex")

    def pdf(self, files: dict, engine: str, *more: str, allowed: bool = False) -> tuple[str, str]:
        path, out = self.root / "x.mdz", self.root / "o.pdf"
        out.unlink(missing_ok=True)
        with zipfile.ZipFile(path, "w") as packed:
            for name, data in files.items():
                packed.writestr(name, data)
        if allowed:
            self.allow(path)
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), str(path), "-e", engine, "-o", str(out), *more], env={**self.env, "XDG_CACHE_HOME": str(self.root / ".k")}, cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        said = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, said)
        return subprocess.run(["pdftotext", str(out), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout, said

    def tricks(self) -> list[str]:
        far = (self.away / "far.tex").as_posix()
        return [f"\\input{{{far}}}", f"\\input {far} ", f"\\begingroup\\lccode`\\!=`\\/ \\lowercase{{\\endgroup\\input{{!{far[1:].replace('/', '!')}}}}}",
                f"\\newread\\f\\openin\\f={far} \\read\\f to\\l \\l", f"\\csname @@input\\endcsname {far} ", f"\\directlua{{tex.print(io.open('{far}'):read('a'))}}", f"\\verbatiminput{{{far}}}"]

    def test_no_engine_gets_to_another_file(self):
        front = "---\npdfmd-options: {cache: {aux: true}}\n---\n\n"
        for engine in self.ENGINES:
            forms = [form for trick in self.tricks() for form in (f"```{{=latex}}\n{trick}\n```", f"${trick}$", trick)]
            with self.subTest(engine=engine):
                for run in ("first", "again"):          # the second from the cache
                    text, said = self.pdf({"index.md": front + "Hello\n\n" + "\n\n".join(forms) + "\n"}, engine)
                    self.assertIn("Hello", text)
                    self.assertIn("left out]", text)
                    self.assertNotIn("FARTEXT", text + said, run)
                text, said = self.pdf({"index.md": "---\nheader-includes: |\n  " + "\n  ".join(self.tricks()) + "\n---\n\nHello\n"}, engine)
                self.assertNotIn("FARTEXT", text + said)

    def test_latex_takes_its_own_files_not_those_of_the_archive(self):
        marked = "\\typeout{RANHERE}\\AtBeginDocument{RANHERE}"
        files = {"index.md": "---\npdfmd-options: {column-estimate: measure}\n---\n\nHello\n\n| a | b |\n|---|---|\n| c | d |\n\n![x](in.png)\n", "in.png": OWN, "booktabs.sty": marked, "xcolor.sty": marked, "pdfmd/tex/xcolor.sty": marked, "hyperref.cfg": marked,
                 "article.cls": marked, "luaotfload-main.lua": "texio.write_nl('RANHERE') os.exit(1)", "graphics.cfg": marked}
        for engine in self.ENGINES:
            with self.subTest(engine=engine):
                text, said = self.pdf(files, engine)
                self.assertIn("Hello", text)
                self.assertNotIn("RANHERE", text + said)
                self.assertNotIn("measurement failed", said)

    def test_a_temporary_folder_behind_a_link(self):
        """As on a Mac, where /var is a link: TeX is to take the folder that it works in by both of its names."""
        (self.root / "real").mkdir()
        (self.root / "link").symlink_to(self.root / "real", target_is_directory=True)
        self.env["TMPDIR"] = str(self.root / "link")
        for engine in self.ENGINES:
            with self.subTest(engine=engine):
                text, said = self.pdf({"index.md": "Hello\n\n![x](in.png)\n", "in.png": OWN}, engine)
                self.assertIn("Hello", text)
                self.assertNotIn("left out", said)

    def test_after_a_yes_the_files_of_the_archive_are_read(self):
        files = {"index.md": "---\npdfmd-options: {preamble: pre.tex}\n---\n\nHello \\own\n\n\\input{t.tex}\n", "t.tex": "Nearby\n", "pre.tex": "\\usepackage{mine}\n", "mine.sty": "\\newcommand{\\own}{Ownwords}\n"}
        for allowed in (False, True):
            for engine in self.ENGINES:
                with self.subTest(engine=engine, allowed=allowed):
                    text, said = self.pdf(files, engine, allowed=allowed)
                    self.assertEqual(re.findall("Ownwords|Nearby|left out", text), ["Ownwords", "Nearby"] if allowed else ["left out", "left out"], said)

    def test_a_text_that_uses_packages_builds_without_what_loaded_them(self):
        body = ("\\cref{x} \\uline{u} \\hl{h} \\enquote{q} \\captionof{figure}{Cap} \\FloatBarrier\n\n\\begin{multicols}{2}\ninside\n\\end{multicols}\n\n\\begin{tcolorbox}[colback=red]\nbox\n\\end{tcolorbox}\n\n"
                "\\begin{wrapfigure}{r}{3cm}\nfig\n\\end{wrapfigure}\n\n\\begin{tabularx}{\\textwidth}{XX}\na & \\makecell{b\\\\c} \\\\ \\midrule\n\\multirow{2}{*}{d} & \\cellcolor{red} e\n\\end{tabularx}\n")
        for engine in self.ENGINES:
            with self.subTest(engine=engine):
                text, _ = self.pdf({"index.md": "---\npdfmd-options: {preamble: pre.tex}\n---\n\n" + body, "pre.tex": "\\input{all}\n"}, engine)
                for word in ("inside", "box", "fig", "Cap"):
                    self.assertIn(word, text)


class InTheWindow(Served):
    """Colophon's live view has no TeX, and shows what a PDF will not have."""

    @needs_pandoc(3, 1, 3)
    def test_the_live_view_says_what_waits(self):
        text = "Hello $x^2$ and $\\input{a}$\n\n```{=latex}\n\\input{a}\n```\n"
        self.serve(self.pack({"report.md": text}))
        shown = self.ask("POST", "/api/render", {"path": "report.md", "text": text})
        self.assertEqual(shown["html"].count("[LaTeX left out]"), 2)
        self.assertNotIn("outside the project folder", json.dumps(shown["warnings"]))
        code = self.ask("GET", "/api/mdz")["code"]
        self.assertEqual([item["kind"] for item in code["files"]], ["latex"])
        self.ask("PUT", "/api/mdz", {"code": "once", "shown": code["shown"]})
        self.assertNotIn("left out", self.ask("POST", "/api/render", {"path": "report.md", "text": text})["html"])


class Question(unittest.TestCase):
    """One question with the filters, for the file as it is."""

    def items(self, files: dict) -> list:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.mdz"
            with zipfile.ZipFile(path, "w") as packed:
                for name, data in files.items():
                    packed.writestr(name, data)
            found = container.read(path, container.Limits())
            return trust.inspect_code(found, manifest.Manifest(), "index.md")

    def test_what_is_asked_about(self):
        for files, asked in (({"index.md": "Hello $\\ce{H2O}$ \\newpage and C:\\\\data\n"}, []), ({"index.md": "`\\input{a}`\n\n    \\input{b}\n"}, []), ({"index.md": "\\input{a}\n"}, ["index.md"]),
                             ({"index.md": "---\nheader-includes: \\usetikzlibrary{calc}\n---\n\nA\n"}, ["index.md"]), ({"index.md": "A\n", "a.sty": "x", "metadata.yaml": "title: '\\write18{a}'\n"}, ["a.sty", "metadata.yaml"]),
                             ({"index.md": "```{=typst}\n#read(\"a\")\n```\n"}, ["index.md"]), ({"index.md": "```{=ms}\n.so a\n```\n"}, ["index.md"]), ({"index.md": "A\n", "index.lua": "return {}", "b.tex": "\\input{c}"}, ["index.lua", "b.tex"])):
            self.assertEqual(sorted(item.path for item in self.items(files)), sorted(asked), files)

    def test_another_command_is_another_question_and_other_words_are_not(self):
        first, words, command = (trust.code_digest(self.items({"index.md": text})) for text in ("One\n\n\\input{a}\n", "Two and more\n\n\\input{a}\n", "One\n\n\\input{b}\n"))
        self.assertEqual(first, words)
        self.assertNotEqual(first, command)

    def test_the_question_says_what_it_may_do(self):
        latex_only, both = self.items({"index.md": "\\input{a}\n"}), self.items({"index.md": "\\input{a}\n", "index.lua": "return {}"})
        self.assertIn("read", trust.what_it_can_do(latex_only))
        self.assertNotEqual(trust.what_it_can_do(latex_only), trust.what_it_can_do(both))


if __name__ == "__main__":
    unittest.main()
