"""An archive by somebody else is built from the files that came in it (`lib/pdfmd_mdz/confine.py`, `lib/pdfmd_lua/own_files.lua`)."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from pandoc_support import needs_pandoc  # noqa: E402
from test_serve_mdz import Served  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import confine  # noqa: E402

PICTURE = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
OWN = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


class OwnFiles(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.away = self.root / "away"
        self.away.mkdir()
        for name, text in {"far.md": "FARTEXT", "far.tex": "FARTEXT", "far.css": "p{content:'FARTEXT'}", "far.csv": "FARTEXT,1\n2,3\n", "far.yaml": "title: FARTEXT\n",
                           "far.bib": "@article{s, title={FARTEXT}, author={A B}, year={2000}}\n"}.items():
            (self.away / name).write_text(text, encoding="utf-8")
        (self.away / "far.png").write_bytes(PICTURE)
        self.env = {**{key: value for key, value in os.environ.items() if not key.startswith("PDFMD_MDZ")}, "PDFMD_NO_PROMPT": "1",
                    **{name: str(self.root / folder) for name, folder in (("XDG_CONFIG_HOME", "c"), ("APPDATA", "c"), ("XDG_DATA_HOME", "d"), ("LOCALAPPDATA", "d"), ("XDG_CACHE_HOME", "k"))}}

    def build(self, files: dict, target: str = "html", *more: str, main: str = "index.md", name: str = "x.mdz") -> tuple[str, str]:
        """What a build of an archive with these files holds, pictures as their bytes in base64, and what the run said."""
        path = self.root / name
        with zipfile.ZipFile(path, "w") as packed:
            for key, value in files.items():
                packed.writestr(key, json.dumps(value) if isinstance(value, dict) else value)
        out = self.root / f"out.{target}"
        out.unlink(missing_ok=True)
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), str(path), "--entry", main, "--to", target, "-o", str(out), *more], env=self.env, cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        said = done.stdout + done.stderr
        self.assertTrue(out.is_file(), said)
        if zipfile.is_zipfile(out):
            with zipfile.ZipFile(out) as made:
                return " ".join(base64.b64encode(data).decode() if item.endswith((".png", ".jpg")) else data.decode("utf-8", "replace")
                                for item in made.namelist() for data in [made.read(item)]), said
        text = out.read_text(encoding="utf-8")
        for packed in re.findall(r"data:text/css[^,]*;base64,([A-Za-z0-9+/=]+)", text):
            text += base64.b64decode(packed).decode("utf-8", "replace")
        return text, said

    def allow(self, path: Path) -> None:
        """What a yes for good does: the code and the LaTeX of this archive may run, and it still has only its own files."""
        script = ("import sys; from pathlib import Path; sys.path[:0] = [sys.argv[1]]; import pdfmd; from pdfmd_mdz import container, manifest, trust; path = Path(sys.argv[2]); "
                  "found = container.read(path, container.Limits()); said = manifest.parse(container.read_file(found, manifest.NAME)) if found.find(manifest.NAME) else manifest.Manifest(); "
                  "items = trust.inspect_code(found, said, ''); assert items; trust.remember_trust(path, trust.code_digest(items), trust.archive_digest(path), [item.path for item in items])")
        subprocess.run([sys.executable, "-c", script, str(ROOT), str(path)], env={**self.env, "PYTHONDONTWRITEBYTECODE": "1"}, check=True)

    def assertOwn(self, made: str, said: str, what: str) -> None:
        self.assertNotIn("FARTEXT", made, what)
        self.assertNotIn(base64.b64encode(PICTURE).decode().rstrip("=")[:80], made, what)
        self.assertIn("is not in the .mdz", said.replace("names a file that is not", "is not"), what)

    def cases(self) -> dict[str, dict]:
        far = self.away.as_posix()
        up = "../" * 40 + far.lstrip("/").split(":/")[-1]
        return {
            "a picture": {"index.md": f"![x]({far}/far.png)\n"},
            "a picture by its URL": {"index.md": f"![x](file://{'' if far.startswith('/') else '/'}{far}/far.png)\n"},
            "a picture above the archive": {"index.md": f"![x]({up}/far.png)\n"},
            "a piece of HTML": {"index.md": f"<img src=\"{far}/far.png\">\n\n<link rel=\"stylesheet\" href='{far}/far.css'>\n"},
            "a style": {"index.md": f"<style>@import url({far}/far.css); p{{background:url(\"{far}/far.png\")}}</style>\n\ntext\n"},
            "settings": {"index.md": f"---\nbibliography: {far}/far.bib\nnocite: '@*'\ncss: {far}/far.css\nabstract: '![x]({far}/far.png)'\npdfmd-options: {{yaml: {far}/far.yaml}}\n---\ntext\n"},
            "a style sheet of the archive": {"index.md": "---\ncss: s.css\n---\ntext\n", "s.css": f"body{{background:url({far}/far.png)}}"},
            "a drawing of the archive": {"index.md": "![x](p.svg)\n", "p.svg": f'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><image href="{far}/far.png" width="9" height="9"/></svg>'},
            "a table of the archive": {"index.md": "::: {.csv file=\"d.csv\"}\n:::\n", "d.csv": f"a,b\n![x]({far}/far.png),2\n"},
        }

    @needs_pandoc(3, 1, 3)
    def test_a_page_holds_only_what_came_in_the_archive(self):
        for what, files in self.cases().items():
            with self.subTest(what):
                self.assertOwn(*self.build(files), what)

    @needs_pandoc(3, 1, 3)
    def test_so_does_a_word_file(self):
        far = self.away.as_posix()
        files = {"index.md": f"![x]({far}/far.png)\n\n\\input{{{far}/far.tex}}\n\n\\includegraphics{{{far}/far.png}}\n\n![y](p.png)\n", "p.png": OWN}
        made, said = self.build(files, "docx")
        self.assertOwn(made, said, "docx")
        self.assertIn(base64.b64encode(OWN).decode(), made)

    @needs_pandoc(3, 1, 3)
    def test_latex_gets_no_path_from_elsewhere(self):
        far = self.away.as_posix()
        for what, files in {"raw": {"index.md": f"A \\input{{{far}/far.tex}} b\n\n```{{=latex}}\n\\includegraphics{{{far}/far.png}}\n```\n"},
                            "a header": {"index.md": f"---\nheader-includes: '\\input{{{far}/far.tex}}'\n---\ntext\n"},
                            "a preamble": {"index.md": "---\npdfmd-options: {preamble: p.tex}\n---\ntext\n", "p.tex": f"\\input{{{far}/far.tex}}\n"},
                            "a diagram": {"index.md": f"```{{.tikz}}\n\\node{{\\input{{{far}/far.tex}}}};\n```\n"}}.items():
            with self.subTest(what):
                made, said = self.build(files, "latex")
                self.assertOwn(made, said, what)
                self.assertNotIn("far.", made)

    @needs_pandoc(3, 1, 3)
    def test_what_came_in_the_archive_is_used_from_any_of_its_folders(self):
        text = ("---\ntitle: A / B\nsubtitle: /r/askscience\nbibliography: ../refs.bib\ncss: ../s.css\n---\n[@s] ![x](../p/in.png)\n\n<img src=\"../p/in.png\"> <a href=\"/home/x\">a link</a>\n\n"
                "<style>p{color:blue} .a::before{content:\"\\201C\"}</style>\n\n<div class=\"k\"><p>a part</p></div>\n")
        made, said = self.build({"docs/index.md": text, "p/in.png": OWN, "refs.bib": "@article{s, title={Nearby}, author={A B}, year={2000}}\n",
                                 "s.css": "body{color:green;background:url(p/in.png)}"}, main="docs/index.md")
        self.assertNotIn("is not in the .mdz", said)
        for part in ("Nearby", "/r/askscience", "a link", "a part", "color:blue", base64.b64encode(OWN).decode()):
            self.assertIn(part, made)

    @needs_pandoc(3, 1, 3)
    def test_the_persons_own_settings_still_name_their_files(self):
        config = self.root / "c" / "pdfmd"
        config.mkdir(parents=True)
        (config / "metadata.yaml").write_text(f"bibliography: {self.away.as_posix()}/far.bib\n", encoding="utf-8")
        files = {"index.md": "text [@s]\n", "p.png": OWN}
        made, said = self.build(files, "html", "--metadata-file", str(config / "metadata.yaml"))
        self.assertIn("FARTEXT", made, said)
        made, said = self.build({"index.md": f"![x]({self.away.as_posix()}/far.png)\n"}, "html", "--trust-embedded")
        self.assertIn(base64.b64encode(PICTURE).decode(), made, said)

    @needs_pandoc(3, 1, 3)
    def test_a_folder_is_built_as_before(self):
        folder = self.root / "project"
        folder.mkdir()
        (folder / "index.md").write_text(f"![x]({self.away.as_posix()}/far.png)\n", encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "index.md", "--to", "html", "--self-contained", "-o", "o.html"], env=self.env, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertIn(base64.b64encode(PICTURE).decode(), (folder / "o.html").read_text(encoding="utf-8"), done.stdout + done.stderr)

    @unittest.skipUnless(shutil.which("pdflatex") and shutil.which("kpsewhich") and os.name == "posix", "needs TeX Live")
    @needs_pandoc(3, 1, 3)
    def test_a_pdf_has_the_pictures_and_texts_of_the_archive(self):
        path = self.root / "x.mdz"
        with zipfile.ZipFile(path, "w") as packed:
            packed.writestr("docs/index.md", "![x](../p/in.png)\n\n\\includegraphics{../p/in.png}\n\n\\input{../t.tex}\n")
            packed.writestr("p/in.png", OWN)
            packed.writestr("t.tex", "Nearby\n")
        for asked in ("waits", "allowed"):
            with self.subTest(asked):
                done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), str(path), "--entry", "docs/index.md", "--pdf-engine=pdflatex", "-o", str(self.root / "o.pdf")],
                                      env=self.env, cwd=self.root, capture_output=True, text=True, encoding="utf-8", errors="replace")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(re.findall(r"raw LaTeX (.*?): left out", done.stdout + done.stderr), ["\\input{../t.tex}"] if asked == "waits" else [])
                self.assertNotIn("is not in the .mdz", done.stdout + done.stderr)
                self.allow(path)

    def pdf(self, body: str, engine: str, options: str = "", allowed: bool = False) -> tuple[subprocess.CompletedProcess, str]:
        """A PDF of an archive whose text keeps LaTeX's files in the cache, which lies in a folder with a dot before its name as `~/.cache` does."""
        path, out = self.root / "x.mdz", self.root / "o.pdf"
        out.unlink(missing_ok=True)
        with zipfile.ZipFile(path, "w") as packed:
            packed.writestr("index.md", f"---\npdfmd-options: {{cache: {{aux: true}}, pdf-engine: {engine}{options}}}\n---\n\n{body}\n")
            packed.writestr("t.tex", "Nearby\n")
            packed.writestr("in.png", OWN)
        if allowed:
            self.allow(path)
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), str(path), "-o", str(out)], env={**self.env, "XDG_CACHE_HOME": str(self.root / ".k")}, cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        text = subprocess.run(["pdftotext", str(out), "-"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout if out.is_file() else ""
        return done, text

    LATEX = unittest.skipUnless(shutil.which("pdflatex") and shutil.which("lualatex") and shutil.which("kpsewhich") and shutil.which("pdftotext") and os.name == "posix",
                                "needs TeX Live and pdftotext")

    @LATEX
    def test_a_pdf_is_built_through_the_latex_cache(self):
        for engine in ("pdflatex", "lualatex"):
            for run in ("first", "again"):
                with self.subTest(engine=engine, run=run):
                    done, text = self.pdf("Hello\n\n![x](in.png)\n\n\\input{t.tex}", engine, allowed=True)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    self.assertIn("Nearby", text)
                    self.assertNotIn("left out", done.stdout + done.stderr)

    @LATEX
    def test_the_latex_cache_opens_no_other_file(self):
        far = (self.away / "far.tex").as_posix()
        hidden = self.root / ".h"
        hidden.mkdir()
        (hidden / "far.tex").write_text("FARTEXT", encoding="utf-8")
        half = far.lstrip("/").split("/", 1)
        tricks = {"its path": f"\\input{{{far}}}", "a path in two pieces": f"\\def\\x{{/{half[0]}}}\\input{{\\x/{half[1]}}}",
                  "a slash by its number": f"\\begingroup\\lccode`\\!=`\\/ \\lowercase{{\\endgroup\\input{{!{far[1:].replace('/', '!')}}}}}",
                  "a hidden folder": f"\\def\\x{{{self.root.as_posix()}}}\\input{{\\x/.h/far.tex}}",
                  "a way up from TeX's own folder": "\\def\\u{..}\\input{\\u/\\u/away/far.tex}",
                  "a file opened to be read": f"\\newread\\f\\def\\x{{/{half[0]}}}\\openin\\f=\\x/{half[1]} \\read\\f to\\l \\l"}
        for engine in ("pdflatex", "lualatex"):
            for what, trick in tricks.items():
                with self.subTest(engine=engine, trick=what):
                    done, text = self.pdf(f"Hello\n\n```{{=latex}}\n{trick}\n```", engine)
                    self.assertNotIn("FARTEXT", text + done.stdout + done.stderr)

    @LATEX
    def test_a_kit_that_is_installed_in_the_tex_tree_is_the_readers_own(self):
        kit, home = self.root / "dev" / "labkit", self.root / "texmf"
        (kit / "library").mkdir(parents=True)
        (kit / "library" / "words.tex").write_text("\\def\\kitwords{KITWORDS}", encoding="utf-8")
        (kit / "labkit.sty").write_text("\\ProvidesPackage{labkit}[2026/01/01 v1]\n", encoding="utf-8")
        (kit / "labkit.kit").write_text("kit-format: 2\nkind: template\nname: labkit\npackage: labkit\nresources: [library]\ndefaults: defaults.yaml\nlatex: ['\\input{words}']\n", encoding="utf-8")
        (kit / "defaults.yaml").write_text("bibliography: kit.bib\n", encoding="utf-8")
        (kit / "library" / "kit.bib").write_text("@article{s, title={KITTEXT}, author={A B}, year={2000}}\n", encoding="utf-8")
        (home / "tex" / "latex").mkdir(parents=True)
        (home / "tex" / "latex" / "labkit").symlink_to(kit, target_is_directory=True)
        self.env["TEXMFHOME"] = str(home)
        for target in ("html", "latex"):
            with self.subTest(target=target):
                made, said = self.build({"index.md": "---\npdfmd-options: {kit: labkit}\n---\n\nA [@s].\n"}, target)
                self.assertIn("KITTEXT", made, said)
                self.assertNotIn("left out", said)
                made, said = self.build({"index.md": f"---\npdfmd-options: {{kit: labkit}}\nbibliography: {self.away.as_posix()}/far.bib\n---\n\nA [@s].\n"}, target)
                self.assertNotIn("FARTEXT", made, said)
        for kind, options in (("article", ", kit: labkit"), ("beamer", ", kit: labkit, presentation: true")):
            with self.subTest(kind=kind):
                done, text = self.pdf("\\kitwords{} A [@s].", "pdflatex", options, allowed=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn("KITWORDS", text)


class Rule(unittest.TestCase):
    """The rule itself, the same in Python and in the filter."""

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
        self.places = confine._Places(confine.confined())

    ROOTS = Path("/").resolve().as_posix()
    NAMES = {"a.png": False, "sub/../a.png": False, "../../a.png": False, "https://example.org/a.png": False, "data:image/png;base64,AA": False, "#part": False, "a b.png": False,
             "../../../a.png": True, "sub/../../../../a.png": True, "file:///a.png": True, "FILE:/a.png": True, "%2Fa%2Fb.png": True, "&#47;a/b.png": True, "~/a.png": True, "/a/b.png": True,
             "/a/b.png?x": True, "..\\..\\..\\a.png": True}

    def test_which_names_are_from_elsewhere(self):
        for name, outside in self.NAMES.items():
            self.assertEqual(self.places.outside(name, True), outside, name)
        self.assertFalse(self.places.outside(f"{self.folder.as_posix()}/a.png", True))
        for text in ("/r/askscience", "A / B", "1/2", "and/or", "// a remark", "see ../a for more"):
            self.assertFalse(self.places.outside(text), text)
        with mock.patch("pdfmd_mdz.confine.os.name", "nt"), mock.patch.object(self.places, "roots", [*self.places.roots, "a"]):
            self.assertFalse(self.places.outside("// a remark"))
            self.assertFalse(self.places.outside("/ a remark"))
            self.assertTrue(self.places.outside("/a/file.png"))
            for share in ("//server/share/a.png", "\\\\server\\share\\a.png", "//?/C:/a.png"):
                self.assertTrue(self.places.outside(share), share)

    PAGES = {'<a href="/x/y">a</a>': False, '<a rel="nofollow" href="/x/y">a</a>': False, '<a rel="attachment" href="/x/y">a</a>': True, '<a rel=\'a Attach&#109;ent\' href=/x/y>': True, '<img src="a.png" alt="x = 1">': False, "<p style='color:red'>": False, '<img alt="<a " src=/x/y.png>': True, "<use xlink:href='/x/y.svg#a'/>": True,
             '<p style="background:url(/x/y.png)">': True, '<video poster="a.png" src="/x/y.mp4">': True, '<img srcset="a.png 1x, /x/y.png 2x">': True}
    TEX = {"\\tikzset{/tikz/thick}": False, "\\foreach \\x/\\y in {1/2,3/4}{}": False, "\\input{a}\\includegraphics[width=\\linewidth]{b.png}": False, "\\input{/x/y}": True,
           "\\input /x/y ": True, "\\graphicspath{{/x/y/}}": True, "\\input{../../../../a}": True}

    def test_which_pieces_name_one(self):
        for text, outside in self.PAGES.items():
            self.assertEqual(confine.page_reaches(text, self.places), outside, text)
        for text, outside in self.TEX.items():
            self.assertEqual(confine.tex_reaches(text, self.places, raw=True), outside, text)

    @needs_pandoc(3, 1, 3)
    def test_the_filter_has_the_same_rule(self):
        from pdfmd_lua import path as filter_path

        blocks = [("Image", name, outside) for name, outside in self.NAMES.items()] + [("html", text, outside) for text, outside in self.PAGES.items()] \
            + [("latex", text, outside) for text, outside in self.TEX.items()]
        attr = ["", [], []]
        tree = {"pandoc-api-version": [1, 23], "meta": {}, "blocks": [
            {"t": "Div", "c": [[str(number), [], []], [{"t": "Plain", "c": [{"t": "Image", "c": [attr, [], [text, ""]]}]} if kind == "Image" else {"t": "RawBlock", "c": [kind, text]}]]}
            for number, (kind, text, _) in enumerate(blocks)]}
        _, environment = confine.command(["pandoc", "-f", "json"], dict(os.environ))
        done = subprocess.run(["pandoc", "-f", "json", "-t", "json", "--lua-filter", str(filter_path("own_files"))], input=json.dumps(tree), env=environment, cwd=self.folder,
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        for block in json.loads(done.stdout)["blocks"]:
            kind, text, outside = blocks[int(block["c"][0][0])]
            self.assertEqual(not re.search(r'"(Image|RawBlock)"', json.dumps(block["c"][1])), outside, (kind, text))
        rule = {**json.loads(environment["PDFMD_MDZ_FILES"]), "windows": True}
        meta_tree = {"pandoc-api-version": [1, 23], "meta": {
            "note": {"t": "MetaString", "c": "// a remark"},
            "share": {"t": "MetaString", "c": "//server/share/a.png"},
        }, "blocks": []}
        done = subprocess.run(["pandoc", "-f", "json", "-t", "json", "--lua-filter", str(filter_path("own_files"))], input=json.dumps(meta_tree),
                              env={**environment, "PDFMD_MDZ_FILES": json.dumps(rule)}, cwd=self.folder, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        meta = json.loads(done.stdout)["meta"]
        self.assertIn("note", meta)
        self.assertNotIn("share", meta)

    def test_a_build_without_pandoc(self):
        from pdfmd_native import csv_div_table

        (self.folder / "p.svg").write_text('<svg><image href="/x/y.png"/></svg>', encoding="utf-8")
        text = ('![a](a.png) ![b](/x/b.png) ![c](p.svg) ![d][1] <img src="/x/d.png"> <a href="/x/e">e</a>\n\n<style>p{background:url(/x/f.png)}</style>\n\n'
                '`![g](/x/g.png)`\n\n[1]: /x/h.png\n')
        self.assertEqual(confine.native_text(text), '![a](a.png) ![b]() ![c]() ![d][1]  <a href="/x/e">e</a>\n\n\n\n`![g](/x/g.png)`\n\n[1]: \n')
        (self.top.parent / "far.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        (self.folder / "near.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        self.assertEqual(csv_div_table('.csv file="../../../far.csv"', self.folder, None), [])
        self.assertTrue(csv_div_table('.csv file="near.csv"', self.folder, None))

    def test_it_ends_with_the_archive(self):
        confine.begin(self.top, self.folder, False)
        os.environ["PLANTUML_SECURITY_PROFILE"] = "INTERNET"
        confine.begin(self.top, self.folder, False)
        self.assertIsNone(confine.confined())
        confine.begin(self.top, self.folder, True)
        confine.begin(self.top, self.folder, True)
        self.assertEqual(os.environ["PLANTUML_SECURITY_PROFILE"], "SANDBOX")
        confine.begin(self.top, self.folder, False)
        self.assertEqual(os.environ["PLANTUML_SECURITY_PROFILE"], "INTERNET")

    def test_openin_any_is_omitted_for_lualatex(self):
        if os.name == "nt":
            self.skipTest("openin_any confinement applies on POSIX TeX Live")
        _, lua_env = confine.command(["pandoc", "--pdf-engine=lualatex", "index.md", "-o", "out.pdf"], {})
        _, pdf_env = confine.command(["pandoc", "--pdf-engine=pdflatex", "index.md", "-o", "out.pdf"], {})
        self.assertNotIn("openin_any", lua_env)
        self.assertEqual(pdf_env.get("openin_any"), "p")
        self.assertNotIn("openin_any", confine.engine_environment({}, self.folder, engine="lualatex"))
        self.assertEqual(confine.engine_environment({}, self.folder, engine="pdflatex").get("openin_any"), "p")
        self.assertEqual(confine.engine_environment({}, self.folder, engine="xelatex").get("openin_any"), "p")


class ThroughTheServer(Served):
    """The same build started from the window."""

    @needs_pandoc(3, 1, 3)
    def test_a_build_of_an_archive_that_is_edited_here(self):
        away = self.root / "away"
        away.mkdir()
        (away / "far.png").write_bytes(PICTURE)
        archive = self.pack({"report.md": f"![x]({away.as_posix()}/far.png)\n\n![y](p.png)\n", "p.png": OWN})
        self.serve(archive)
        shown = self.ask("POST", "/api/render", {"path": "report.md", "text": f"![x]({away.as_posix()}/far.png)\n\n![y](p.png)\n"})["html"]
        self.assertIn("/api/raw?missing", shown)
        self.assertNotIn("far.png", re.sub(r"<[^>]*(?:title|alt)=[^>]*>", "", shown))
        self.ask("PUT", "/api/mdz", {"editing": True})
        job = self.ask("POST", "/api/build", {"file": "report.md", "format": "html", "output": "report.html"}, 202)["job"]
        for _ in range(600):
            state = self.ask("GET", f"/api/job/{job}")
            if state.get("state") != "running":
                break
            time.sleep(0.1)
        made = (self.space.folder / "report.html").read_text(encoding="utf-8")
        self.assertIn('src="p.png"', made)
        self.assertNotIn("far.png", made)
        self.assertIn("is not in the .mdz", json.dumps(state))


if __name__ == "__main__":
    unittest.main()
