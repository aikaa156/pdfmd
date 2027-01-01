"""What the check of a shared copy says is true (lib/pdfmd_mdz/share.py, docs/design/mdz.md, "The choice for a shared copy")."""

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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_base import UsageError  # noqa: E402
from pdfmd_filters import lua as lua_filters  # noqa: E402
from pdfmd_mdz import CHECKED, FOREIGN, HELD, holds, really, share, trust, workspace  # noqa: E402

LATEX = next((name for name in ("pdflatex", "xelatex", "lualatex") if shutil.which(name)), None)
ENGINE = next((name for name in ("typst", "tectonic", "xelatex") if shutil.which(name)), None)
READS_PDF = bool(getattr(pdfmd, "pypdf", None) or shutil.which("pdftotext"))
SEARCHED = ("TEXINPUTS", "TEXINPUTS_xelatex", "BIBINPUTS", "BSTINPUTS")
REAL_RUN = subprocess.run


class Checks(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        env = {key: value for key, value in os.environ.items() if key not in (HELD, FOREIGN, "PDFMD_CONFIG", *SEARCHED)}
        env.update({"XDG_CONFIG_HOME": str(self.root / "cfg"), "APPDATA": str(self.root / "cfg"), "XDG_DATA_HOME": str(self.root / "data"),
                    "LOCALAPPDATA": str(self.root / "data"), "XDG_CACHE_HOME": str(self.root / "cache"), "PDFMD_NO_PROMPT": "1"})
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        for cached in (pdfmd.load_config, pdfmd.folder_walk):
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)
        self.folder = self.root / "course" / "lab"
        self.copy = self.root / "out" / "copy.mdz"
        self.copy.parent.mkdir()

    def write(self, name: str, text: str, folder: Path | None = None) -> Path:
        path = (folder or self.folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))          # a file with \n on Windows too
        return path

    def archive(self, files: dict[str, str], main: str = "report.md") -> Path:
        path = self.root / "given.mdz"
        manifest = {"mdzip": "1.0", "mode": "document", "entryPoint": main, "generator": {"name": "pdfmd"}, "pdfmd": {"main": main}}
        with zipfile.ZipFile(path, "w") as zf:
            for name, text in {"manifest.json": json.dumps(manifest), **files}.items():
                zf.writestr(name, text)
        return path

    def opened(self, files: dict[str, str], *, saved: bool, main: str = "report.md") -> Path:
        """The main document of an archive that is open for editing."""
        path = self.archive(files, main)
        if saved:
            trust.record_saved(path)
        space = workspace.open_archive(path, self.root / "data" / "pdfmd" / "studio" / "mdz")
        self.addCleanup(space.unlock)
        if not saved:
            space.allow_editing()
        space.enter()
        return space.folder / main


class Faked(Checks):
    """The two builds are played: each writes what its document says, a PDF is its text."""

    def setUp(self):
        super().setUp()
        self.builds: list[dict] = []
        self.before = self.after = None         # called with the number of the build
        self.broken: dict[str, tuple[str, str]] = {}
        self.record: dict = {"degraded": [], "error": None}

        def run(cmd, **more):
            if str(cmd[1] if len(cmd) > 1 else "").rpartition(os.sep)[2] != "pdfmd.py":
                return REAL_RUN(cmd, **more)
            source, out = Path(cmd[2]), Path(cmd[cmd.index("-o") + 1])
            shared = source.suffix == ".mdz"
            if self.before:
                self.before(len(self.builds))
            if shared:
                with zipfile.ZipFile(source) as zf:
                    text = zf.read("report.md").decode()
            else:
                text = source.read_text(encoding="utf-8")
            self.builds.append({"shared": shared, "cmd": cmd, "env": more["env"], "source": source, "text": text, "above": (source.parent.parent / ".pdfmd" / "metadata.yaml").is_file(),
                                "beside": sorted(p.relative_to(source.parent).as_posix() for p in source.parent.rglob("*") if p.is_file())})
            if self.after:
                self.after(len(self.builds))
            failed = self.broken.get("shared" if shared else "own")
            if failed:
                return subprocess.CompletedProcess(cmd, 1, *failed)
            out.write_text(text, encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, json.dumps(self.record), "")

        for patch in (mock.patch("subprocess.run", side_effect=run),
                      mock.patch.object(share, "_extract_pdf_info", side_effect=lambda path: (1, path.read_text(encoding="utf-8")))):
            patch.start()
            self.addCleanup(patch.stop)

    def check(self, source: Path, **more):
        return share.write_shared_mdz(source, self.copy, **more)[1]

    def own(self) -> list[dict]:
        return [build for build in self.builds if not build["shared"]]

    def newer(self, path: Path, seconds: int) -> None:
        when = time.time() + seconds
        os.utime(path, (when, when))

    def test_what_tex_finds_by_a_search_path_of_this_computer(self):
        os.environ.update({name: str(self.root / "mine") + os.pathsep for name in SEARCHED})
        self.assertTrue(self.check(self.write("report.md", "text")).ok)
        own, shared = self.builds
        own, shared = ({key.upper() for key in build["env"]} for build in (own, shared))       # Windows writes the names of variables in capitals
        for name in SEARCHED:
            self.assertIn(name.upper(), own)
            self.assertNotIn(name.upper(), shared)

    def test_a_pdf_that_is_older_than_a_file_of_the_copy_is_not_compared(self):
        source = self.write("report.md", "text")
        pdf = self.write("report.pdf", "text")
        self.newer(pdf, 10)
        self.assertTrue(self.check(source).ok)
        self.assertEqual(self.own(), [], "newer than all: it is what the document builds")
        self.write("report.pdf", "an older text")
        for name in ("refs.bib", "images/a.png", "../.pdfmd/metadata.yaml"):
            self.newer(pdf, 10)
            made = self.write(name, "note: x")
            self.newer(made, 20)
            pdfmd.folder_walk.cache_clear()
            self.builds.clear()
            self.assertTrue(self.check(source).ok, name)
            self.assertEqual(len(self.own()), 1, name)
            made.unlink()

    def test_a_text_saved_in_between_changes_nothing(self):
        source = self.write("report.md", "one")
        self.write("images/a.txt", "a")
        self.write("private/b.txt", "b")
        self.write(".pdfmd/metadata.yaml", "note: x", self.folder.parent)
        for when in ("before", "after"):
            with self.subTest(when):
                source.write_text("one", encoding="utf-8")
                self.builds.clear()
                self.before = self.after = None
                setattr(self, when, lambda number: source.write_text("two", encoding="utf-8"))
                result = self.check(source, share_without=["private"])
                self.assertTrue(result.ok, result.message)
                last = self.own()[-1]
                self.assertEqual(last["text"], "one")
                self.assertEqual(last["beside"], ["images/a.txt", "private/b.txt", "report.md"], "what was left out is there, as it is for the document itself")
                self.assertNotEqual(last["source"], source)
                self.assertTrue(last["above"], "the settings of the folder above")
                self.assertEqual(source.read_text(encoding="utf-8"), "two")

    def test_a_pdf_of_the_text_saved_in_between_is_not_compared(self):
        source = self.write("report.md", "one")
        pdf = self.write("report.pdf", "one")
        self.newer(pdf, 10)
        real = share.write_mdz

        def write(*args, **more):
            made = real(*args, **more)
            source.write_text("two", encoding="utf-8")
            pdf.write_text("two", encoding="utf-8")
            self.newer(pdf, 20)
            return made
        with mock.patch.object(share, "write_mdz", side_effect=write):
            result = self.check(source)
        self.assertTrue(result.ok, result.message)

    def test_a_build_that_does_not_say_what_it_ran_gives_no_leave(self):
        source = self.write("report.md", "text")
        lua = self.write("filters/a.lua", "-- x")
        self.newer(self.write("report.pdf", "built with other code"), 10)
        for record in ({}, {"code": None}, {"code": []}, {"code": [{"kind": "filter", "path": "a.lua", "sha256": "0" * 64}]}):
            self.record = record
            self.builds.clear()
            result = self.check(source)
            self.assertIn("filters/a.lua", result.message)
            self.assertEqual(len(self.own()), 1, "the PDF beside the document says nothing of it")
            self.assertNotIn("--trust-embedded", self.builds[-1]["cmd"])
        self.record = {"code": [{"kind": "filter", "path": "a.lua", "sha256": lua_filters.lua_digest(lua)}]}
        self.assertNotIn("a.lua", self.check(source).message)
        self.assertEqual(json.loads(self.builds[-1]["env"][CHECKED])["ran"], [lua_filters.lua_digest(lua)])

    def test_what_a_checked_build_holds_and_what_it_stands_for(self):
        laid, real, link = self.root / "laid", self.root / "real", self.root / "link"
        code = self.write("sub/a.lua", "-- x", laid)
        self.write("sub/a.lua", "-- x", real)
        with mock.patch.dict(os.environ, {CHECKED: json.dumps({"folder": str(laid), "real": str(real)})}):
            self.assertEqual(really(code), real / "sub" / "a.lua")
            self.assertEqual(really(self.root / "other"), self.root / "other")
            self.assertFalse(holds(code))
            with mock.patch.dict(os.environ, {HELD: str(laid)}):
                self.assertTrue(holds(code))
                self.assertTrue(holds(real / "sub" / "a.lua"), "a held document may name it by its whole path")
                self.assertFalse(holds(link))
        with mock.patch.dict(os.environ, {CHECKED: json.dumps({"ran": [lua_filters.lua_digest(code)]}), HELD: str(laid)}):
            self.assertFalse(holds(code))
            code.write_text("-- y", encoding="utf-8")
            self.assertTrue(holds(code))

    def test_held_code_runs_in_neither(self):
        source = self.opened({"report.md": "text", "filters/a.lua": "x", "report.pdf": "what the code made of it"}, saved=False)
        self.newer(source.with_name("report.pdf"), 10)
        self.assertTrue(self.check(source).ok)
        self.assertEqual([build["shared"] for build in self.builds], [False, True], "the packed PDF is of a build that ran it")
        for build in self.builds:
            self.assertNotIn("--trust-embedded", build["cmd"])
        self.assertTrue(self.builds[0]["source"].is_relative_to(Path(self.builds[0]["env"][HELD])))

    def test_a_tool_that_the_document_names_is_allowed_only_as_it_is_for_the_document(self):
        source = self.write("report.md", "text")
        self.write("filters/a.lua", "-- x")
        self.assertTrue(self.check(source).ok)
        self.assertIs(json.loads(self.builds[-1]["env"][CHECKED])["tools"], False)
        self.write("pdfmd/config.yaml", "options:\n  allow-document-tool-paths: true\n", self.root / "cfg")
        pdfmd.load_config.cache_clear()
        self.assertTrue(self.check(source).ok)
        self.assertIs(json.loads(self.builds[-1]["env"][CHECKED])["tools"], True)

    def test_broken_metadata_yaml_is_skipped_in_baseline_layout_too(self):
        source = self.write("report.md", "text")
        self.write("metadata.yaml", "title: [unclosed\n")
        result = self.check(source)
        self.assertTrue(result.ok, result.message)
        self.assertNotIn("metadata.yaml", self.own()[0]["beside"])
        self.assertIn("left out of both builds: metadata.yaml", result.message)

    def test_fresh_pdf_beside_does_not_hide_skipped_unreadable_settings_file(self):
        source = self.write("report.md", "text")
        pdf = self.write("report.pdf", "text")
        self.newer(pdf, 10)
        self.write("metadata.yaml", "title: [unclosed\n")
        result = self.check(source)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(self.own()), 1)
        self.assertIn("left out of both builds: metadata.yaml", result.message)

    def test_named_broken_metadata_file_explains_why_instead_of_not_found(self):
        source = self.write("report.md", "---\npdfmd-options:\n  yaml: extra.yaml\n---\n\ntext\n")
        self.write("extra.yaml", "title: [unclosed\n")
        self.record = {"error": {"summary": "Metadata file not found: extra.yaml", "message": "Metadata file not found: extra.yaml"}}

        def fail_missing(cmd, **more):
            return subprocess.CompletedProcess(cmd, 1, json.dumps(self.record), "")

        with mock.patch("subprocess.run", side_effect=fail_missing):
            result = self.check(source)
        self.assertFalse(result.ok)
        self.assertNotIn("Metadata file not found", result.message)
        self.assertIn("extra.yaml", result.message)
        self.assertIn("cannot be read", result.message)
        self.assertIn("left out of the shared copy", result.message)

    def test_both_builds_lost_names_fallback_and_unsupported_latex_once(self):
        source = self.write("report.md", "text")
        shared_loss = {
            "degraded": [
                {"id": "engine-fallback", "message": "typst used after lualatex (undefined control sequence)."},
                {"id": "math-not-converted", "message": "WARN  report.md: LaTeX the Typst output could not express: \\foo"},
            ],
            "warnings": [
                {"id": "office-latex-unsupported", "message": "WARN  report.md: LaTeX the Typst output could not express: \\foo"},
                {"id": "raw-latex-left-out", "message": "WARN  report.md: 1 raw LaTeX piece left out of typst"},
            ],
            "error": None,
        }
        self.record = shared_loss
        result = self.check(source)
        self.assertTrue(result.ok, result.message)
        self.assertIn("isolated build matches: 1 page; both builds lost:", result.message)
        self.assertIn("typst used after lualatex", result.message)
        self.assertIn("LaTeX the Typst output could not express: \\foo", result.message)
        self.assertEqual(result.message.count("LaTeX the Typst output could not express: \\foo"), 1, result.message)
        self.assertIn("1 raw LaTeX piece left out of typst", result.message)

        # Clean builds keep the exact message without "both builds lost".
        self.record = {"degraded": [], "warnings": [], "error": None}
        clean = self.check(source)
        self.assertTrue(clean.ok, clean.message)
        self.assertEqual(clean.message, "isolated build matches: 1 page")

    def test_pdfmds_own_font_that_this_computer_lacks_is_no_loss(self):
        source = self.write("report.md", "text")
        words = "font: STIX Two Text is not installed; using DejaVu Serif instead (install it, or set mainfont:/-f, to change this)"
        lacking = {"degraded": [{"id": "font-substituted", "message": words}],
                   "warnings": [{"id": "preferred-font-missing", "message": "WARN  " + words}], "error": None}
        self.record = lacking
        result = self.check(source)
        self.assertEqual((result.ok, result.message), (True, "isolated build matches: 1 page"))
        # a copy that lost the document's own choice of a font falls back alone: that is told
        self.before = lambda number: setattr(self, "record", lacking if number % 2 else {"degraded": [], "warnings": [], "error": None})
        self.builds.clear()
        result = self.check(source)
        self.assertFalse(result.ok, result.message)
        self.assertIn("STIX Two Text", result.message)

    def test_unsupported_or_left_out_latex_in_copy_only_fails_and_triggers_fresh_rebuild(self):
        source = self.write("report.md", "text")
        pdf = self.write("report.pdf", "text")
        self.newer(pdf, 10)
        for warning_id, text in (
            ("office-latex-unsupported", "WARN  report.md: LaTeX the Typst output could not express: \\bar"),
            ("raw-latex-left-out", "WARN  report.md: 1 raw LaTeX piece left out of typst"),
        ):
            with self.subTest(warning_id=warning_id):
                self.builds.clear()
                calls = {"n": 0}
                real_record = json.dumps({"degraded": [], "warnings": [], "error": None})
                bad_record = json.dumps({"degraded": [], "warnings": [{"id": warning_id, "message": text}], "error": None})

                def run_once(cmd, **more):
                    s = Path(cmd[2])
                    out = Path(cmd[cmd.index("-o") + 1])
                    calls["n"] += 1
                    out.write_text("text", encoding="utf-8")
                    self.builds.append({"shared": s.suffix == ".mdz", "cmd": cmd, "env": more["env"]})
                    return subprocess.CompletedProcess(cmd, 0, bad_record if s.suffix == ".mdz" else real_record, "")

                with mock.patch("subprocess.run", side_effect=run_once):
                    result = self.check(source)
                self.assertFalse(result.ok, result.message)
                self.assertIn("the copy lacks what the document has:", result.message)
                self.assertIn(text.replace("WARN  ", ""), result.message)
                self.assertEqual(len(self.own()), 1, "fresh PDF must trigger baseline rebuild when copy has losses")

    def test_a_trusted_folder_allows_the_tools_of_its_own_settings_only(self):
        source = self.write("report.md", "text")
        self.write("filters/a.lua", "-- x")
        folders = mock.Mock()
        folders.name = "trusted-folders.txt"
        with mock.patch("pdfmd_config.trust.FOLDERS", "trusted-folders.txt"), mock.patch("pdfmd_config.trust.trusted_folder_entries", return_value=[(self.folder, folders)]):
            self.assertTrue(self.check(source).ok)
            self.assertIs(json.loads(self.builds[-1]["env"][CHECKED])["tools"], True)
            self.write(".pdfmd/metadata.yaml", "pandoc-path: /elsewhere/pandoc\n", self.folder.parent)
            pdfmd.folder_walk.cache_clear()
            self.assertTrue(self.check(source).ok)
            self.assertIs(json.loads(self.builds[-1]["env"][CHECKED])["tools"], False, "the folder above is not trusted, and its settings are in the copy")

    def test_the_check_of_a_copy_allows_no_tool_by_its_path(self):
        from pdfmd_mdz import route

        path = self.archive({"report.md": "text", "filters/a.lua": "x"})
        for checked in ("", "1", "{", "[]", '{"ran": ["x"], "tools": false}'):
            with self.subTest(checked), mock.patch.dict(os.environ, {CHECKED: checked}), mock.patch.object(pdfmd, "ALLOW_DOCUMENT_LIMITS_CLI", ()):
                args = pdfmd.build_parser().parse_args([str(path), "--trust-embedded"])
                args.to_many = None
                self.assertIsNone(route.route(args))
                self.assertEqual(("tool-paths",) in pdfmd.ALLOW_DOCUMENT_LIMITS_CLI, not checked)

    def test_the_reason_is_what_went_wrong(self):
        source = self.write("report.md", "text")
        lines = "WARN  report.md: x\nerror: unknown variable: a\n\n      full record: /tmp/gone/failed.log\n"
        record = json.dumps({"error": {"id": "build-failed", "message": "long\nwords", "summary": "LaTeX Error: File `foo.sty' not found."}})
        for which, words in (("shared", "isolated"), ("own", "baseline")):
            self.broken = {which: (record, lines)}
            self.assertEqual(self.check(source).message, f"{words} build failed (LaTeX Error: File `foo.sty' not found.)")
            self.broken = {which: ("", lines)}
            self.assertEqual(self.check(source).message, f"{words} build failed (error: unknown variable: a)")
            self.broken = {which: ("", "")}
            self.assertEqual(self.check(source).message, f"{words} build failed (exit 1)")

    def test_the_result_names_the_code(self):
        source = self.write("report.md", "text")
        self.write("filters/a.lua", "-- x")
        plan = share.plan_share(source)
        self.assertEqual(plan.code, ["filters/a.lua"])
        self.assertEqual(share.share_plan_dict(plan)["code"], ["filters/a.lua"])
        self.assertIn("filters/a.lua", share.format_share_list(plan))
        self.assertEqual(share.plan_share(source, share_without=["filters"]).code, [])
        with mock.patch.object(share, "emit") as emit:
            self.check(source)
            said = [call.args for call in emit.call_args_list if call.args[1] == "mdz-share-code"]
            self.check(source, share_without=["filters"])
        self.assertEqual(len(said), 1)
        self.assertIn("filters/a.lua", said[0][2])
        self.assertEqual(len([call for call in emit.call_args_list if call.args[1] == "mdz-share-code"]), 1)


class Packages(Checks):
    def test_a_packed_package_goes_in_and_a_used_one_left_out_is_named(self):
        source = self.opened({"report.md": "text", ".pdfmd/preamble.tex": "x", "preamble.tex": "\\usepackage{foopkg}\n\\usepackage{mine}\n", "pdfmd/tex/foopkg.sty": "% foo\n"},
                             saved=True)
        packed = next(Path(folder) for folder in os.environ["TEXINPUTS"].split(os.pathsep) if (Path(folder) / "foopkg.sty").is_file()) / "foopkg.sty"
        mine = self.write("mine.sty", "% mine\n", self.root / "texmf")
        found = {"foopkg.sty": packed, "mine.sty": mine}
        with mock.patch("pdfmd_attach.find_in_tex_tree", side_effect=found.get):
            plan = share.plan_share(source)
            rows = {row.name: (row.default, row.choice) for row in plan.rows if row.kind == "package"}
            self.assertEqual(rows, {"package:foopkg": ("in", "in"), "package:mine": ("out", "out")})
            self.assertEqual(plan.excluded_used, ["mine.sty"])
            plan = share.plan_share(source, share_without=["package:foopkg"], share_with=["package:mine"])
        self.assertEqual(plan.excluded_used, ["foopkg.sty"])
        self.assertTrue(any(warning.startswith("foopkg.sty is used by the build but excluded") for warning in plan.warnings))
        self.assertEqual(plan.deltas["packages"], {"foopkg": "out", "mine": "in"})


class Rows(Checks):
    """Every file has a row, and every row a name of its own."""

    def plan(self, with_=(), without=(), keep=None):
        pdfmd.folder_walk.cache_clear()
        plan = share.plan_share(self.source, share_with=with_, share_without=without, keep_deltas=keep or {})
        self.rows = {row.name: row for row in plan.rows}
        self.assertEqual(len(self.rows), len(plan.rows), "each name once")
        return plan

    def setUp(self):
        super().setUp()
        self.source = self.write("report.md", "text\n")

    def test_the_files_beside_the_document(self):
        for name in ("notes.txt", "photo.png", "CLAUDE.md", "old.bak", "report.hst", "report.pdf", "data/a.csv"):
            self.write(name, "x")
        self.plan()
        row = self.rows["./"]
        self.assertEqual((row.kind, row.choice, row.files, row.left_out, row.always),
                         ("folder", "in", ("CLAUDE.md", "notes.txt", "photo.png", "report.md"), ("CLAUDE.md",), ("report.md",)))
        self.assertEqual(row.to_dict()["always"], ["report.md"])
        plan = self.plan(without=["./"])
        self.assertEqual(self.rows["./"].left_out, ("CLAUDE.md", "notes.txt", "photo.png"))
        self.assertIn("data/a.csv", plan.included_project_rels)
        self.assertEqual(plan.deltas, {"folders": {"./": "out"}})
        plan = self.plan(without=["./"], with_=["notes.txt"])
        self.assertEqual(plan.included_project_rels, {"report.md", "notes.txt", "report.pdf", "data/a.csv"})
        self.assertEqual(self.plan(keep=plan.deltas).included_project_rels, plan.included_project_rels, "as it is remembered")
        self.assertEqual(self.plan(keep={"folders": {"./": "out"}}, with_=["./"]).deltas, {})

    def test_the_document_itself_always_goes_in(self):
        self.assertIn("report.md", self.plan(keep={"files": {"report.md": "out"}}).included_project_rels, "left out of the copy of another document")
        for name in ("report.md", "./report.md"):
            with self.assertRaisesRegex(UsageError, "report.md is the document"):
                self.plan(without=[name])
        self.source = self.write("CLAUDE.md", "a document of this name")
        self.assertIn("CLAUDE.md", self.plan().included_project_rels)

    def test_parts_beside_the_document_have_their_row(self):
        self.source = self.write("report.md", "---\npdfmd-options:\n  parts: [a.md]\n---\n")
        part = self.write("a.md", "A")
        pdfmd.folder_walk.cache_clear()
        rows = {row.name: row for row in share.plan_share(self.source, parts=[part], keep_deltas={}).rows}
        self.assertEqual((rows["./"].files, rows["parts"].files), (("report.md", "index.md"), ("a.md",)))

    def with_parts(self, *names: str, keep=None, with_=(), without=()):
        self.source = self.write("report.md", "---\npdfmd-options:\n  parts: [" + ", ".join(names) + "]\n---\n")
        parts = [self.write(name, "text of " + name + "\n") if not (self.folder / name).is_file() else self.folder / name for name in names]
        pdfmd.folder_walk.cache_clear()
        plan = share.plan_share(self.source, parts=parts, keep_deltas=keep or {}, share_with=with_, share_without=without)
        self.rows = {row.name: row for row in plan.rows}
        return plan

    def packed(self, plan) -> dict[str, int]:
        """The files of the copy that are not pdfmd's own notes, with their sizes."""
        self.copy.unlink(missing_ok=True)       # what an earlier copy recorded counts for the next one
        share.write_shared_mdz(plan.source, self.copy, plan=plan, check_build=False)
        with zipfile.ZipFile(self.copy) as zf:
            return {info.filename: info.file_size for info in zf.infolist() if info.filename != "manifest.json" and not info.filename.startswith("pdfmd/")}

    def test_the_page_that_the_copy_makes_is_named(self):
        plan = self.with_parts("a.md", "b.md")
        row = self.rows["./"]
        self.assertEqual((row.files, row.always, row.made), (("report.md", "index.md"), ("report.md", "index.md"), ("index.md",)))
        self.assertEqual(row.to_dict()["made"], ["index.md"])
        packed = self.packed(plan)
        self.assertIn("index.md", packed)
        self.assertEqual(plan.total_bytes, sum(packed.values()))
        self.assertEqual(plan.total_bytes, row.size_bytes + self.rows["parts"].size_bytes)
        self.write("index.md", "my own page\n")
        for without in ((), ("index.md",)):
            with self.subTest(without=without):
                plan = self.with_parts("a.md", "b.md", without=without)
                packed = self.packed(plan)
                self.assertEqual(self.rows["./"].made, ("contents.md",))
                self.assertIn("contents.md", packed)
                self.assertEqual("index.md" in packed, not without, "a file that is left out gives its name to no other")
                self.assertEqual(plan.total_bytes, sum(packed.values()))
        plan = self.with_parts("a.md", "b.md", with_=["parts=joined"])
        self.assertEqual(self.rows["./"].made, ())
        self.assertNotIn("contents.md", self.packed(plan))
        self.source = self.write("other.md", "text")
        self.plan()
        self.assertEqual(self.rows["./"].made, (), "one Markdown document needs none")

    def test_a_page_of_an_earlier_copy_stays_as_it_was_changed(self):
        plan = self.with_parts("a.md")
        self.packed(plan)
        with zipfile.ZipFile(self.copy) as zf:
            manifest, page = zf.read("manifest.json"), zf.read("index.md")
        (self.folder / "manifest.json").write_bytes(manifest)
        for text in (page, page + b"\nmine\n"):
            (self.folder / "index.md").write_bytes(text)
            plan = self.with_parts("a.md")
            self.assertEqual(self.rows["./"].made, ())
            packed = self.packed(plan)
            self.assertEqual(packed["index.md"], len(text))
            self.assertNotIn("contents.md", packed)

    def test_a_folder_of_parts_that_is_left_out_has_its_row(self):
        names = ("parts/a.md", "parts/b.md")
        self.with_parts(*names)
        self.assertNotIn("parts/", self.rows)
        whole = self.rows["parts"].size_bytes
        self.assertGreater(whole, 0)
        plan = self.with_parts(*names, keep={"folders": {"parts": "out"}})
        self.assertEqual((self.rows["parts/"].choice, self.rows["parts"].size_bytes, self.rows["parts"].left_out), ("out", 0, names))
        self.assertEqual(plan.total_bytes, self.rows["./"].size_bytes)
        self.with_parts(*names, without=["parts/a.md"])
        self.assertEqual((self.rows["parts/"].choice, self.rows["parts/"].left_out, self.rows["parts"].left_out), ("in", names[:1], names[:1]))
        self.assertLess(self.rows["parts"].size_bytes, whole)
        self.assertGreater(self.rows["parts"].size_bytes, 0)

    def test_a_folder_ends_what_was_remembered_of_its_files(self):
        for name in ("notes/a.txt", "notes/b.txt", "other/a.txt", "top.txt"):
            self.write(name, "x")
        keep = {"files": {"notes/a.txt": "out", "other/a.txt": "out", "top.txt": "out"}}
        self.assertEqual(self.plan(keep=keep).excluded_project_rels, {"notes/a.txt", "other/a.txt", "top.txt"})
        self.assertEqual(self.plan(with_=["notes"], keep=keep).excluded_project_rels, {"other/a.txt", "top.txt"})
        self.assertEqual(self.plan(with_=["./"], keep=keep).excluded_project_rels, {"notes/a.txt", "other/a.txt"})
        plan = self.plan(without=["notes"], keep={"files": {"notes/a.txt": "in"}})
        self.assertEqual((plan.excluded_project_rels, plan.deltas), ({"notes/a.txt", "notes/b.txt"}, {"folders": {"notes": "out"}}))
        plan = self.plan(with_=["notes/b.txt"], without=["notes"], keep={"files": {"notes/a.txt": "in"}})
        self.assertEqual(plan.excluded_project_rels, {"notes/a.txt"}, "one that is named in the same request counts on top")
        self.assertEqual(plan.deltas, {"folders": {"notes": "out"}, "files": {"notes/b.txt": "in"}})

    def test_history_and_backups_end_what_was_remembered_of_their_files(self):
        self.write(".backups/report.hst", "h")
        self.write(".backups/report-1.md", "b")
        for row, name in (("backups", ".backups/report-1.md"), ("history", ".backups/report.hst")):
            with self.subTest(row):
                keep = {"files": {name: "in"}}
                self.assertIn(name, self.plan(keep=keep).included_project_rels)
                self.assertEqual((self.rows[row].choice, self.rows[row].left_out, self.rows[row].to_dict()["left_out"]), ("out", (), []), "the row shows that it goes in")
                plan = self.plan(without=[row], keep=keep)
                self.assertNotIn(name, plan.included_project_rels)
                self.assertEqual((self.rows[row].left_out, plan.deltas), ((name,), {}))
                self.assertIn(name, self.plan(with_=[name], without=[row]).included_project_rels, "one that is named in the same request counts on top")
                self.assertIn(name, self.plan(with_=[row], keep={"files": {name: "out"}}).included_project_rels)

    def test_backups_are_shown_once(self):
        self.write(".backups/report.hst", "h")
        self.write(".backups/report.1.md", "b")
        plan = self.plan()
        self.assertNotIn(".backups", self.rows)
        self.assertEqual((self.rows["history"].files, self.rows["backups"].files), ((".backups/report.hst",), (".backups/report.1.md",)))
        self.assertEqual(plan.included_project_rels, {"report.md"})
        for plan in (self.plan(with_=[".backups"]), self.plan(keep={"folders": {".backups": "in"}})):
            self.assertEqual((self.rows["history"].choice, self.rows["backups"].choice), ("in", "in"), "the old name of both")
            self.assertEqual(len(plan.included_project_rels), 3)

    @unittest.skipIf(os.name == "nt", "names that Windows does not have")
    def test_a_folder_called_like_a_row_can_be_chosen(self):
        names = ["pictures=x", "pictures=used", "parts=joined", "history=in", "outside", "outside:x", "package:y", "pictures:none", "parts:a", " spaced ", *sorted(share.RESERVED_ROWS)]
        for name in names:
            self.write(name + "/a.txt", "x")
        self.plan()
        shown = {re.sub("^[.]/", "", row.files[0]).rsplit("/", 1)[0]: row.name for row in self.rows.values() if row.kind == "folder" and row.name != "./"}
        self.assertEqual(sorted(shown), sorted(names))
        for name in names:
            with self.subTest(name):
                plan = self.plan(without=[shown[name]])
                self.assertEqual(plan.excluded_project_rels, {name + "/a.txt"})
                self.assertEqual(plan.deltas, {"folders": {name: "out"}})
                self.assertEqual(self.plan(without=[self.rows[shown[name]].files[0]]).excluded_project_rels, {name + "/a.txt"}, "a file in it too")

    @unittest.skipIf(os.name == "nt", "names that Windows does not have")
    def test_a_file_called_like_a_row_can_be_chosen(self):
        names = ["pictures=x", "pictures=used", "history", "outside", "package:y", "parts:a", "comments", "pictures"]
        for name in names:
            self.write(name, "x")
        self.plan()
        shown = {name.split("./")[-1]: name for name in self.rows["./"].files}
        self.assertEqual(sorted(shown), sorted([*names, "report.md"]))
        for name in names:
            with self.subTest(name):
                self.assertEqual(self.plan(without=[shown[name]]).excluded_project_rels, {name})
                self.assertEqual(self.rows["./"].left_out, (shown[name],))

    def test_a_value_that_a_row_does_not_have(self):
        self.assertEqual(self.plan(with_=["pictures=none", "parts=joined"]).deltas, {"pictures": "none", "parts": "joined"})
        for word in ("pictures=x", "parts=x"):
            with self.assertRaises(UsageError):
                self.plan(with_=[word])


class Remembered(Checks):
    """`--share-keep` writes into a file that the person wrote too."""

    def setUp(self):
        super().setUp()
        self.source = self.write("report.md", "text")
        self.write("photos/a.txt", "a")
        self.config = self.folder / ".pdfmd" / "config.yaml"
        self.config.parent.mkdir()

    def keep(self, *without: str) -> list[tuple]:
        """What is said of it."""
        pdfmd.folder_walk.cache_clear()
        with mock.patch.object(share, "emit") as emit:
            share.save_share_deltas(self.folder, share.plan_share(self.source, share_without=without, keep_deltas={}))
        return [call.args for call in emit.call_args_list]

    def test_only_its_own_block_changes(self):
        block = b"share:\n  folders:\n    photos: out\n"
        for name, before, after in (
            ("none yet", b"# mine\noptions:   # look\n    table-style:  'rules'\n\n# the end\n", None),
            ("no line end", b"options: {a: 1}", b"options: {a: 1}\n" + block),
            ("only a comment", b"# mine\n", b"# mine\n" + block),
            ("empty", b"", block),
            ("in the middle", b"b: 1  # one\n\nshare:\n  history: in  # old\n  files:\n    a: out\n\n# about a\na: 2\n", b"b: 1  # one\n\n" + block + b"\n# about a\na: 2\n"),
            ("in one line", b"share: {history: in}  # old\na: 2\n", block + b"a: 2\n"),
            ("without a value", b"share:\na: 2\n", block + b"a: 2\n"),
            ("a list of files", b"share:\n- a\n- b\n# next\na: 2\n", block + b"# next\na: 2\n"),
            ("Windows' line ends and a mark", b"\xef\xbb\xbf# m\xc3\xafne\r\nshare:\r\n  history: in\r\na: 2\r\n", b"\xef\xbb\xbf# m\xc3\xafne\r\n" + block.replace(b"\n", b"\r\n") + b"a: 2\r\n"),
            ("further in", b"  a: 1\n  share: {history: in}\n", b"  a: 1\n  share:\n    folders:\n      photos: out\n"),
            ("the end of the document", b"---\na: 1\n...\n", b"---\na: 1\n" + block + b"...\n"),
            ("a word in a text", b"a: |\n  share:\n    x\nb: 1\n", None),
        ):
            with self.subTest(name):
                self.config.write_bytes(before)
                self.assertEqual(self.keep("photos"), [])
                self.assertEqual(self.config.read_bytes(), before + block if after is None else after)

    def test_the_first_choice_again_takes_the_block_out(self):
        self.config.write_bytes(b"# mine\nshare:\n  folders:\n    photos: out\n\noptions:\n  a: 1  # one\n")
        self.assertEqual(self.keep(), [])
        self.assertEqual(self.config.read_bytes(), b"# mine\n\noptions:\n  a: 1  # one\n")
        when = self.config.stat().st_mtime_ns
        self.assertEqual(self.keep(), [])
        self.assertEqual(self.config.stat().st_mtime_ns, when, "nothing to change, nothing written")
        self.config.unlink()
        self.assertEqual(self.keep(), [])
        self.assertFalse(self.config.exists())

    def test_a_file_that_cannot_be_changed_safely_is_left_as_it_is(self):
        for name, before in (
            ("no YAML", b"options:\n  a: [1\nshare:\n  history: in\n"),
            ("no text", b"a: \xff\xfe\n"),
            ("no settings", b"- a\n- b\n"),
            ("all in braces", b"{a: 1, share: {history: in}}\n"),
            ("used elsewhere", b"share: &x\n  history: in\na: *x\n"),
            ("in itself", b"a: &a [*a]\n"),
            ("in itself, a block", b"a: &a\n  - *a\n"),
            ("itself among the choices", b"share: &a\n  files: *a\n"),
            ("nested deeply", b"a: " + b"[" * 3000 + b"]" * 3000 + b"\n"),
            ("twice", b"share:\n  history: in\nshare:\n  backups: in\n"),
        ):
            with self.subTest(name):
                self.config.write_bytes(before)
                said = self.keep("photos")
                self.assertEqual([(kind, ident) for kind, ident, _ in said], [("warning", "mdz-share-not-kept")])
                self.assertIn("config.yaml", said[0][2])
                self.assertIn("not remembered", said[0][2])
                self.assertEqual(self.config.read_bytes(), before)

    def test_a_file_that_was_made_read_only(self):
        kept = self.write("kept.yaml", "a: 1\n", self.root)
        for name in ("itself", "behind a link"):
            with self.subTest(name):
                if name == "itself":
                    self.config.write_bytes(b"a: 1\n")
                else:
                    self.config.unlink()
                    try:
                        self.config.symlink_to(kept)
                    except OSError:
                        self.skipTest("no symbolic links here")
                self.config.chmod(0o444)
                self.addCleanup(lambda path=self.config.resolve(): path.exists() and path.chmod(0o644))
                said = self.keep("photos")
                self.assertEqual([ident for _, ident, _ in said], ["mdz-share-not-kept"])
                self.assertIn("read-only", said[0][2])
                self.assertEqual(self.config.read_bytes(), b"a: 1\n")
                self.assertEqual(self.keep(), [], "nothing to write, nothing to say")
                self.config.chmod(0o644)

    def test_a_folder_that_cannot_be_written(self):
        with mock.patch.object(pdfmd, "atomic_write_bytes", side_effect=PermissionError(13, "Permission denied"), create=True):
            said = self.keep("photos")
        self.assertIn("Permission denied", said[0][2])

    def test_the_copy_is_made_all_the_same(self):
        for name, before in (("no YAML", b"a: [1\n"), ("in itself", b"options: &a {x: *a}\n"), ("nested deeply", b"a: " + b"[" * 3000 + b"]" * 3000 + b"\n")):
            with self.subTest(name):
                self.copy.unlink(missing_ok=True)
                self.copy_is_made(before)

    def copy_is_made(self, before: bytes):
        self.config.write_bytes(before)
        done = REAL_RUN([sys.executable, str(ROOT / "pdfmd.py"), str(self.source), "--share", str(self.copy), "--share-keep", "--share-without", "photos", "--json"],
                        env={**os.environ, "PATH": "/nowhere"}, cwd=self.folder, capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        self.assertIn("mdz-share-not-kept", [item["id"] for item in json.loads(done.stdout)["warnings"]])
        self.assertTrue(self.copy.is_file())
        self.assertEqual(self.config.read_bytes(), before)


@unittest.skipUnless(shutil.which("pandoc") and shutil.which("kpsewhich") and LATEX and READS_PDF, "needs Pandoc, LaTeX and a reader of PDFs")
class RealPackage(Checks):
    TEXT = f"---\npdf-engine: {LATEX}\nheader-includes: |\n  \\usepackage{{foopkg}}\n---\n\nHi \\foo\n"
    PACKAGE = "\\ProvidesPackage{foopkg}\n\\newcommand{\\foo}{there}\n"

    def share(self, source: Path, *words: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), str(source), "--share", str(self.copy), *words], cwd=source.parent, env={**os.environ},
                              capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=300)

    def test_one_that_came_in_the_opened_archive(self):
        source = self.opened({"report.md": self.TEXT, "pdfmd/tex/foopkg.sty": self.PACKAGE}, saved=True)
        done = self.share(source)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with zipfile.ZipFile(self.copy) as zf:
            self.assertIn("pdfmd/tex/foopkg.sty", zf.namelist())
        done = self.share(source, "--share-without", "package:foopkg")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("isolated build failed (LaTeX Error: File `foopkg.sty' not found.)", done.stderr)

    def test_one_that_a_persons_own_search_path_finds(self):
        self.write("foopkg.sty", self.PACKAGE, self.root / "mine")
        os.environ["TEXINPUTS"] = str(self.root / "mine") + os.pathsep
        done = self.share(self.write("report.md", self.TEXT))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("foopkg.sty is used by the build but excluded", done.stderr)
        self.assertIn("isolated build failed (LaTeX Error: File `foopkg.sty' not found.)", done.stderr)


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


@unittest.skipUnless(shutil.which("pandoc") and ENGINE and READS_PDF, "needs Pandoc, a PDF engine and a reader of PDFs")
class RealCode(Checks):
    """The builds are real, and a filter that runs leaves a line behind."""

    def setUp(self):
        super().setUp()
        self.ran = self.root / "ran.txt"
        self.lua = f'local f = io.open([[{self.ran}]], "a"); f:write("ran\\n"); f:close()\nfunction Str(s) return pandoc.Str("changed") end\n'

    def text(self, options: str = "") -> str:
        return f"---\npdf-engine: {ENGINE}\n" + (f"pdfmd-options:\n{options}" if options else "") + "---\n\nword\n"

    def times(self) -> int:
        return len(self.ran.read_text(encoding="utf-8").split()) if self.ran.is_file() else 0

    def noted(self) -> dict[str, str]:
        """What pdfmd remembers of code and archives."""
        return {path.name: path.read_text(encoding="utf-8") for path in (self.root / "cfg" / "pdfmd").glob("*") if path.name in ("known-lua.txt", "trusted-mdz.json", "mdz-saved.txt")}

    def share(self, source: Path, **more) -> "share.VerifyResult":
        """The check of a copy; the project and what is remembered are as before."""
        def lie() -> dict[str, bytes]:
            return {path.relative_to(source.parent).as_posix(): path.read_bytes() for path in source.parent.rglob("*") if path.is_file()}

        files, noted = lie(), self.noted()
        pdfmd.load_config.cache_clear()
        pdfmd.folder_walk.cache_clear()
        result = share.write_shared_mdz(source, self.copy, **more)[1]
        self.assertEqual(lie(), files)
        now = self.noted()
        if not os.environ.get(FOREIGN):         # the copy is noted as made here
            self.assertIn(str(self.copy), now.pop("mdz-saved.txt"))
            noted.pop("mdz-saved.txt", None)
        self.assertEqual(now, noted)
        return result

    def test_a_projects_own_filter_is_no_false_alarm(self):
        self.write("report.md", self.text())
        self.write("report.lua", self.lua)
        result = self.share(self.folder / "report.md")
        self.assertTrue(result.ok, result.message)
        self.assertNotIn("report.lua", result.message)
        self.assertEqual(self.times(), 2, "once for the document and once for the copy")

    def test_that_of_a_held_archive_runs_in_neither_build(self):
        above = "pdfmd-options:\n  stamp: true\n  lua-filter: "
        for name, main, files in (
            ("beside the document", "report.md", {"report.lua": self.lua}),
            ("above it", "sub/report.md", {".pdfmd/metadata.yaml": above + "evil.lua\n", ".pdfmd/evil.lua": self.lua}),
            ("beside the project", "report.md", {".pdfmd/metadata.yaml": above + "../../../../../used/evil.lua\n", "pdfmd/used/evil.lua": self.lua}),
        ):
            with self.subTest(name):
                result = self.share(self.opened({main: self.text(), **files}, saved=False, main=main))
                self.assertEqual(self.times(), 0)
                self.assertIn("report.lua" if name == "beside the document" else "evil.lua", result.message)
                self.assertEqual(result.ok, name == "beside the document", "the other two are not in the copy, which says so")

    def test_a_text_saved_while_a_held_one_is_checked(self):
        source = self.opened({"sub/report.md": self.text(), ".pdfmd/metadata.yaml": "pdfmd-options:\n  lua-filter: evil.lua\n", ".pdfmd/evil.lua": self.lua}, saved=False, main="sub/report.md")

        def run(cmd, **more):
            done = REAL_RUN(cmd, **more)
            source.write_text(self.text() + "more\n", encoding="utf-8")
            return done
        with mock.patch("subprocess.run", side_effect=run):
            share.write_shared_mdz(source, self.copy)
        self.assertIn("more", source.read_text(encoding="utf-8"))
        self.assertEqual((self.times(), self.noted()), (0, {}))

    def test_that_of_an_archive_of_ones_own_is_found_beside_the_project(self):
        source = self.opened({"report.md": self.text(), ".pdfmd/metadata.yaml": "pdfmd-options:\n  lua-filter: ../../../../../used/mine.lua\n", "pdfmd/used/mine.lua": self.lua}, saved=True)
        self.share(source)
        self.assertGreaterEqual(self.times(), 1)

    def test_a_filter_that_the_persons_settings_switch_off(self):
        self.write("pdfmd/config.yaml", "options:\n  no-auto: [lua]\n", self.root / "cfg")
        for options in ("", "  lua-filter: report.lua\n"):
            with self.subTest(options):
                self.write("report.md", self.text(options))
                self.write("report.lua", self.lua)
                result = self.share(self.folder / "report.md")
                self.assertEqual(self.times(), 0)
                self.assertTrue(result.ok, result.message)
                self.assertIn("report.lua", result.message, "it was not part of the check")

    def test_only_what_ran_for_the_document_runs_in_the_copy(self):
        self.write("report.md", self.text())
        self.write("report.lua", self.lua)
        self.write("old/other.lua", self.lua.replace("ran\\n", "other\\n"))
        result = self.share(self.folder / "report.md")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.ran.read_text(encoding="utf-8").split(), ["ran", "ran"])
        self.assertIn("other.lua", result.message)
        self.assertNotIn("report.lua", result.message)

    def test_a_filter_that_strict_lets_run_only_where_it_is_known(self):
        # a computer without pdfmd's fonts warns of the ones it uses instead, and with `strict` a warning fails the build
        source = self.write("report.md", self.text("  strict: true\n  mute: [main-font-missing, mono-font-missing, preferred-font-missing]\n"))
        lua = self.write("report.lua", self.lua)
        result = self.share(source)
        self.assertFalse(result.ok, "the document does not build either")
        self.assertEqual(self.times(), 0, "new here")
        self.assertIn("report.lua", result.message)
        for name, know in (("the file", lambda: lua_filters.remember_lua([(lua_filters.lua_digest(lua), str(lua))])),
                           ("its folder", lambda: pdfmd.load_package("pdfmd_config.trust").trust_folder(self.folder, include_legacy=True))):
            with self.subTest(name):
                (self.root / "cfg" / "pdfmd" / "known-lua.txt").unlink(missing_ok=True)
                self.ran.unlink(missing_ok=True)
                know()
                result = self.share(source)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.times(), 2)

    def test_the_check_writes_nothing_into_the_project(self):
        source = self.write("report.md", self.text("  stamp: true\n  backup: true\n"))
        self.assertTrue(self.share(source).ok)

    def test_a_picture_that_is_left_out(self):
        source = self.write("report.md", self.text() + "\n![](images/a.png){width=2cm}\n")
        self.write("images/a.txt", "x")
        (self.folder / "images" / "a.png").write_bytes(PNG)
        self.assertTrue(self.share(source).ok)
        for fresh in (False, True):
            with self.subTest(fresh=fresh):
                if fresh:
                    done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), str(source)], cwd=self.folder, env={**os.environ}, capture_output=True, encoding="utf-8",
                                          errors="replace", stdin=subprocess.DEVNULL, timeout=300)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                result = self.share(source, share_without=["pictures"])
                self.assertFalse(result.ok, result.message)
                self.assertIn("a.png", result.message)

    def test_a_picture_that_the_collection_does_not_reach(self):
        source = self.write("a/b/c/report.md", self.text() + "\n![](../../../img/my%20a.png){width=2cm}\n")
        self.write("img/a.txt", "x")
        picture = self.folder / "img" / "my a.png"
        picture.write_bytes(PNG)
        result = self.share(source)
        self.assertFalse(result.ok, "neither build has it, but the document does: " + result.message)
        self.assertIn("a.png", result.message)
        picture.unlink()
        self.assertTrue(self.share(source).ok, "the document lacks it too")

    def test_a_picture_that_the_document_misses_too(self):
        result = self.share(self.write("report.md", self.text() + "\n![](images/gone.png)\n"))
        self.assertTrue(result.ok, result.message)
        self.assertIn("both builds lost:", result.message)
        self.assertIn("gone.png", result.message)

    @unittest.skipUnless(shutil.which("pandoc") and shutil.which("typst") and LATEX and READS_PDF, "needs Pandoc, LaTeX, Typst and a PDF reader")
    def test_both_builds_name_latex_fallback_and_dropped_command(self):
        doc = self.write(
            "report.md",
            f"---\npdf-engine: [{LATEX}, typst]\n---\n\nText.\n\n\\undefinedcmd{{x}}\n",
        )
        result = self.share(doc)
        self.assertTrue(result.ok, result.message)
        self.assertIn("both builds lost:", result.message)
        self.assertIn("typst used after", result.message.lower())
        self.assertIn("LaTeX the Typst output could not express", result.message)

    @unittest.skipUnless(shutil.which("pandoc") and shutil.which("typst") and READS_PDF, "needs Pandoc, Typst and a PDF reader")
    def test_real_named_broken_metadata_file_explains_why(self):
        doc = self.write("report.md", "---\npdf-engine: typst\npdfmd-options:\n  yaml: extra.yaml\n---\n\nText.\n")
        self.write("extra.yaml", "title: [unclosed\n")
        result = self.share(doc)
        self.assertFalse(result.ok, result.message)
        self.assertNotIn("Metadata file not found", result.message)
        self.assertIn("extra.yaml", result.message)
        self.assertIn("cannot be read", result.message)

    @unittest.skipUnless(shutil.which("latexmk") and shutil.which("xelatex"), "needs latexmk")
    def test_the_settings_of_latexmk_count_where_latexmk_built_it(self):
        self.write(".latexmkrc", f'$pdf_mode = 5; open(my $f, ">>", "{self.ran.as_posix()}"); print $f "ran\\n"; close $f;\n')
        for engine, times in (("latexmk", 2), ("xelatex", 0)):
            with self.subTest(engine):
                self.ran.unlink(missing_ok=True)
                result = self.share(self.write("report.md", self.text().replace(ENGINE, engine)))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(bool(self.times()), bool(times))
                self.assertEqual(".latexmkrc" in result.message, not times)


class Apart(unittest.TestCase):
    def test_the_first_place_where_two_texts_differ(self):
        say = share._first_apart
        self.assertEqual(say("the period is [1] and so on", "the period is (Halliday et al., 2014) and so on"), "after “the period is”, yours has “[1]”, the copy “(Halliday et al., 2014)”")
        self.assertEqual(say("10 m / s here", "10 m/s here"), "only the blanks between its words differ")
        self.assertEqual(say("5 m / s is [1] fast", "5 m/s is (A) fast"), "after “m / s is”, yours has “[1]”, the copy “(A)”")
        self.assertEqual(say("a b c", "a b"), "after “a b”, yours has “c”, the copy nothing")
        self.assertEqual(say("a", "a " + "x " * 20), "after “a”, yours has nothing more, the copy “x x x x x x x x …”")
        long = "word " * 3000
        self.assertEqual(say(long + "one", long + "two"), "after “word word word word”, yours has “one”, the copy “two”")


if __name__ == "__main__":
    unittest.main()
