"""`.mdz` written by pdfmd and round-trip read (docs/design/mdz.md, step 3a)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import container, manifest, route  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


# what pdfmd puts beside a document for a moment, and names that only look like it
WORKING = (".pdfmd-live-a1b2-report.md", ".pdfmd-stdin-77.md", ".inkmd-stdin-x1.md", ".pdfmd-wikilinks-x1.md", ".report.pdfmd-defaults.md", ".report.md.4711.tmp",
           ".report.md.4711.0a1b2c3d.part", ".report.pdf.edit.tmp", ".pdfmd-uncropped-x1/report.pdf")
LIKE_WORKING = (".pdfmd-notes.md", "live.tmp", ".draft.md", "report.4711.tmp")


class WriteBase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.home = self.root / "home"
        self.cfg = self.home / "c" / "pdfmd"
        self.data = self.home / "d"
        self.work = self.root / "work"
        self.home.mkdir()
        self.cfg.mkdir(parents=True)
        self.data.mkdir(parents=True)
        self.work.mkdir()
        self.env = {
            **os.environ,
            "XDG_CONFIG_HOME": str(self.home / "c"),
            "XDG_CACHE_HOME": str(self.home / "k"),
            "XDG_DATA_HOME": str(self.data),
            "APPDATA": str(self.home / "c"),
            "LOCALAPPDATA": str(self.data),
            "TMPDIR": str(self.home),
            "PDFMD_NO_PROMPT": "1",
        }
        self.env.pop("PDFMD_CONFIG", None)
        self.env.pop("TEXINPUTS", None)

    def write(self, path: Path, content) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_bytes(content.encode("utf-8"))
        return path

    def run_pdfmd(self, *args, cwd: Path | None = None, env: dict | None = None, status: int = 0) -> str:
        done = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), *args],
            cwd=cwd or self.work,
            env=env if env is not None else self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(done.returncode, status, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def read_archive(self, path: Path) -> tuple[dict, dict[str, bytes], dict[str, zipfile.ZipInfo]]:
        with zipfile.ZipFile(path, "r") as zf:
            infos = {info.filename: info for info in zf.infolist()}
            files = {name: zf.read(name) for name in infos if not name.endswith("/")}
        data = json.loads(files["manifest.json"].decode("utf-8"))
        return data, files, infos

    def set_env_isolated(self):
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        pdfmd.load_config.cache_clear()
        pdfmd.folder_walk.cache_clear()
        self.addCleanup(pdfmd.load_config.cache_clear)
        self.addCleanup(pdfmd.folder_walk.cache_clear)


class ManifestDump(WriteBase):
    def test_canonical_json_and_unicode(self):
        data = {"spec": {"version": "1.2.2"}, "title": "Caf\u00e9 \u2014 r\u00e9sum\u00e9", "mode": "document"}
        raw = manifest.dump(data)
        self.assertIsInstance(raw, bytes)
        text = raw.decode("utf-8")
        self.assertTrue(text.endswith("\n"))
        self.assertFalse(text.endswith("\n\n"))
        self.assertIn("Caf\u00e9 \u2014 r\u00e9sum\u00e9", text)
        self.assertIn("\n  \"spec\"", text)
        parsed = manifest.parse(raw)
        self.assertEqual(parsed.data, data)

    def test_rejects_nan_infinity_and_non_serializable(self):
        for bad in ({"x": float("nan")}, {"x": float("inf")}, {"x": float("-inf")}, {"x": object()}, ["not", "a", "dict"]):
            with self.subTest(bad=repr(bad)):
                with self.assertRaises((container.MdzError, ValueError)):
                    manifest.dump(bad)

    def test_preserves_unknown_fields_at_every_depth(self):
        existing = {
            "spec": {"version": "1.2.2", "extraSpec": 42},
            "author": {"name": "Old", "email": "old@example.org"},
            "custom": {"nested": {"keep": True, "items": [1, 2]}},
            "pdfmd": {"layout": 1, "futureKey": {"a": "b"}},
        }
        updates = {
            "spec": {"version": "1.2.2"},
            "author": {"name": "New"},
            "pdfmd": {"layout": 1, "main": "report.md"},
        }
        merged = manifest.merge_manifest(existing, updates)
        self.assertEqual(merged["spec"]["extraSpec"], 42)
        self.assertEqual(merged["author"], {"name": "New", "email": "old@example.org"})
        self.assertEqual(merged["custom"], {"nested": {"keep": True, "items": [1, 2]}})
        self.assertEqual(merged["pdfmd"]["futureKey"], {"a": "b"})
        self.assertEqual(merged["pdfmd"]["main"], "report.md")


class SingleAndPartsWrite(WriteBase):
    def test_single_file_md_has_no_generated_toc_and_extracts_metadata(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        proj = self.work / "single"
        doc = self.write(
            proj / "report.md",
            "---\n"
            "title: Lab One\n"
            "author: A. Researcher\n"
            "lang: en-GB\n"
            "description: Study of X\n"
            "keywords: [alpha, beta]\n"
            "mainfont: STIX Two Text\n"
            "---\n\n"
            "# Introduction\n\nBody.\n",
        )
        self.write(proj / "alt.md", "# Alternative\n")
        out = self.work / "report.mdz"
        writer.write_mdz(doc, out)

        data, files, _ = self.read_archive(out)
        self.assertEqual(data["spec"]["version"], "1.2.2")
        self.assertEqual(data["mode"], "document")
        self.assertEqual(data["entryPoint"], "report.md")
        self.assertNotIn("index.md", files)
        self.assertNotIn("contents.md", files)
        self.assertEqual(data["title"], "Lab One")
        self.assertEqual(data["author"], {"name": "A. Researcher"})
        self.assertEqual(data["language"], "en-GB")
        self.assertEqual(data["description"], "Study of X")
        self.assertEqual(data["keywords"], ["alpha", "beta"])
        self.assertEqual(data["pdfmd"]["layout"], 1)
        self.assertEqual(data["pdfmd"]["main"], "report.md")
        self.assertEqual(data["pdfmd"]["documents"], ["alt.md"])
        self.assertEqual(data["pdfmd"]["generated"], {})
        self.assertEqual(data["pdfmd"]["pdfmdVersion"], pdfmd.PDFMD_VERSION)
        self.assertIn("STIX Two Text", data["pdfmd"]["fonts"])
        self.assertNotIn("rootPrefix", data["pdfmd"])

    def test_multipart_generates_index_toc_and_respects_user_edits(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        proj = self.work / "multi"
        doc = self.write(
            proj / "report.md",
            "---\ntitle: Parts Report\npdfmd-options:\n  parts: auto\n---\n\n",
        )
        self.write(proj / "parts" / "01-intro.md", "# Intro\n\nFirst part.\n")
        self.write(proj / "parts" / "02-results.md", "---\ntitle: Results Section\n---\n\nSecond part.\n")
        out = proj / "report.mdz"
        writer.write_mdz(doc, out)

        data, files, _ = self.read_archive(out)
        self.assertEqual(data["entryPoint"], "index.md")
        self.assertEqual(data["pdfmd"]["main"], "report.md")
        self.assertIn("index.md", files)
        toc = files["index.md"].decode("utf-8")
        self.assertIn("# Parts Report", toc)
        self.assertIn("parts/01-intro.md", toc)
        self.assertIn("parts/02-results.md", toc)
        self.assertIn("Results Section", toc)
        expected_hash = hashlib.sha256(files["index.md"]).hexdigest()
        self.assertEqual(data["pdfmd"]["generated"]["index.md"], expected_hash)
        # Generated TOC is NOT written onto disk inside the project folder
        self.assertFalse((proj / "index.md").exists())

        # Re-write with new part -> unedited TOC is regenerated
        self.write(proj / "parts" / "03-end.md", "# Conclusion\n\nDone.\n")
        writer.write_mdz(doc, out)
        data2, files2, _ = self.read_archive(out)
        self.assertIn("parts/03-end.md", files2["index.md"].decode("utf-8"))
        self.assertEqual(data2["pdfmd"]["generated"]["index.md"], hashlib.sha256(files2["index.md"]).hexdigest())

        # Simulate user editing index.md on disk (with manifest.json present in folder)
        custom_toc = "# My Custom Index\n\nEdited by hand.\n"
        self.write(proj / "manifest.json", manifest.dump(data2))
        self.write(proj / "index.md", custom_toc)
        writer.write_mdz(doc, out)
        data3, files3, _ = self.read_archive(out)
        self.assertEqual(files3["index.md"].decode("utf-8"), custom_toc)
        self.assertNotIn("index.md", data3["pdfmd"]["generated"])

    def test_multipart_uses_contents_md_when_index_taken_and_falls_back(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        proj = self.work / "taken"
        doc = self.write(proj / "report.md", "---\ntitle: Taken\npdfmd-options:\n  parts: auto\n---\n")
        self.write(proj / "parts" / "01-a.md", "# A\n")
        self.write(proj / "index.md", "# Existing Index\n")
        out = self.work / "taken.mdz"
        writer.write_mdz(doc, out)
        data, files, _ = self.read_archive(out)
        self.assertEqual(data["entryPoint"], "contents.md")
        self.assertEqual(files["index.md"].decode("utf-8"), "# Existing Index\n")
        self.assertIn("contents.md", data["pdfmd"]["generated"])

        # Both index.md and contents.md taken by project -> safe fallback
        self.write(proj / "contents.md", "# Existing Contents\n")
        out2 = self.work / "taken2.mdz"
        writer.write_mdz(doc, out2)
        data2, files2, _ = self.read_archive(out2)
        self.assertNotIn(data2["entryPoint"], ("index.md", "contents.md"))
        self.assertTrue(data2["entryPoint"].endswith(".md"))
        self.assertEqual(files2["contents.md"].decode("utf-8"), "# Existing Contents\n")
        self.assertIn(data2["entryPoint"], data2["pdfmd"]["generated"])

    def test_non_markdown_main_generates_toc_and_parses_validly(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        for ext, body in ((".tex", "\\documentclass{article}\n\\begin{document}\nHi\n\\end{document}\n"),
                          (".typ", "= Hello\n\nTypst body.\n")):
            with self.subTest(ext=ext):
                proj = self.work / f"nonmd-{ext[1:]}"
                doc = self.write(proj / f"main{ext}", body)
                out = self.work / f"nonmd-{ext[1:]}.mdz"
                writer.write_mdz(doc, out)
                data, files, _ = self.read_archive(out)
                self.assertEqual(data["entryPoint"], "index.md")
                self.assertEqual(data["pdfmd"]["main"], f"main{ext}")
                self.assertIn(f"main{ext}", files["index.md"].decode("utf-8"))
                self.assertIn("index.md", data["pdfmd"]["generated"])
                # Valid MDZip manifest and container
                found = container.read(out, container.Limits())
                parsed = manifest.parse(container.read_file(found, manifest.NAME))
                self.assertEqual(manifest.first_file(found, parsed), "index.md")
                # pdfmd route selects pdfmd.main instead of generated TOC
                self.assertEqual(route.entry_of(found, parsed, None), f"main{ext}")
                self.assertEqual(route.entry_of(found, parsed, "index.md"), "index.md")


class PackingRules(WriteBase):
    def test_hidden_kept_junk_skipped_and_self_skipped(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        proj = self.work / "pack"
        doc = self.write(proj / "report.md", "# Report\n")
        self.write(proj / ".pdfmd" / "config.yaml", "options: {table-style: rules}\n")
        self.write(proj / ".pdfmd" / "metadata.yaml", "lang: en\n")
        self.write(proj / ".backups" / "report.hst", "build-1\n")
        self.write(proj / ".DS_Store", b"junk")
        self.write(proj / "Thumbs.db", b"junk")
        self.write(proj / "desktop.ini", b"junk")
        self.write(proj / ".git" / "HEAD", "ref: refs/heads/main\n")
        self.write(proj / "node_modules" / "x" / "index.js", "module.exports = 1\n")
        self.write(proj / "__pycache__" / "m.cpython-312.pyc", b"\x00\x01")
        for suffix in (".aux", ".log", ".out", ".toc", ".bbl", ".blg", ".fls", ".fdb_latexmk", ".synctex.gz", ".assembled.md"):
            self.write(proj / f"report{suffix}", b"leftover")
        self.write(proj / ".pdfmd-mdz-stale.part", b"partial")
        for name in WORKING:
            self.write(proj / name, b"a draft")
        for name in LIKE_WORKING:
            self.write(proj / name, b"somebody's own")
        out = proj / "report.mdz"
        self.write(out, b"old-archive")
        writer.write_mdz(doc, out)

        _, files, _ = self.read_archive(out)
        self.assertEqual(files[".pdfmd/config.yaml"], b"options: {table-style: rules}\n")
        self.assertEqual(files[".pdfmd/metadata.yaml"], b"lang: en\n")
        self.assertEqual(files[".backups/report.hst"], b"build-1\n")
        for skipped in (".DS_Store", "Thumbs.db", "desktop.ini", ".git/HEAD", "node_modules/x/index.js",
                        "__pycache__/m.cpython-312.pyc", "report.aux", "report.log", "report.assembled.md",
                        ".pdfmd-mdz-stale.part", "report.mdz", *WORKING):
            self.assertNotIn(skipped, files, skipped)
        self.assertEqual([name for name in LIKE_WORKING if name not in files], [])

    def test_compression_choices(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        proj = self.work / "comp"
        doc = self.write(proj / "report.md", "# Report\n" + ("hello " * 100))
        self.write(proj / "pic.png", PNG)
        self.write(proj / "doc.pdf", b"%PDF-1.4\n" + b"0" * 500)
        self.write(proj / "vec.svg", "<svg xmlns='http://www.w3.org/2000/svg'></svg>")
        self.write(proj / "extra.tex", "\\section{A}\n" + ("text " * 100))
        self.write(proj / "meta.yaml", "title: Test\n" + ("note: x\n" * 50))
        out = self.work / "comp.mdz"
        writer.write_mdz(doc, out)

        _, _, infos = self.read_archive(out)
        self.assertEqual(infos["pic.png"].compress_type, zipfile.ZIP_STORED)
        self.assertEqual(infos["doc.pdf"].compress_type, zipfile.ZIP_STORED)
        self.assertEqual(infos["report.md"].compress_type, zipfile.ZIP_DEFLATED)
        self.assertEqual(infos["vec.svg"].compress_type, zipfile.ZIP_DEFLATED)
        self.assertEqual(infos["extra.tex"].compress_type, zipfile.ZIP_DEFLATED)
        self.assertEqual(infos["meta.yaml"].compress_type, zipfile.ZIP_DEFLATED)

    def test_a_link_target_is_said_as_it_was_typed(self):
        from pdfmd_mdz import writer

        for told, wanted in (("\\\\?\\C:\\x\\data.csv", "C:\\x\\data.csv"), ("..\\data.csv", "..\\data.csv"), ("../data.csv", "../data.csv")):
            with mock.patch.object(writer.os, "readlink", return_value=told):
                self.assertEqual(writer.link_target_of(Path("link")), wanted)

    def test_symlinks_stored_and_dead_symlink_warns(self):
        from pdfmd_base import RESULT_LISTENER
        from pdfmd_mdz import writer

        if not hasattr(os, "symlink"):
            self.skipTest("symlinks unavailable")
        self.set_env_isolated()
        proj = self.work / "links"
        outside = self.write(self.work / "shared" / "data.csv", "a,b\n1,2\n")
        doc = self.write(proj / "report.md", "# Report\n")
        os.symlink(str(outside), str(proj / "data.csv"))
        os.symlink(str(self.work / "missing.txt"), str(proj / "dead.txt"))
        out = self.work / "links.mdz"

        events = []
        token = RESULT_LISTENER.set(lambda kind, *payload: events.append((kind, *payload)))
        try:
            writer.write_mdz(doc, out)
        finally:
            RESULT_LISTENER.reset(token)

        dead_warnings = [e for e in events if e[0] == "diagnostic" and e[2] == "mdz-dead-link"]
        self.assertTrue(dead_warnings, f"Expected mdz-dead-link warning, got {events}")
        data, files, _ = self.read_archive(out)
        self.assertEqual(files["data.csv"], b"a,b\n1,2\n")
        self.assertNotIn("dead.txt", files)
        self.assertEqual(data["pdfmd"]["symlinks"]["data.csv"], str(outside))


class SidecarAndReach(WriteBase):
    def test_above_layers_packed_and_roundtrip_precedence(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        self.write(
            self.cfg / "metadata.yaml",
            "title: Global Title\n"
            "lang: de\n"
            "keywords: [global-kw]\n",
        )
        course = self.work / "course"
        unit = course / "unit1"
        proj = unit / "lab"
        self.write(course / ".pdfmd" / "metadata.yaml", "lang: fr\nkeywords: [course-kw]\ndescription: From course\n")
        self.write(course / ".pdfmd" / "config.yaml", "options: {table-style: zebra}\n")
        self.write(unit / ".pdfmd" / "metadata.yaml", "description: From unit\n")
        self.write(proj / ".pdfmd" / "metadata.yaml", "keywords: [project-kw]\n")
        doc = self.write(proj / "report.md", "---\ntitle: Project Title\n---\n\nHello.\n")
        out = self.work / "above.mdz"
        writer.write_mdz(doc, out)

        _, files, _ = self.read_archive(out)
        self.assertIn("pdfmd/above/global.yaml", files)
        self.assertIn("pdfmd/above/0/metadata.yaml", files)
        self.assertIn("pdfmd/above/0/config.yaml", files)
        self.assertIn("pdfmd/above/1/metadata.yaml", files)
        self.assertIn(".pdfmd/metadata.yaml", files)
        self.assertIn(b"From course", files["pdfmd/above/0/metadata.yaml"])
        self.assertIn(b"From unit", files["pdfmd/above/1/metadata.yaml"])
        self.assertIn(b"project-kw", files[".pdfmd/metadata.yaml"])

        # Round-trip mount via route.py in a clean scratch environment (no host config/ancestors!)
        fresh_cfg = self.root / "fresh_cfg" / "pdfmd"
        fresh_cfg.mkdir(parents=True)
        with mock.patch.dict(os.environ, {**self.env, "XDG_CONFIG_HOME": str(fresh_cfg.parent)}, clear=True):
            pdfmd.load_config.cache_clear()
            pdfmd.folder_walk.cache_clear()
            found, mf = route.opened(out, type("A", (), {"mdz_lenient": False, "entry": None})())
            scratch = self.root / "rt_scratch"
            layout = route.unpack_build_layout(found, mf, scratch)
            try:
                self.assertFalse((layout.project_dir / "pdfmd").exists())
                layers = pdfmd.folder_metadata_files(str(layout.project_dir))
                # Nearest first: project > unit (1) > course (0) > manifest > global
                joined = [p.read_text(encoding="utf-8") for p in layers]
                self.assertIn("project-kw", joined[0])
                self.assertIn("From unit", joined[1])
                self.assertIn("From course", joined[2])
                self.assertIn("Global Title", joined[-1])
                # Verify effective merged precedence
                merged = {}
                for path in reversed(layers):
                    merged.update(pdfmd.metadata_file_yaml(path))
                self.assertEqual(merged["keywords"], ["project-kw"])
                self.assertEqual(merged["description"], "From unit")
                self.assertEqual(merged["lang"], "fr")
            finally:
                shutil.rmtree(scratch, ignore_errors=True)

    def test_used_external_bib_and_csl_packed_and_resolved(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        pandoc_dir = self.data / "pandoc"
        self.write(pandoc_dir / "csl" / "my-style.csl", "<style xmlns='http://purl.org/net/xbiblio/csl'></style>\n")
        ext_bib = self.write(self.root / "library" / "refs.bib", "@book{doe, title={External Book}, author={Doe, Jane}, year={2021}}\n")
        proj = self.work / "used"
        doc = self.write(
            proj / "report.md",
            f"---\ntitle: Cite Test\nbibliography: {ext_bib}\ncsl: my-style.csl\n---\n\nSee [@doe].\n",
        )
        out = self.work / "used.mdz"
        with mock.patch("pdfmd_engines.tools.pandoc_user_data_dir", return_value=pandoc_dir):
            writer.write_mdz(doc, out)

        data, files, _ = self.read_archive(out)
        self.assertIn("pdfmd/used/refs.bib", files)
        self.assertIn("pdfmd/used/my-style.csl", files)
        self.assertEqual(data["pandoc"]["bibliography"], "pdfmd/used/refs.bib")
        self.assertEqual(data["pandoc"]["csl"], "pdfmd/used/my-style.csl")
        self.assertIn("pdfmd/used/refs.bib", data["pdfmd"]["used"])
        self.assertIn("pdfmd/used/my-style.csl", data["pdfmd"]["used"])

        # Round-trip below_everything resolves pdfmd/used/* to sibling scratch dir
        found, mf = route.opened(out, type("A", (), {"mdz_lenient": False, "entry": None})())
        scratch = self.root / "rt_used"
        layout = route.unpack_build_layout(found, mf, scratch)
        try:
            self.assertFalse((layout.project_dir / "pdfmd").exists())
            meta = route.below_everything(mf, layout.project_dir, used_dir=layout.used_dir)
            self.assertEqual(len(meta["bibliography"]), 1)
            self.assertTrue(Path(meta["bibliography"][0]).is_file())
            self.assertFalse(Path(meta["bibliography"][0]).is_relative_to(layout.project_dir))
            self.assertTrue(Path(meta["csl"]).is_file())
            self.assertFalse(Path(meta["csl"]).is_relative_to(layout.project_dir))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def test_tex_packages_boolean_and_list_and_no_shadowing(self):
        from pdfmd_attach import bundle_package_names
        from pdfmd_mdz import writer

        self.set_env_isolated()
        tree = self.root / "texmf"
        pkg_a = self.write(tree / "pkga.sty", "\\ProvidesPackage{pkga}[2026/01/01]\n\\newcommand{\\PkgA}{A}\n")
        pkg_a_yaml = self.write(tree / "pkga-pdfmd.yaml", "title: Helper\n")
        pkg_b = self.write(tree / "pkgb.sty", "\\ProvidesPackage{pkgb}[2026/01/01]\n\\newcommand{\\PkgB}{B}\n")

        def fake_find(name: str):
            return {"pkga.sty": pkg_a, "pkgb.sty": pkg_b}.get(name)

        proj = self.work / "texproj"
        self.write(proj / "preamble.tex", "\\usepackage{pkga}\n\\usepackage{pkgb}\n")
        doc_bool = self.write(proj / "bool.md", "---\npdfmd-options:\n  bundle-packages: true\n---\n\nHi.\n")
        doc_list = self.write(proj / "list.md", "---\npdfmd-options:\n  bundle-packages: [pkga]\n---\n\nHi.\n")
        doc_csv = self.write(proj / "csv.md", "---\npdfmd-options:\n  bundle-packages: \"pkga, pkgb\"\n---\n\nHi.\n")

        self.assertEqual(bundle_package_names(doc_bool, []), (True, ()))
        self.assertEqual(bundle_package_names(doc_list, []), (True, ("pkga",)))
        self.assertEqual(bundle_package_names(doc_csv, []), (True, ("pkga", "pkgb")))

        with mock.patch("pdfmd_attach.find_in_tex_tree", side_effect=fake_find):
            out_bool = self.work / "bool.mdz"
            writer.write_mdz(doc_bool, out_bool)
            data_b, files_b, _ = self.read_archive(out_bool)
            self.assertIn("pdfmd/tex/pkga.sty", files_b)
            self.assertIn("pdfmd/tex/pkga-pdfmd.yaml", files_b)
            self.assertIn("pdfmd/tex/pkgb.sty", files_b)
            self.assertEqual(sorted(data_b["pdfmd"]["packages"]), ["pkga", "pkgb"])

            out_list = self.work / "list.mdz"
            writer.write_mdz(doc_list, out_list)
            data_l, files_l, _ = self.read_archive(out_list)
            self.assertIn("pdfmd/tex/pkga.sty", files_l)
            self.assertIn("pdfmd/tex/pkga-pdfmd.yaml", files_l)
            self.assertNotIn("pdfmd/tex/pkgb.sty", files_l)
            self.assertEqual(data_l["pdfmd"]["packages"], ["pkga"])

        # Round-trip TEXINPUTS puts pdfmd/tex/ AFTER project folder with trailing pathsep
        found, mf = route.opened(out_list, type("A", (), {"mdz_lenient": False, "entry": None})())
        scratch = self.root / "rt_tex"
        layout = route.unpack_build_layout(found, mf, scratch)
        try:
            self.assertFalse((layout.project_dir / "pdfmd").exists())
            self.assertTrue((layout.tex_dir / "pkga.sty").is_file())
            texinputs = route.texinputs_with_dir("", layout.tex_dir)
            parts = texinputs.split(os.pathsep)
            self.assertEqual(parts[0], ".")
            self.assertIn(str(layout.tex_dir), parts[1:])
            self.assertTrue(texinputs.endswith(os.pathsep))
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        self.assertTrue(pkg_a_yaml.is_file())

    def test_bundle_reach_lifts_sibling_folders_only_referenced(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        parent = self.work / "course"
        proj = parent / "report"
        self.write(parent / "schemes" / "used.tex", "\\draw (0,0) -- (1,1);\n")
        self.write(parent / "schemes" / "unused.tex", "should not be included\n")
        self.write(parent / "other" / "secret.txt", "should not be included\n")
        doc = self.write(proj / "report.md", "# Report\n\n\\input{../schemes/used.tex}\n")
        out = self.work / "lifted.mdz"
        writer.write_mdz(doc, out)

        data, files, _ = self.read_archive(out)
        self.assertEqual(data["pdfmd"]["rootPrefix"], "report")
        self.assertEqual(data["entryPoint"], "report/report.md")
        self.assertEqual(data["pdfmd"]["main"], "report/report.md")
        self.assertIn("report/report.md", files)
        self.assertIn("schemes/used.tex", files)
        self.assertNotIn("schemes/unused.tex", files)
        self.assertNotIn("other/secret.txt", files)

        # Two levels up is still lifted
        deep = parent / "sub" / "lab"
        self.write(parent / "shared" / "fig.png", PNG)
        doc2 = self.write(deep / "lab.md", "# Lab\n\n![f](../../shared/fig.png)\n")
        out2 = self.work / "lifted2.mdz"
        writer.write_mdz(doc2, out2)
        data2, files2, _ = self.read_archive(out2)
        self.assertEqual(data2["pdfmd"]["rootPrefix"], "sub/lab")
        self.assertEqual(data2["entryPoint"], "sub/lab/lab.md")
        self.assertIn("shared/fig.png", files2)

        # Three levels up is NOT lifted
        deeper = parent / "a" / "b" / "lab"
        self.write(parent / "far" / "nope.png", PNG)
        doc3 = self.write(deeper / "lab.md", "# Lab\n\n![f](../../../far/nope.png)\n")
        out3 = self.work / "notlifted.mdz"
        writer.write_mdz(doc3, out3)
        data3, files3, _ = self.read_archive(out3)
        self.assertNotIn("rootPrefix", data3["pdfmd"])
        self.assertEqual(data3["entryPoint"], "lab.md")
        self.assertNotIn("far/nope.png", files3)


class AtomicAndUnpack(WriteBase):
    def test_atomic_write_preserves_existing_on_failure(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        proj = self.work / "atom"
        doc = self.write(proj / "report.md", "# Report\n")
        out = self.work / "report.mdz"
        out.write_bytes(b"original-bytes")

        with mock.patch("pdfmd_mdz.writer.verify_archive", side_effect=container.MdzError("ERR_ZIP_INVALID", "corrupt")):
            with self.assertRaises(container.MdzError):
                writer.write_mdz(doc, out)

        self.assertEqual(out.read_bytes(), b"original-bytes")
        self.assertEqual(list(self.work.glob(".pdfmd-mdz-*.part")), [])

    def test_unpack_skips_sidecar_and_unedited_toc_keeps_edited_and_third_party(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        proj = self.work / "unp"
        doc = self.write(proj / "report.md", "---\ntitle: Unpack Test\npdfmd-options:\n  parts: auto\n---\n")
        self.write(proj / "parts" / "01-a.md", "# A\n")
        self.write(self.cfg / "metadata.yaml", "lang: en\n")
        out = self.work / "unp.mdz"
        writer.write_mdz(doc, out)

        dest = self.work / "unpacked_clean"
        self.run_pdfmd("--unpack", str(out), "-o", str(dest))
        self.assertTrue((dest / "report.md").is_file())
        self.assertTrue((dest / "parts" / "01-a.md").is_file())
        self.assertFalse((dest / "pdfmd").exists())
        self.assertFalse((dest / "index.md").exists())

        # Edited generated TOC IS unpacked
        data, files, _ = self.read_archive(out)
        files["index.md"] = b"# Hand Edited TOC\n"
        edited = self.work / "edited.mdz"
        with zipfile.ZipFile(edited, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        dest2 = self.work / "unpacked_edited"
        self.run_pdfmd("--unpack", str(edited), "-o", str(dest2))
        self.assertEqual((dest2 / "index.md").read_text(encoding="utf-8"), "# Hand Edited TOC\n")
        self.assertFalse((dest2 / "pdfmd").exists())

        # Third-party archive (no `pdfmd` field): --unpack leaves pdfmd/ and index.md untouched
        third = self.work / "third.mdz"
        with zipfile.ZipFile(third, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps({"spec": {"version": "1.2.2"}, "entryPoint": "index.md"}))
            zf.writestr("index.md", "# Third Party\n")
            zf.writestr("pdfmd/notes.txt", "keep me\n")
        dest3 = self.work / "unpacked_third"
        self.run_pdfmd("--unpack", str(third), "-o", str(dest3))
        self.assertTrue((dest3 / "index.md").is_file())
        self.assertEqual((dest3 / "pdfmd" / "notes.txt").read_text(encoding="utf-8"), "keep me\n")
        self.assertTrue(data["pdfmd"]["generated"])


class CliRoundTrip(WriteBase):
    def test_cli_write_with_o_and_to_without_pandoc(self):
        proj = self.work / "cli"
        doc = self.write(proj / "report.md", "---\ntitle: CLI Report\n---\n\nHello.\n")
        out_o = self.work / "out_o.mdz"
        self.run_pdfmd(str(doc), "-o", str(out_o))
        self.assertTrue(out_o.is_file())
        data, files, _ = self.read_archive(out_o)
        self.assertEqual(data["entryPoint"], "report.md")
        self.assertIn("report.md", files)

        out_to = self.work / "report.mdz"
        self.run_pdfmd(str(doc), "--to", "mdz", "-o", str(self.work))
        self.assertTrue(out_to.is_file())
        self.assertEqual(self.read_archive(out_to)[0]["title"], "CLI Report")

    @needs_pandoc(3, 1, 3)
    def test_cli_roundtrip_write_and_build_html(self):
        proj = self.work / "rt"
        self.write(self.cfg / "metadata.yaml", "lang: en\n")
        self.write(proj.parent / ".pdfmd" / "metadata.yaml", "description: Ancestor desc\n")
        self.write(proj / "parts" / "01-one.md", "# One\n\nPart one content.\n")
        self.write(proj / "parts" / "02-two.md", "# Two\n\nPart two content.\n")
        self.write(proj / "pic.png", PNG)
        doc = self.write(
            proj / "report.md",
            "---\ntitle: Roundtrip Title\npdfmd-options:\n  parts: auto\n---\n\n![p](pic.png)\n",
        )
        archive = self.work / "report.mdz"
        self.run_pdfmd(str(doc), "-o", str(archive))

        out_html = self.work / "report.html"
        self.run_pdfmd(str(archive), "--to", "html", "-o", str(out_html))
        html = out_html.read_text(encoding="utf-8")
        self.assertIn("Roundtrip Title", html)
        self.assertIn("Part one content", html)
        self.assertIn("Part two content", html)
        self.assertIn("data:image/png", html)


class ExtendedAttributes(WriteBase):
    TAGS = b"bplist00\xa1\x01TBlue\x08\n\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0f"
    QUARANTINE = b"0081;65000000;Safari;"

    def test_xattr_helpers_unit_erange_empty_eperm_and_non_darwin(self):
        import ctypes
        import errno
        from pdfmd_base import xattr

        class FakeLibc:
            def __init__(self):
                self.list_calls = 0
                self.get_calls = 0
                self.store = {"tag": b"blue", "empty": b"", "locked": b"secret"}
                self.copied = {}

            def listxattr(self, path, buf, size, opts):
                self.list_calls += 1
                data = b"\x00".join(k.encode("utf-8") for k in self.store) + b"\x00"
                if buf is None:
                    return len(data)
                if self.list_calls == 2:
                    ctypes.set_errno(errno.ERANGE)
                    return -1
                if size < len(data):
                    ctypes.set_errno(errno.ERANGE)
                    return -1
                ctypes.memmove(buf, data, len(data))
                return len(data)

            def getxattr(self, path, name, buf, size, pos, opts):
                self.get_calls += 1
                val = self.store.get(name.decode("utf-8"))
                if val is None:
                    ctypes.set_errno(errno.ENOATTR if hasattr(errno, "ENOATTR") else errno.ENOENT)
                    return -1
                if buf is None:
                    return len(val)
                if size < len(val):
                    ctypes.set_errno(errno.ERANGE)
                    return -1
                if val:
                    ctypes.memmove(buf, val, len(val))
                return len(val)

            def setxattr(self, path, name, val, size, pos, opts):
                key = name.decode("utf-8")
                if key == "locked":
                    ctypes.set_errno(errno.EPERM)
                    return -1
                self.copied[key] = bytes(val[:size]) if size else b""
                return 0

        fake = FakeLibc()
        src = self.work / "src.mdz"
        dst = self.work / "dst.mdz"
        src.write_bytes(b"a")
        dst.write_bytes(b"b")
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(xattr, "_libc", return_value=fake):
            # Trigger ERANGE retry where size grows on second sizing call
            names = xattr.list_xattrs(src)
            self.assertEqual(names, ("tag", "empty", "locked"))
            self.assertEqual(xattr.get_xattr(src, "empty"), b"")
            self.assertIsNone(xattr.get_xattr(src, "missing"))
            xattr.copy_xattrs(src, dst)
            self.assertEqual(fake.copied, {"tag": b"blue", "empty": b""})
            with self.assertRaises(OSError):
                xattr.copy_xattrs(src, dst, names=("locked",), strict=True)

        with mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(xattr.list_xattrs(src), ())
            self.assertIsNone(xattr.get_xattr(src, "tag"))
            xattr.set_xattr(dst, "tag", b"x")
            xattr.copy_xattrs(src, dst)

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended attributes")
    def test_write_mdz_preserves_extended_attributes_on_macos(self):
        from pdfmd_base import xattr
        from pdfmd_mdz import writer

        proj = self.work / "xattr-proj"
        doc = self.write(proj / "report.md", "# One\n\nText.\n")
        out = self.work / "tagged.mdz"
        # First write to a brand-new path succeeds cleanly
        writer.write_mdz(doc, out)
        xattr.set_xattr(out, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(out, "com.apple.quarantine", self.QUARANTINE)
        xattr.set_xattr(out, "com.example.empty", b"")

        # Overwriting preserves extended attributes including empty values
        self.write(proj / "report.md", "# Two\n\nUpdated.\n")
        writer.write_mdz(doc, out)
        self.assertEqual(xattr.get_xattr(out, "com.apple.metadata:_kMDItemUserTags"), self.TAGS)
        self.assertEqual(xattr.get_xattr(out, "com.apple.quarantine"), self.QUARANTINE)
        self.assertEqual(xattr.get_xattr(out, "com.example.empty"), b"")

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended attributes")
    def test_write_mdz_tolerates_single_xattr_failure(self):
        from pdfmd_base import xattr
        from pdfmd_mdz import writer

        proj = self.work / "xattr-err"
        doc = self.write(proj / "report.md", "# One\n")
        out = self.work / "err.mdz"
        writer.write_mdz(doc, out)
        xattr.set_xattr(out, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(out, "com.example.locked", b"nope")

        real_set = xattr.set_xattr

        def flaky_set(path, name, value):
            if name == "com.example.locked":
                raise OSError(1, "Operation not permitted", str(path))
            return real_set(path, name, value)

        with mock.patch.object(xattr, "set_xattr", side_effect=flaky_set):
            writer.write_mdz(doc, out)
        self.assertEqual(xattr.get_xattr(out, "com.apple.metadata:_kMDItemUserTags"), self.TAGS)


class NarrowedErrorHandlers(WriteBase):
    def test_real_bad_inputs_and_full_disk_keep_exact_behaviour(self):
        import argparse
        import errno
        import io
        import zipfile
        from contextlib import redirect_stderr, redirect_stdout
        from pdfmd_mdz import writer

        # Cut-off existing ZIP at the destination, broken YAML, and non-UTF-8 auxiliary files.
        proj = self.work / "bad-inputs"
        doc = self.write(proj / "report.md", "---\ntitle: [\n---\n\nBody.\n")
        self.write(proj / "metadata.yaml", b"\xff\xfeinvalid utf-8:\n  : [\n")
        self.write(proj / "preamble.tex", b"\xff\xfe\\usepackage{foo}\n")
        out = self.work / "cutoff.mdz"
        out.write_bytes(b"PK\x03\x04truncated-zip")
        writer.write_mdz(doc, out)
        self.assertTrue(zipfile.is_zipfile(out))

        # File without read permission is skipped without aborting the archive.
        locked = self.write(proj / "secret.txt", "locked")
        locked.chmod(0o000)
        self.addCleanup(locked.chmod, 0o644)
        if not os.access(locked, os.R_OK):
            out_locked = self.work / "locked.mdz"
            writer.write_mdz(doc, out_locked)
            with zipfile.ZipFile(out_locked) as zf:
                self.assertNotIn("secret.txt", zf.namelist())

        # Full disk on write cleans up the temp file, keeps any earlier archive, and returns exit 1.
        existing = self.work / "full.mdz"
        writer.write_mdz(doc, existing)
        before = existing.read_bytes()
        args = argparse.Namespace(path=[str(doc)], batch=False, report=False, out=existing,
                                  no_auto=None, metadata_file=None, pandoc_options=[])
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(zipfile.ZipFile, "writestr",
                               side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            rc = writer.write_command(args)
        self.assertEqual(rc, 1)
        self.assertIn("could not write .mdz", stderr.getvalue())
        self.assertIn("No space left on device", stderr.getvalue())
        self.assertEqual(existing.read_bytes(), before)
        self.assertEqual(list(self.work.glob(".pdfmd-mdz-*.part")), [])

    def test_a_kit_with_a_wrong_value_is_named_and_the_old_archive_stays(self):
        project = self.work / "bad-kit"
        self.write(project / "report.md", "---\npdfmd-options: {kit: ./k}\n---\n\nBody.\n")
        out = project / "out.mdz"
        env = {**os.environ, "PDFMD_CONFIG": "", "PDFMD_NO_PROMPT": "1"}
        for value in ("!!timestamp foo", '!!int ""', "!!bool foo"):
            self.write(project / "k" / "k.kit", f"kit-format: 1\nname: k\nx: {value}\n")
            for command in (["-o", "out.mdz"], ["--share", "out.mdz", "--share-whole"], ["--share-list"]):
                with self.subTest(value=value, command=command):
                    out.write_bytes(b"the old one")
                    done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "report.md", *command], cwd=project, env=env,
                                          capture_output=True, text=True, encoding="utf-8")
                    said = done.stdout + done.stderr
                    self.assertEqual(done.returncode, 1, said)
                    self.assertNotIn("Traceback", said)
                    self.assertIn("k.kit: not valid YAML (a value does not fit its tag)", said)
                    self.assertEqual(out.read_bytes(), b"the old one")
                    self.assertEqual(sorted(path.name for path in project.iterdir()), ["k", "out.mdz", "report.md"])

    def test_listed_errors_for_all_twelve_handlers_keep_fallback_behaviour(self):
        import argparse
        import io
        import subprocess
        from contextlib import redirect_stderr, redirect_stdout
        from pdfmd_base import core
        from pdfmd_engines import tools as engine_tools
        from pdfmd_mdz import writer

        proj = self.work / "listed-proj"
        doc = self.write(proj / "report.md", "---\ntitle: Listed\n---\n\nBody.\n")
        global_meta = self.work / "global-metadata.yaml"
        global_meta.write_text("author: Global\n", encoding="utf-8")

        # Handlers 1 & 2: _collect_external_used (pandoc_user_data_dir, metadata_cwd)
        for err in (ImportError("no engines"), OSError("probe failed"), subprocess.SubprocessError("timeout")):
            with mock.patch.object(engine_tools, "pandoc_user_data_dir", side_effect=err):
                block, used, meta = writer._collect_external_used(doc, proj, [], (), {})
                self.assertEqual((block, used, meta), ({}, {}, {}))
        for err in (OSError("cwd gone"), RuntimeError("no home"), ValueError("bad path")):
            with mock.patch.object(core, "metadata_cwd", side_effect=err):
                block, used, meta = writer._collect_external_used(doc, proj, [], (), {})
                self.assertEqual((block, used, meta), ({}, {}, {}))

        # Handlers 3 & 4: _collect_above (chosen_global_metadata -> global_metadata_file -> None)
        for err in (OSError("cannot read"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"),
                    RuntimeError("no home"), ValueError("bad value")):
            def fake_deferred_fallback(_pkg, name, exc=err):
                if name == "chosen_global_metadata":
                    def fail(*_a, **_k):
                        raise exc
                    return fail
                return lambda: global_meta

            with mock.patch.object(core, "deferred", side_effect=fake_deferred_fallback):
                above = writer._collect_above(proj, doc, [])
                self.assertEqual(above.get("pdfmd/above/global.yaml"), b"author: Global\n")

        for err in (ImportError("no metadata"), OSError("cannot stat"), RuntimeError("no home")):
            def fake_deferred_both_fail(_pkg, _name, exc=err):
                def fail(*_a, **_k):
                    raise exc
                return fail

            with mock.patch.object(core, "deferred", side_effect=fake_deferred_both_fail):
                above = writer._collect_above(proj, doc, [])
                self.assertNotIn("pdfmd/above/global.yaml", above)

        # Handlers 5 & 6: _collect_tex_packages and _find_sibling_files (document_preambles)
        with mock.patch("pdfmd_attach.bundle_package_names", return_value=(True, [])), \
                mock.patch.object(core, "document_preambles", side_effect=OSError("unreadable dir")):
            entries, pkgs = writer._collect_tex_packages(doc, [], proj, [], None, (), {})
            self.assertEqual((entries, pkgs), ({}, []))

        with mock.patch.object(core, "document_preambles",
                               side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")):
            siblings, up = writer._find_sibling_files(doc, [], proj, self.work / "out.mdz", [], None, ())
            self.assertEqual((siblings, up), ([], 0))

        # Handlers 7, 8, 9, 10: write_mdz (effective_no_auto, scaffold_metadata_files, plan_scaffold, active_kits)
        out = self.work / "fallbacks.mdz"
        with mock.patch.object(core, "effective_no_auto",
                               side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")), \
                mock.patch.object(core, "scaffold_metadata_files", side_effect=OSError("cannot read dir")), \
                mock.patch.object(core, "plan_scaffold", side_effect=RuntimeError("symlink loop")), \
                mock.patch.object(core, "active_kits", side_effect=OSError("kit unreadable")):
            written = writer.write_mdz(doc, out)
            self.assertEqual(written, out)

        # Handlers 11 & 12: write_command (effective_no_auto, scaffold_metadata_files)
        out_cli = self.work / "cli-fallbacks.mdz"
        args = argparse.Namespace(path=[str(doc)], batch=False, report=False, out=out_cli,
                                  no_auto=["lua"], metadata_file=["missing.yaml"], pandoc_options=[])
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(core, "effective_no_auto", side_effect=OSError("cannot read")), \
                mock.patch.object(core, "scaffold_metadata_files",
                                  side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            rc = writer.write_command(args)
        self.assertEqual(rc, 0, stderr.getvalue())
        self.assertIn("OK", stdout.getvalue())
        self.assertTrue(out_cli.is_file())

    def test_programming_errors_propagate_from_all_twelve_narrowed_handlers(self):
        import argparse
        from pdfmd_base import core
        from pdfmd_engines import tools as engine_tools
        from pdfmd_mdz import writer

        proj = self.work / "bug-proj"
        doc = self.write(proj / "report.md", "---\ntitle: Bug\n---\n\nBody.\n")
        bug = TypeError("unexpected programming bug")

        # 1. _collect_external_used: pandoc_user_data_dir
        with self.subTest("writer:pandoc_user_data_dir"), \
                mock.patch.object(engine_tools, "pandoc_user_data_dir", side_effect=bug), \
                self.assertRaises(TypeError):
            writer._collect_external_used(doc, proj, [], (), {})

        # 2. _collect_external_used: metadata_cwd
        with self.subTest("writer:metadata_cwd"), \
                mock.patch.object(core, "metadata_cwd", side_effect=bug), \
                self.assertRaises(TypeError):
            writer._collect_external_used(doc, proj, [], (), {})

        # 3. _collect_above: chosen_global_metadata
        with self.subTest("writer:chosen_global_metadata"), \
                mock.patch.object(core, "deferred", side_effect=lambda _p, _n: (_ for _ in ()).throw(bug)), \
                self.assertRaises(TypeError):
            writer._collect_above(proj, doc, [])

        # 4. _collect_above: global_metadata_file
        def chosen_oserror_global_bug(_pkg, name):
            if name == "chosen_global_metadata":
                def fail(*_a, **_k):
                    raise OSError("cannot read")
                return fail
            def fail_bug(*_a, **_k):
                raise bug
            return fail_bug

        with self.subTest("writer:global_metadata_file"), \
                mock.patch.object(core, "deferred", side_effect=chosen_oserror_global_bug), \
                self.assertRaises(TypeError):
            writer._collect_above(proj, doc, [])

        # 5. _collect_tex_packages: document_preambles
        with self.subTest("writer:_collect_tex_packages:document_preambles"), \
                mock.patch("pdfmd_attach.bundle_package_names", return_value=(True, [])), \
                mock.patch.object(core, "document_preambles", side_effect=bug), \
                self.assertRaises(TypeError):
            writer._collect_tex_packages(doc, [], proj, [], None, (), {})

        # 6. _find_sibling_files: document_preambles
        with self.subTest("writer:_find_sibling_files:document_preambles"), \
                mock.patch.object(core, "document_preambles", side_effect=bug), \
                self.assertRaises(TypeError):
            writer._find_sibling_files(doc, [], proj, self.work / "out.mdz", [], None, ())

        # 7. write_mdz: effective_no_auto
        with self.subTest("writer:write_mdz:effective_no_auto"), \
                mock.patch.object(core, "effective_no_auto", side_effect=bug), \
                self.assertRaises(TypeError):
            writer.write_mdz(doc, self.work / "b7.mdz")

        # 8. write_mdz: scaffold_metadata_files
        with self.subTest("writer:write_mdz:scaffold_metadata_files"), \
                mock.patch.object(core, "scaffold_metadata_files", side_effect=bug), \
                self.assertRaises(TypeError):
            writer.write_mdz(doc, self.work / "b8.mdz", no_auto=[])

        # 9. write_mdz: plan_scaffold
        with self.subTest("writer:write_mdz:plan_scaffold"), \
                mock.patch.object(core, "plan_scaffold", side_effect=bug), \
                self.assertRaises(TypeError):
            writer.write_mdz(doc, self.work / "b9.mdz", no_auto=[], metadata_files=[])

        # 10. write_mdz: active_kits
        with self.subTest("writer:write_mdz:active_kits"), \
                mock.patch.object(core, "active_kits", side_effect=bug), \
                self.assertRaises(TypeError):
            writer.write_mdz(doc, self.work / "b10.mdz", no_auto=[], metadata_files=[], parts=[])

        # 11. write_command: effective_no_auto
        args11 = argparse.Namespace(path=[str(doc)], batch=False, report=False, out=self.work / "b11.mdz",
                                    no_auto=None, metadata_file=None, pandoc_options=[])
        with self.subTest("writer:write_command:effective_no_auto"), \
                mock.patch.object(core, "effective_no_auto", side_effect=bug), \
                self.assertRaises(TypeError):
            writer.write_command(args11)

        # 12. write_command: scaffold_metadata_files
        args12 = argparse.Namespace(path=[str(doc)], batch=False, report=False, out=self.work / "b12.mdz",
                                    no_auto=[], metadata_file=["m.yaml"], pandoc_options=[])
        with self.subTest("writer:write_command:scaffold_metadata_files"), \
                mock.patch.object(core, "scaffold_metadata_files", side_effect=bug), \
                self.assertRaises(TypeError):
            writer.write_command(args12)


if __name__ == "__main__":
    unittest.main()
