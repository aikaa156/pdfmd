"""What the engine opened goes with an attached source (v3.35.226): files the text never names."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pdfmd  # noqa: E402
from pdfmd_attach import opened  # noqa: E402

try:
    import pypdf
except ImportError:                                  # pragma: no cover
    pypdf = None

MACROS = r"""---
title: T
header-includes: |
  \usepackage{graphicx}
  \newcommand{\fig}[1]{\IfFileExists{figs/#1-labels.tex}{\input{figs/#1-labels.tex}}{}\par\includegraphics{figs/#1.pdf}}
---

Before.

\fig{one}
"""


class Lists(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.project = self.root / "project"
        (self.project / "figs").mkdir(parents=True)
        self.document = self.project / "d.md"
        self.document.write_text(MACROS, encoding="utf-8")
        for name in ("figs/one.pdf", "figs/one-labels.tex", "with space.csv", "input.tex"):
            (self.project / name).write_bytes(b"x")
        patched = mock.patch.dict(pdfmd.BUILD, read=[])
        patched.start()
        self.addCleanup(patched.stop)

    def names(self, listing: str, text: str) -> list[str]:
        path = self.root / listing
        path.write_text(text, encoding="utf-8")
        opened.keep_list(path)
        with mock.patch.object(opened, "own_tex_trees", return_value=(self.root / "texmf",)):
            mine, tree = opened.opened_files(self.document, self.project)
        return [os.path.relpath(item, self.project).replace(os.sep, "/") for item in mine + tree]

    def test_latex_list(self):
        (self.root / "texmf-dist").mkdir()
        (self.root / "texmf").mkdir()
        for name in ("texmf-dist/article.cls", "texmf/logo.pdf", "beside.csv", "Font.otf"):
            (self.root / name).write_bytes(b"x")
        self.assertEqual(self.names("d.fls", f"PWD {self.project.as_posix()}\n" + "".join(f"INPUT {name}\n" for name in (
            (self.root / "texmf-dist/article.cls").as_posix(), "./figs/one.pdf", "figs/one.pdf", "figs/gone.pdf", "d.aux",
            "figs/one-labels.tex", "with space.csv", (self.root / "texmf/logo.pdf").as_posix(), "../beside.csv", "../Font.otf",
            )) + "OUTPUT d.pdf\n"),
            ["figs/one.pdf", "figs/one-labels.tex", "with space.csv", "../beside.csv", "../texmf/logo.pdf"])

    def test_a_folder_of_the_persons_may_begin_with_pdfmd(self):
        """Only pdfmd's own temporary folders are passed over, not everything below a folder called `pdfmd-reports`."""
        for name in ("pdfmd-build1/made.tex", ".pdfmd-parts/part.tex", "work/pdfmd-reports/shared.csv"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(b"x")
        listing = f"PWD {self.project.as_posix()}\n" + "".join(f"INPUT ../{name}\n" for name in (
            "pdfmd-build1/made.tex", ".pdfmd-parts/part.tex", "work/pdfmd-reports/shared.csv"))
        with mock.patch.object(opened.tempfile, "gettempdir", return_value=str(self.root / "elsewhere")):
            self.assertEqual(self.names("a.fls", listing), ["../pdfmd-build1/made.tex", "../work/pdfmd-reports/shared.csv"])
        pdfmd.BUILD["read"] = []
        with mock.patch.object(opened.tempfile, "gettempdir", return_value=str(self.root)):
            self.assertEqual(self.names("b.fls", listing.replace("INPUT ../work/pdfmd-reports/shared.csv\n", "")), [])

    def test_pandocs_copies_are_followed_back(self):
        """Pandoc puts the pictures and its own input.tex into a folder that is gone afterwards."""
        gone = "/var/T/media-e9311f535a091c9a/"
        self.assertEqual(self.names("d.fls", f"PWD {self.project.as_posix()}\nINPUT {gone}input.tex\nINPUT {gone}figs/one.pdf\n"
                                             f"INPUT {gone}6d43baac6dc270fe42072a0759fa6800650375de.pdf\n"), ["figs/one.pdf"])

    def test_typst_and_tectonic_lists(self):
        listing = json.dumps({"inputs": ["media-974c1213ef21ba2e/figs/one.pdf", "with space.csv", "x.typ"], "outputs": ["d.pdf"]})
        self.assertEqual(self.names(opened.LIST_NAME, listing), ["figs/one.pdf", "with space.csv"])
        self.assertEqual(self.names(opened.LIST_NAME, "/tmp/out dir/d.pdf :  \\\n  figs/one.pdf \\\n  with\\ space.csv\n"),
                         ["figs/one.pdf", "with space.csv"])
        self.assertEqual(self.names(opened.LIST_NAME, "{broken"), [])
        opened.keep_list(self.root / "no such list")
        self.assertEqual(pdfmd.BUILD["read"], [])

    def test_a_plot_from_the_cache_brings_what_its_own_run_read(self):
        store = self.root / "plots"
        store.mkdir()
        (store / "k1.pdf").write_bytes(b"x")
        (store / "k1.deps").write_text(json.dumps({str(self.project / "with space.csv"): "sha", "__roots__": []}), encoding="utf-8")
        with mock.patch.object(pdfmd, "cache_root", return_value=store):
            self.assertEqual(self.names("d.fls", f"PWD {self.project.as_posix()}\nINPUT {(store / 'k1.pdf').as_posix()}\n"),
                             ["with space.csv"])

    def test_no_list_is_asked_for_without_an_attached_source(self):
        from pdfmd_buildinfo.build import recorded_pandoc_tex
        for read, engine, expected in ((None, "lualatex", None), ([], "lualatex", "-recorder"), ([], "typst", "deps="),
                                       ([], "tectonic", "--makefile-rules="), ([], "weasyprint", None)):
            with self.subTest(read=read, engine=engine), mock.patch.dict(pdfmd.BUILD, read=read, record=None), \
                    mock.patch.object(pdfmd, "typst_version", return_value=(0, 13)):
                runner = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
                recorded_pandoc_tex(runner, ["pandoc", "d.md"], Path("d.pdf"), engine)
                command = runner.call_args.args[0]
                if expected is None:
                    self.assertEqual(command, ["pandoc", "d.md"])
                else:
                    self.assertIn(expected, command[-1])

    def collect(self, mode: str, names) -> tuple[set[str], dict, str]:
        pdfmd.BUILD["read"] = [(str(self.project), name) for name in names]
        shown = io.StringIO()
        with mock.patch.object(pdfmd, "BUNDLE_CLI", mode), mock.patch.object(pdfmd, "match_images_to_pdf", return_value=[]), \
                contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            _, _, manifest = pdfmd.source_attachments(self.document, self.project / "d.pdf", [], [], [], None)
        return {item["path"] for item in manifest.get("extras") or []}, manifest, shown.getvalue()

    def test_what_a_macro_reads_is_stored_and_what_lies_outside_is_named(self):
        for name in ("beside.csv", "beside.png"):
            (self.root / name).write_bytes(b"x")
        away = self.root.parent / f"{self.root.name}-away"
        away.mkdir()
        self.addCleanup(shutil.rmtree, away)
        (away / "far.csv").write_bytes(b"x")
        read = ["figs/one.pdf", "figs/one-labels.tex", "../beside.png", str(away / "far.csv")]
        for mode in ("sources", "referenced"):
            with self.subTest(mode=mode):
                stored, manifest, shown = self.collect(mode, read)
                self.assertLessEqual({"figs/one.pdf", "figs/one-labels.tex"}, stored, "the PDF did not hold the picture")
                self.assertIn("beside.png", shown)
                self.assertNotIn("../beside.png", stored)
        stored, manifest, shown = self.collect("off", read)
        self.assertEqual(stored, set())
        self.assertEqual([item["path"] for item in manifest["images"]], ["figs/one.pdf"])
        self.assertIn("cannot give back: figs/one.pdf", shown)

    def test_a_file_of_the_tex_tree_that_was_not_opened_is_not_stored(self):
        """The project's own metadata/chemicals.tex was read; the package's copy, restored beside the document, would win."""
        tree = self.root / "texmf"
        tree.mkdir()
        for name in ("house.sty", "chemicals.tex"):
            (tree / name).write_text("% of the tree\n", encoding="utf-8")
        (self.project / "metadata").mkdir()
        (self.project / "metadata" / "chemicals.tex").write_text("% of the project\n", encoding="utf-8")
        deps = [{"name": name, "kind": kind, "path": tree / name, "version": None, "sha256": "x"}
                for name, kind in (("house.sty", "package"), ("chemicals.tex", "input"))]
        for read, expected in (([str(tree / "house.sty"), "metadata/chemicals.tex"], {"house.sty", "metadata/chemicals.tex"}),
                               ([], {"house.sty", "chemicals.tex"})):          # an engine without a list: as before
            with self.subTest(read=read), mock.patch.object(opened, "own_tex_trees", return_value=(tree,)), \
                    mock.patch("pdfmd_attach.tex_tree_dependencies", return_value=[dict(dep) for dep in deps]), \
                    mock.patch.object(pdfmd, "BUNDLE_PACKAGES_CLI", True):
                stored, manifest, _ = self.collect("sources", read)
                self.assertEqual({name for name in stored if "figs" not in name}, expected)
                self.assertEqual({item["name"] for item in manifest["requirements"]["tex"]} - expected, set())

    def test_a_picture_outside_whose_caption_holds_a_bracket_is_named(self):
        (self.root / "map").mkdir()
        (self.root / "map" / "out.pdf").write_bytes(b"x")
        self.document.write_text("![A map [@key]](../map/out.pdf)\n", encoding="utf-8")
        self.assertIn("not stored, outside the document's folder: out.pdf", self.collect("sources", [])[2])


@unittest.skipIf(pypdf is None, "pypdf not installed")
@unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
class Builds(unittest.TestCase):
    def round_trip(self, engine: str, text: str, files: dict[str, bytes], *options: str) -> set[str]:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "project"
            for name, data in files.items():
                (project / name).parent.mkdir(parents=True, exist_ok=True)
                (project / name).write_bytes(data)
            (project / "d.md").write_text(text, encoding="utf-8")
            env = {**os.environ, "PDFMD_CONFIG": "", "PDFMD_NO_PROMPT": "1",
                   **{key: str(root / key) for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")}}
            for arguments in (["d.md", "-o", str(root / "d.pdf"), "-e", engine, "--attach-source", *options],
                              ["--restore", str(root / "d.pdf"), "-o", str(root / "back")]):
                done = subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"), *arguments], cwd=project, env=env,
                                      stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual({path.name for path in project.iterdir()} - {"d.md", "figs"}, set(), "nothing is left beside it")
            return {path.relative_to(root / "back").as_posix() for path in (root / "back").rglob("*") if path.is_file()}

    def picture(self) -> bytes:
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=80, height=40)
        buffer = io.BytesIO()
        writer.write(buffer)
        return buffer.getvalue()

    @unittest.skipUnless(shutil.which("pdflatex"), "needs pdfLaTeX")
    def test_a_figure_and_a_table_that_only_a_macro_names_come_back(self):
        files = {"figs/one.pdf": self.picture(), "figs/one-labels.tex": b"Labels.\n"}
        for options in ((), ("--cache",)):
            with self.subTest(options=options):
                self.assertEqual(self.round_trip("pdflatex", MACROS, files, *options), {"d.md", *files})

    @unittest.skipUnless(shutil.which("typst"), "needs Typst")
    def test_the_same_with_typst(self):
        text = "```{=typst}\n#let fig(n) = image(\"figs/\" + n + \".pdf\")\n#fig(\"one\")\n#csv(\"figs/\" + \"t.csv\").len()\n```\n"
        files = {"figs/one.pdf": self.picture(), "figs/t.csv": b"a,b\n"}
        self.assertEqual(self.round_trip("typst", text, files), {"d.md", *files})


if __name__ == "__main__":
    unittest.main()
