"""`.mdz` save for sharing and isolated build check (docs/design/mdz.md, step 3b)."""

from __future__ import annotations

import base64
import json
import os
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
from pdfmd_yaml_support import yaml  # noqa: E402

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _minimal_pdf(text: str, pages: int = 1) -> bytes:
    """Tiny valid PDF with extractable ASCII text and ``pages`` pages."""
    objects: list[bytes] = []
    kids: list[int] = []
    page_entries: list[tuple[int, int]] = []
    # 1: Catalog, 2: Pages, 3: Font
    next_id = 4
    for idx in range(pages):
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        kids.append(page_id)
        page_entries.append((page_id, content_id))
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    kids_ref = " ".join(f"{k} 0 R" for k in kids)
    objects.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids_ref}] /Count {pages} >>\nendobj\n".encode("ascii"))
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
    for idx, (page_id, content_id) in enumerate(page_entries):
        label = f"{safe} p{idx + 1}" if pages > 1 else safe
        stream = f"BT /F1 12 Tf 72 720 Td ({label}) Tj ET\n".encode("latin-1", "replace")
        objects.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>\nendobj\n".encode("ascii")
        )
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"endstream\nendobj\n"
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


class ShareBase(unittest.TestCase):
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
            path.write_text(content, encoding="utf-8")
        return path

    def run_pdfmd(self, *args, cwd: Path | None = None, env: dict | None = None, status: int = 0) -> subprocess.CompletedProcess:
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
        return done

    def read_archive(self, path: Path) -> tuple[dict, dict[str, bytes]]:
        with zipfile.ZipFile(path, "r") as zf:
            files = {name: zf.read(name) for name in zf.namelist() if not name.endswith("/")}
        data = json.loads(files["manifest.json"].decode("utf-8"))
        return data, files

    def set_env_isolated(self):
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        pdfmd.load_config.cache_clear()
        pdfmd.folder_walk.cache_clear()
        self.addCleanup(pdfmd.load_config.cache_clear)
        self.addCleanup(pdfmd.folder_walk.cache_clear)
        prev_read = pdfmd.BUILD.get("read")
        pdfmd.BUILD["read"] = None
        self.addCleanup(pdfmd.BUILD.__setitem__, "read", prev_read)


class ShareDefaultsAndExcludes(ShareBase):
    def test_pdfmds_own_working_files_are_not_shared(self):
        from pdfmd_mdz import share

        proj = self.work / "proj"
        for name in ("report.md", ".draft.md", ".pdfmd-live-a1b2-report.md", ".report.md.4711.tmp", ".pdfmd-uncropped-x1/report.pdf"):
            self.write(proj / name, "text\n")
        files, folders = share._collect_project_files(proj, None)
        self.assertEqual((sorted(name for name, _path, _size in files), list(folders)), ([".draft.md", "report.md"], []))

    def test_default_exclude_patterns_and_config_override(self):
        from pdfmd_mdz import share

        for pattern in (
            ".backups", "*.hst", "*.bak", ".claude", ".gemini", ".cursor",
            ".codex", ".windsurf", ".aider", ".aider*", "CLAUDE.md", "GEMINI.md", "AGENTS.md",
        ):
            self.assertIn(pattern, share.DEFAULT_SHARE_EXCLUDE)

        self.set_env_isolated()
        proj = self.work / "proj"
        doc = self.write(proj / "report.md", "# Report\n\nBody.\n")
        self.write(proj / ".backups" / "report.hst", "build 1\n")
        self.write(proj / ".backups" / "report.20260101.bak", "old\n")
        self.write(proj / "notes.bak", "bak\n")
        self.write(proj / "extra.hst", "hst\n")
        self.write(proj / ".claude" / "settings.json", "{}\n")
        self.write(proj / ".gemini" / "notes.md", "x\n")
        self.write(proj / ".cursor" / "rules", "x\n")
        self.write(proj / ".codex" / "cfg", "x\n")
        self.write(proj / ".windsurf" / "cfg", "x\n")
        self.write(proj / ".aider" / "cfg", "x\n")
        self.write(proj / ".aider.conf.yml", "x\n")
        self.write(proj / "CLAUDE.md", "instructions\n")
        self.write(proj / "GEMINI.md", "instructions\n")
        self.write(proj / "AGENTS.md", "instructions\n")
        self.write(proj / "data" / "measurements.csv", "a,b\n1,2\n")

        plan = share.plan_share(doc)
        rows = {row.name: row for row in plan.rows}
        self.assertEqual(rows["history"].choice, "out")
        self.assertEqual(rows["backups"].choice, "out")
        self.assertEqual(rows["data"].choice, "in")
        self.assertEqual(rows[".claude"].choice, "out")
        self.assertEqual(rows[".gemini"].choice, "out")
        self.assertEqual(rows["newest-pdf"].default, "in")
        self.assertEqual(rows["pictures"].default, "all")
        self.assertEqual(rows["parts"].default, "as-is")

        out = self.work / "shared.mdz"
        share.write_shared_mdz(doc, out, plan=plan, check_build=False)
        _, files = self.read_archive(out)
        self.assertIn("report.md", files)
        self.assertIn("data/measurements.csv", files)
        for excluded in (
            ".backups/report.hst", ".backups/report.20260101.bak", "notes.bak", "extra.hst",
            ".claude/settings.json", ".gemini/notes.md", ".cursor/rules", ".codex/cfg",
            ".windsurf/cfg", ".aider/cfg", ".aider.conf.yml",
            "CLAUDE.md", "GEMINI.md", "AGENTS.md",
        ):
            self.assertNotIn(excluded, files, excluded)

        # Config override: options.mdz-share-exclude adds a custom folder
        self.write(proj / "scratch" / "temp.txt", "skip me\n")
        self.write(
            self.cfg / "config.yaml",
            "options:\n"
            "  " + "mdz-share-exclude: [.backups, '*.hst', '*.bak', scratch]\n",
        )
        pdfmd.load_config.cache_clear()
        plan2 = share.plan_share(doc)
        rows2 = {row.name: row for row in plan2.rows}
        self.assertEqual(rows2["scratch"].choice, "out")
        self.assertEqual(rows2[".claude"].choice, "in")

    def test_pictures_all_used_none_and_opened_files_union(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "pics"
        doc = self.write(proj / "report.md", "# Report\n\n![one](figs/text_used.png)\n")
        self.write(proj / "figs" / "text_used.png", PNG + b"1" * 10)
        self.write(proj / "figs" / "macro_used.png", PNG + b"2" * 20)
        self.write(proj / "figs" / "unused.png", PNG + b"3" * 30)

        # Without core.BUILD["read"], pictures=used falls back to text-referenced with a note
        plan_no_read = share.plan_share(doc, share_with=["pictures=used"])
        pic_row = next(r for r in plan_no_read.rows if r.name == "pictures")
        self.assertEqual(pic_row.choice, "used")
        self.assertTrue(pic_row.note)
        out1 = self.work / "pics_text.mdz"
        share.write_shared_mdz(doc, out1, plan=plan_no_read, check_build=False)
        _, files1 = self.read_archive(out1)
        self.assertIn("figs/text_used.png", files1)
        self.assertNotIn("figs/macro_used.png", files1)
        self.assertNotIn("figs/unused.png", files1)

        # With core.BUILD["read"], union includes macro_used.png too
        pdfmd.BUILD["read"] = [(str(proj), "figs/macro_used.png")]
        plan_read = share.plan_share(doc, share_with=["pictures=used"])
        pic_row2 = next(r for r in plan_read.rows if r.name == "pictures")
        self.assertEqual(pic_row2.size_bytes, (len(PNG) + 10) + (len(PNG) + 20))
        out2 = self.work / "pics_union.mdz"
        share.write_shared_mdz(doc, out2, plan=plan_read, check_build=False)
        _, files2 = self.read_archive(out2)
        self.assertIn("figs/text_used.png", files2)
        self.assertIn("figs/macro_used.png", files2)
        self.assertNotIn("figs/unused.png", files2)

        # pictures=none drops all pictures and warns about used excluded ones
        plan_none = share.plan_share(doc, share_with=["pictures=none"])
        pic_row3 = next(r for r in plan_none.rows if r.name == "pictures")
        self.assertEqual(pic_row3.size_bytes, 0)
        self.assertTrue(any("text_used.png" in p for p in plan_none.excluded_used))
        self.assertTrue(any("macro_used.png" in p for p in plan_none.excluded_used))
        out3 = self.work / "pics_none.mdz"
        share.write_shared_mdz(doc, out3, plan=plan_none, check_build=False)
        _, files3 = self.read_archive(out3)
        self.assertNotIn("figs/text_used.png", files3)
        self.assertNotIn("figs/macro_used.png", files3)
        self.assertNotIn("figs/unused.png", files3)

    def test_outside_packages_licence_newest_pdf_and_comments(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        parent = self.work / "course"
        proj = parent / "lab"
        self.write(parent / "schemes" / "used.tex", "\\draw (0,0) -- (1,1);\n")
        ext_bib = self.write(self.root / "bib" / "refs.bib", "@article{k, title={T}, author={A}, year={2025}}\n")
        doc = self.write(
            proj / "report.md",
            f"---\ntitle: Lab\nbibliography: {ext_bib}\n"
            "pdfmd-options:\n  bundle-packages: [mypkg]\n---\n\n"
            "# Lab\n\n<!-- private note -->\n\n\\input{../schemes/used.tex}\n\nSee [@k].\n",
        )
        self.write(proj / "preamble.tex", "\\usepackage{mypkg}\n\\usepackage{otherpkg}\n")
        self.write(proj / "report.pdf", _minimal_pdf("Lab"))

        tree = self.root / "texmf"
        mypkg = self.write(
            tree / "mypkg.sty",
            "% mypkg.sty\n% License: LPPL 1.3c\n\\ProvidesPackage{mypkg}[2026/01/01]\n",
        )
        otherpkg = self.write(
            tree / "otherpkg.sty",
            "% otherpkg.sty\n% MIT License\n\\ProvidesPackage{otherpkg}[2026/01/01]\n",
        )

        def fake_find(name: str):
            return {"mypkg.sty": mypkg, "otherpkg.sty": otherpkg}.get(name)

        with mock.patch("pdfmd_attach.find_in_tex_tree", side_effect=fake_find):
            plan = share.plan_share(doc)
            rows = {r.name: r for r in plan.rows}
            self.assertEqual(rows["outside:schemes/used.tex"].choice, "in")
            self.assertEqual(rows["outside:refs.bib"].choice, "in")
            self.assertEqual(rows["package:mypkg"].choice, "in")
            self.assertIn("LPPL 1.3c", rows["package:mypkg"].licence)
            self.assertIn("licence", rows["package:mypkg"].note.lower())
            self.assertEqual(rows["package:otherpkg"].choice, "out")
            self.assertIn("MIT License", rows["package:otherpkg"].licence)
            self.assertEqual(rows["newest-pdf"].choice, "in")
            # Default comments matches --attach-source (kept unless strip-comments is active)
            self.assertEqual(rows["comments"].choice, "in")

            # Toggle outside, package, newest-pdf, comments
            plan_off = share.plan_share(
                doc,
                share_without=["outside:schemes/used.tex", "newest-pdf", "comments"],
                share_with=["package:otherpkg"],
            )
            out = self.work / "toggled.mdz"
            share.write_shared_mdz(doc, out, plan=plan_off, check_build=False)
            _, files = self.read_archive(out)
            self.assertNotIn("schemes/used.tex", files)
            self.assertNotIn("report.pdf", files)
            self.assertIn("pdfmd/tex/mypkg.sty", files)
            self.assertIn("pdfmd/tex/otherpkg.sty", files)
            self.assertNotIn("<!-- private note -->", files["report.md"].decode("utf-8"))
            self.assertTrue(any("used.tex" in p for p in plan_off.excluded_used))

        # strip-comments active makes comments default to "out"
        doc_strip = self.write(
            proj / "stripped.md",
            "---\npdfmd-options:\n  strip-comments: true\n---\n\n# S\n\n<!-- hidden -->\n\nVisible.\n",
        )
        plan_strip = share.plan_share(doc_strip)
        c_row = next(r for r in plan_strip.rows if r.name == "comments")
        self.assertEqual(c_row.default, "out")
        self.assertEqual(c_row.choice, "out")
        out_s = self.work / "stripped.mdz"
        share.write_shared_mdz(doc_strip, out_s, plan=plan_strip, check_build=False)
        _, files_s = self.read_archive(out_s)
        self.assertNotIn("<!-- hidden -->", files_s["stripped.md"].decode("utf-8"))
        self.assertIn("Visible.", files_s["stripped.md"].decode("utf-8"))

    def test_parts_joined_removes_parts_and_toc(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "joined"
        doc = self.write(proj / "report.md", "---\ntitle: Joined Book\npdfmd-options:\n  parts: auto\n---\n\n")
        self.write(proj / "parts" / "01-intro.md", "---\ntitle: One\n---\n\n# Intro\n\nAlpha.\n")
        self.write(proj / "parts" / "02-end.md", "# End\n\nBeta.\n")

        plan = share.plan_share(doc, share_with=["parts=joined"])
        names = [r.name for r in plan.rows]
        self.assertEqual(len(names), len(set(names)), f"duplicate row names: {names}")
        self.assertEqual(next(r for r in plan.rows if r.name == "parts").choice, "joined")
        out = self.work / "joined.mdz"
        share.write_shared_mdz(doc, out, plan=plan, check_build=False)
        data, files = self.read_archive(out)
        self.assertEqual(data["entryPoint"], "report.md")
        self.assertNotIn("index.md", files)
        self.assertNotIn("parts/01-intro.md", files)
        self.assertNotIn("parts/02-end.md", files)
        main_text = files["report.md"].decode("utf-8")
        self.assertIn("Alpha.", main_text)
        self.assertIn("Beta.", main_text)

    def test_history_and_backups_can_be_included_and_file_overrides_work(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "hb"
        doc = self.write(proj / "report.md", "# R\n")
        self.write(proj / ".backups" / "report.hst", "hst\n")
        self.write(proj / ".backups" / "report.bak", "bak\n")
        self.write(proj / "data" / "keep.csv", "1\n")
        self.write(proj / "data" / "drop.csv", "2\n")

        plan = share.plan_share(doc, share_with=["history"], share_without=["data/drop.csv"])
        out = self.work / "hb.mdz"
        share.write_shared_mdz(doc, out, plan=plan, check_build=False)
        _, files = self.read_archive(out)
        self.assertIn(".backups/report.hst", files)
        self.assertNotIn(".backups/report.bak", files)
        self.assertIn("data/keep.csv", files)
        self.assertNotIn("data/drop.csv", files)

        plan_b = share.plan_share(doc, share_with=["backups"])
        out_b = self.work / "b.mdz"
        share.write_shared_mdz(doc, out_b, plan=plan_b, check_build=False)
        _, files_b = self.read_archive(out_b)
        self.assertNotIn(".backups/report.hst", files_b)
        self.assertIn(".backups/report.bak", files_b)

    def test_delta_persistence_and_privacy_strip(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "persist"
        doc = self.write(proj / "report.md", "# R\n")
        self.write(proj / "photos" / "a.png", PNG)
        self.write(proj / ".pdfmd" / "config.yaml", "options:\n  table-style: rules\n")

        # Keep only deltas; preserve unrelated keys
        plan = share.plan_share(doc, share_without=["photos"], share_with=["history"])
        share.save_share_deltas(proj, plan)
        saved = yaml.safe_load((proj / ".pdfmd" / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(saved["options"], {"table-style": "rules"})
        self.assertEqual(saved["share"], {"folders": {"photos": "out"}, "history": "in"})

        # Next run loads persisted deltas; a new folder follows default "in"; stale name ignored
        self.write(proj / "newdir" / "ok.txt", "hi\n")
        saved["share"]["folders"]["gone_folder"] = "out"
        (proj / ".pdfmd" / "config.yaml").write_text(yaml.safe_dump(saved, sort_keys=False), encoding="utf-8")
        pdfmd.folder_walk.cache_clear()
        plan2 = share.plan_share(doc)
        rows2 = {r.name: r for r in plan2.rows}
        self.assertEqual(rows2["photos"].choice, "out")
        self.assertEqual(rows2["history"].choice, "in")
        self.assertEqual(rows2["newdir"].choice, "in")
        self.assertNotIn("gone_folder", rows2)

        # Shared archive MUST strip `share:` from `.pdfmd/config.yaml`
        out = self.work / "privacy.mdz"
        share.write_shared_mdz(doc, out, plan=plan2, check_build=False)
        _, files = self.read_archive(out)
        archived_cfg = yaml.safe_load(files[".pdfmd/config.yaml"].decode("utf-8"))
        self.assertNotIn("share", archived_cfg)
        self.assertEqual(archived_cfg["options"], {"table-style": "rules"})

        # If `share:` was the ONLY key in `.pdfmd/config.yaml`, omit the file completely
        proj_only = self.work / "only_share"
        doc_only = self.write(proj_only / "report.md", "# R\n")
        self.write(proj_only / "photos" / "a.png", PNG)
        plan_only = share.plan_share(doc_only, share_without=["photos"])
        share.save_share_deltas(proj_only, plan_only)
        self.assertTrue((proj_only / ".pdfmd" / "config.yaml").is_file())
        pdfmd.folder_walk.cache_clear()
        out_only = self.work / "only_share.mdz"
        share.write_shared_mdz(doc_only, out_only, plan=share.plan_share(doc_only), check_build=False)
        _, files_only = self.read_archive(out_only)
        self.assertNotIn(".pdfmd/config.yaml", files_only)

        # Resetting choices back to defaults removes `share:` key
        plan_reset = share.plan_share(doc, share_with=["photos"], share_without=["history"])
        share.save_share_deltas(proj, plan_reset)
        saved_after = yaml.safe_load((proj / ".pdfmd" / "config.yaml").read_text(encoding="utf-8"))
        self.assertNotIn("share", saved_after)


class ShareCliAndCheck(ShareBase):
    def test_cli_share_list_json_and_warnings_write_nothing(self):
        proj = self.work / "cli_list"
        doc = self.write(proj / "report.md", "# R\n\n![u](pics/used.png)\n")
        self.write(proj / "pics" / "used.png", PNG + b"0" * 50)
        done = self.run_pdfmd(str(doc), "--share-list", "--share-without", "pics", "--json")
        payload = json.loads(done.stdout)
        self.assertIn("rows", payload)
        self.assertIn("total_bytes", payload)
        self.assertIn("excluded_used", payload)
        self.assertTrue(any("used.png" in item for item in payload["excluded_used"]))
        self.assertFalse((proj / "report.mdz").exists())

        # --share-list with --share-keep persists deltas and writes no archive
        self.run_pdfmd(str(doc), "--share-list", "--share-without", "pics", "--share-keep")
        cfg = yaml.safe_load((proj / ".pdfmd" / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["share"]["folders"]["pics"], "out")
        self.assertFalse((proj / "report.mdz").exists())

    def test_the_whole_folder_is_what_an_mdz_output_writes(self):
        proj = self.work / "whole"
        doc = self.write(proj / "report.md", "# R\n\n![u](pics/used.png)\n\n<!-- mine -->\n")
        self.write(proj / "pics" / "used.png", PNG + b"0" * 50)
        self.write(proj / "pics" / "other.png", PNG + b"1" * 70)
        self.write(proj / ".backups" / "report_20260101-000000.md", "# old\n")
        self.write(proj / ".claude" / "notes.md", "notes\n")
        self.write(proj / "report.md.bak", "older\n")
        self.write(proj / ".pdfmd" / "config.yaml", "share:\n  pictures: used\n  folders:\n    pics: out\n")
        before = {path.relative_to(proj).as_posix(): path.read_bytes() for path in proj.rglob("*") if path.is_file()}
        plain, whole, used = (self.work / name for name in ("plain.mdz", "whole.mdz", "used.mdz"))
        self.run_pdfmd(str(doc), "-o", str(plain))
        said = self.run_pdfmd(str(doc), "--share", str(whole), "--share-whole")
        def held(path):
            with zipfile.ZipFile(path) as zf:
                return {name: zf.read(name) for name in zf.namelist() if name != "manifest.json"}
        self.assertEqual(held(whole), held(plain))
        self.assertEqual({name: held(whole)[name] for name in before}, before)                     # the remembered choices for others do not count, and stay in the file
        self.assertNotIn("CHECK", said.stdout + said.stderr)                                       # nothing is built
        self.run_pdfmd(str(doc), "--share", str(used), "--share-whole", "--share-with", "pictures=used", "--share-without", "backups")
        self.assertEqual(set(held(whole)) - set(held(used)), {"pics/other.png", ".backups/report_20260101-000000.md", "report.md.bak"})
        self.assertEqual({path.relative_to(proj).as_posix(): path.read_bytes() for path in proj.rglob("*") if path.is_file()}, before)
        rows = {row["name"]: row["choice"] for row in json.loads(self.run_pdfmd(str(doc), "--share-list", "--share-whole", "--json").stdout)["rows"]}
        self.assertEqual((rows["backups"], rows["history"], rows["pictures"], rows[".claude"]), ("in", "in", "all", "in"))
        self.run_pdfmd(str(doc), "--share-whole", status=1)
        self.run_pdfmd(str(doc), "--share", str(used), "--share-whole", "--share-keep", status=1)

    def test_cli_argument_guards(self):
        proj = self.work / "guards"
        doc = self.write(proj / "report.md", "# R\n")
        # Modifier flags without --share or --share-list -> UsageError (exit 1; exit 2 with --json)
        self.run_pdfmd(str(doc), "--share-with", "history", status=1)
        self.run_pdfmd(str(doc), "--share-without", "data", status=1)
        self.run_pdfmd(str(doc), "--share-keep", status=1)
        self.run_pdfmd(str(doc), "--share-with", "history", "--json", status=2)
        # Conflicting --share FILE and -o OTHER -> UsageError (exit 1; exit 2 with --json)
        self.run_pdfmd(str(doc), "--share", str(self.work / "a.mdz"), "-o", str(self.work / "b.mdz"), status=1)
        self.run_pdfmd(str(doc), "--share", str(self.work / "a.mdz"), "-o", str(self.work / "b.mdz"), "--json", status=2)

    def test_cli_argparse_pitfall_share_before_source(self):
        proj = self.work / "pitfall"
        doc = self.write(proj / "report.md", "# R\n")
        done = self.run_pdfmd("--share", str(doc), "--share-list")
        self.assertIn("pictures", done.stdout)
        self.assertIn("total", done.stdout.lower())

    def test_verify_shared_build_matches_and_detects_mismatch_and_isolation(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "check"
        doc = self.write(proj / "report.md", "# Hello\n")
        baseline = self.write(proj / "report.pdf", _minimal_pdf("Hello World"))
        # Ensure baseline is newer than source
        future = time.time() + 10
        os.utime(baseline, (future, future))
        archive = self.work / "check.mdz"
        share.write_shared_mdz(doc, archive, check_build=False)

        seen_envs: list[dict[str, str]] = []

        def make_fake_run(shared_pdf_bytes: bytes, rc: int = 0, stderr: str = ""):
            def fake_run(cmd, env=None, **kwargs):
                seen_envs.append(dict(env or {}))
                # Write output PDF if -o was passed
                if "-o" in cmd:
                    out_path = Path(cmd[cmd.index("-o") + 1])
                    if rc == 0:
                        out_path.write_bytes(shared_pdf_bytes)
                return subprocess.CompletedProcess(cmd, rc, stdout="", stderr=stderr)
            return fake_run

        has_extractor = (pdfmd.pypdf is not None) or bool(__import__("shutil").which("pdftotext"))
        if has_extractor:
            # Matching build -> ok=True and env is strictly isolated
            with mock.patch("subprocess.run", side_effect=make_fake_run(_minimal_pdf("Hello   World"))):
                res_ok = share.verify_shared_build(doc, archive)
            self.assertTrue(res_ok.ok, res_ok.message)
            self.assertEqual(res_ok.pages, 1)

            # Page count mismatch -> ok=False
            with mock.patch("subprocess.run", side_effect=make_fake_run(_minimal_pdf("Hello World", pages=2))):
                res_pages = share.verify_shared_build(doc, archive)
            self.assertFalse(res_pages.ok)
            self.assertIn("page", res_pages.message.lower())

            # Text mismatch -> ok=False
            with mock.patch("subprocess.run", side_effect=make_fake_run(_minimal_pdf("Different text"))):
                res_text = share.verify_shared_build(doc, archive)
            self.assertFalse(res_text.ok)
            self.assertIn("text", res_text.message.lower())
        else:
            # Without pypdf or pdftotext, verify comparison logic using mocked extractor
            with mock.patch("subprocess.run", side_effect=make_fake_run(_minimal_pdf("Hello World"))), \
                 mock.patch.object(share, "_extract_pdf_info", side_effect=[(1, "Hello World"), (1, "Hello World")]):
                res_ok = share.verify_shared_build(doc, archive)
            self.assertTrue(res_ok.ok, res_ok.message)
            self.assertEqual(res_ok.pages, 1)

            with mock.patch("subprocess.run", side_effect=make_fake_run(_minimal_pdf("Hello World", pages=2))), \
                 mock.patch.object(share, "_extract_pdf_info", side_effect=[(1, "Hello World"), (2, "Hello World")]):
                res_pages = share.verify_shared_build(doc, archive)
            self.assertFalse(res_pages.ok)
            self.assertIn("page", res_pages.message.lower())

            with mock.patch("subprocess.run", side_effect=make_fake_run(_minimal_pdf("Different text"))), \
                 mock.patch.object(share, "_extract_pdf_info", side_effect=[(1, "Hello World"), (1, "Different text")]):
                res_text = share.verify_shared_build(doc, archive)
            self.assertFalse(res_text.ok)
            self.assertIn("text", res_text.message.lower())

        self.assertTrue(seen_envs)
        env = seen_envs[0]
        for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "APPDATA", "LOCALAPPDATA",
                    "PDFMD_CONFIG", "PDFMD_KITS_DIR", "TEXMFHOME", "PANDOC_DATA_DIR"):
            self.assertIn(key, env, key)
            self.assertNotEqual(env[key], self.env.get(key), f"{key} was not isolated")
        self.assertEqual(env["PDFMD_NO_PROMPT"], "1")

        # Subprocess build failure -> ok=False
        with mock.patch("subprocess.run", side_effect=make_fake_run(b"", rc=1, stderr="LaTeX Error: missing file")):
            res_fail = share.verify_shared_build(doc, archive)
        self.assertFalse(res_fail.ok)
        self.assertIn("missing file", res_fail.message)

        # Neither pypdf nor pdftotext available -> skipped=True, ok=True
        with mock.patch("subprocess.run", side_effect=make_fake_run(_minimal_pdf("Hello World"))), \
             mock.patch.object(pdfmd, "pypdf", None), \
             mock.patch("shutil.which", return_value=None):
            res_skip = share.verify_shared_build(doc, archive)
        self.assertTrue(res_skip.ok)
        self.assertTrue(res_skip.skipped)


class UnreadableSettings(ShareBase):
    def test_broken_settings_files_are_left_out_with_warning(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        cases = (
            (".pdfmd/config.yaml", b"options:\n  a: [1\n"),
            (".pdfmd/config.yaml", b"- a\n- b\n"),
            (".pdfmd/config.yaml", b"a: \xff\xfe\n"),
            (".pdfmd/config.yaml", b"a: " + b"[" * 3000 + b"]" * 3000 + b"\n"),
            (".pdfmd/metadata.yaml", b"title: [1\n"),
            ("metadata.yaml", b"title: [unclosed\n"),
            ("metadata.yml", b"- not a mapping\n"),
            ("metadata/metadata.yaml", b"bad: \xff\xfe\n"),
        )
        for index, (rel, content) in enumerate(cases):
            with self.subTest(rel=rel, index=index):
                pdfmd.folder_walk.cache_clear()
                proj = self.work / f"broken-{index}"
                doc = self.write(proj / "report.md", "# Report\n\nBody.\n")
                self.write(proj / rel, content)
                with mock.patch.object(share, "emit") as emit_mock:
                    plan = share.plan_share(doc)
                self.assertEqual(emit_mock.call_args_list, [])
                self.assertIn(rel, plan.excluded_project_rels)
                self.assertNotIn(rel, plan.included_project_rels)
                self.assertNotIn(rel, plan.excluded_used)
                self.assertEqual(plan.deltas, {})
                self.assertTrue(any(rel in w for w in plan.warnings), plan.warnings)

                out = self.work / f"broken-{index}.mdz"
                with mock.patch.object(share, "emit") as emit_mock:
                    share.write_shared_mdz(doc, out, plan=plan, check_build=False)
                _, files = self.read_archive(out)
                self.assertNotIn(rel, files)
                self.assertIn("report.md", files)
                emitted = [c.args for c in emit_mock.call_args_list if c.args[1] == "mdz-share-settings-unreadable"]
                self.assertEqual(len(emitted), 1, emit_mock.call_args_list)
                self.assertEqual(emitted[0][0], "warning")
                self.assertIn(str(Path(rel)), emitted[0][2])

    def test_named_metadata_file_that_cannot_be_read_is_left_out(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "named-broken"
        doc = self.write(proj / "report.md", "---\npdfmd-options:\n  yaml: extra.yaml\n---\n\n# Report\n")
        self.write(proj / "extra.yaml", "title: [unclosed\n")
        plan = share.plan_share(doc)
        self.assertIn("extra.yaml", plan.excluded_project_rels)
        self.assertNotIn("extra.yaml", plan.included_project_rels)
        self.assertTrue(any("extra.yaml" in w for w in plan.warnings), plan.warnings)
        out = self.work / "named-broken.mdz"
        with mock.patch.object(share, "emit") as emit_mock:
            share.write_shared_mdz(doc, out, plan=plan, check_build=False)
        _, files = self.read_archive(out)
        self.assertNotIn("extra.yaml", files)
        self.assertIn("mdz-share-settings-unreadable", [c.args[1] for c in emit_mock.call_args_list])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "POSIX non-root chmod test")
    def test_unreadable_permissions_on_settings_file(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "perm-broken"
        doc = self.write(proj / "report.md", "# Report\n")
        meta = self.write(proj / "metadata.yaml", "title: Ok\n")
        meta.chmod(0o000)
        self.addCleanup(lambda: meta.exists() and meta.chmod(0o644))
        plan = share.plan_share(doc)
        self.assertIn("metadata.yaml", plan.excluded_project_rels)
        self.assertNotIn("metadata.yaml", plan.included_project_rels)
        self.assertTrue(any("metadata.yaml" in w for w in plan.warnings), plan.warnings)

    def test_valid_settings_and_non_settings_yaml_stay_included(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "valid-yaml"
        doc = self.write(proj / "report.md", "# Report\n")
        self.write(proj / ".pdfmd" / "config.yaml", "# comment only\n")
        self.write(proj / "metadata.yaml", "---\ntitle: Valid\n---\n")
        self.write(proj / "data" / "items.yaml", "- one\n- two\n")
        self.write(proj / "data" / "broken.yaml", "a: [1\n")
        plan = share.plan_share(doc)
        for rel in (".pdfmd/config.yaml", "metadata.yaml", "data/items.yaml", "data/broken.yaml"):
            self.assertIn(rel, plan.included_project_rels, rel)
        self.assertEqual(plan.warnings, [])

    def test_ancestor_unreadable_config_skipped_beside_valid_metadata(self):
        from pdfmd_mdz import writer

        self.set_env_isolated()
        parent = self.work / "course"
        proj = parent / "lab"
        doc = self.write(proj / "report.md", "# Report\n")
        self.write(parent / ".pdfmd" / "config.yaml", "options:\n  a: [1\n")
        self.write(parent / ".pdfmd" / "metadata.yaml", "author: A\n")
        pdfmd.folder_walk.cache_clear()
        above = writer._collect_above(proj, doc, [])
        self.assertNotIn("pdfmd/above/0/config.yaml", above)
        self.assertIn("pdfmd/above/0/metadata.yaml", above)

    @unittest.skipUnless(__import__("shutil").which("pandoc") and __import__("shutil").which("typst"), "needs Pandoc and Typst")
    def test_cli_share_succeeds_with_broken_metadata_yaml(self):
        proj = self.work / "cli-broken"
        doc = self.write(proj / "report.md", "---\npdf-engine: typst\n---\n\n# Hi\n\nBody.\n")
        self.write(proj / "metadata.yaml", "title: [unclosed\n")
        out = self.work / "cli-broken.mdz"
        done = self.run_pdfmd(str(doc), "--share", str(out), "--json", cwd=proj)
        record = json.loads(done.stdout)
        self.assertIn("mdz-share-settings-unreadable", [item["id"] for item in record["warnings"]])
        self.assertTrue(out.is_file())
        _, files = self.read_archive(out)
        self.assertNotIn("metadata.yaml", files)
        self.assertIn("report.md", files)

    def test_pandoc_readable_tags_and_multi_doc_stay_included(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        cases = (
            ("unknown-tag", "title: !expr X\n"),
            ("second-doc", "title: A\n---\ntitle: B\n"),
            ("fenced-two-docs", "---\ntitle: A\n---\ntitle: B\n"),
            ("anchor-alias", "a: &x 1\nb: *x\n"),
            ("dup-anchor", "a: &x 1\nb: &x 2\nc: *x\n"),
            ("empty-key", ": value\n"),
            ("fenced-trailing", "---\ntitle: A\n...\nsome notes\n"),
        )
        for name, content in cases:
            with self.subTest(name=name):
                proj = self.work / f"pandoc-ok-{name}"
                doc = self.write(proj / "report.md", "# Report\n\nBody.\n")
                self.write(proj / "metadata.yaml", content)
                plan = share.plan_share(doc)
                self.assertIn("metadata.yaml", plan.included_project_rels)
                self.assertNotIn("metadata.yaml", plan.excluded_project_rels)
                self.assertEqual(plan.unreadable_settings, [])
                self.assertEqual(plan.warnings, [])
                out = self.work / f"pandoc-ok-{name}.mdz"
                share.write_shared_mdz(doc, out, plan=plan, check_build=False)
                _, files = self.read_archive(out)
                self.assertIn("metadata.yaml", files)

    def test_duplicate_keys_in_metadata_are_left_out_as_unreadable(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        for name, content in (
            ("top-level", "title: A\ntitle: B\n"),
            ("nested", "a:\n  k: 1\n  k: 2\n"),
            ("second-doc-dup", "title: A\n---\nx: 1\nx: 2\n"),
            ("second-doc-syntax", "title: A\n---\n[unclosed\n"),
            ("tab-indent", "a:\n\tb: 1\n"),
            ("undef-alias", "b: *nope\n"),
        ):
            with self.subTest(name=name):
                proj = self.work / f"pandoc-bad-{name}"
                doc = self.write(proj / "report.md", "# Report\n\nBody.\n")
                self.write(proj / "metadata.yaml", content)
                plan = share.plan_share(doc)
                self.assertIn("metadata.yaml", plan.excluded_project_rels)
                self.assertNotIn("metadata.yaml", plan.included_project_rels)
                self.assertTrue(any(rel == "metadata.yaml" for rel, _ in plan.unreadable_settings))
                self.assertTrue(any("metadata.yaml" in w for w in plan.warnings), plan.warnings)

    def test_share_with_includes_unreadable_metadata_file(self):
        from pdfmd_mdz import share

        self.set_env_isolated()
        proj = self.work / "force-include"
        doc = self.write(proj / "report.md", "# Report\n\nBody.\n")
        self.write(proj / "metadata.yaml", "title: [unclosed\n")
        plan = share.plan_share(doc, share_with=["metadata.yaml"])
        self.assertIn("metadata.yaml", plan.included_project_rels)
        self.assertNotIn("metadata.yaml", plan.excluded_project_rels)
        self.assertEqual(plan.unreadable_settings, [])
        self.assertEqual(plan.warnings, [])
        out = self.work / "force-include.mdz"
        with mock.patch.object(share, "emit") as emit_mock:
            share.write_shared_mdz(doc, out, plan=plan, check_build=False)
        _, files = self.read_archive(out)
        self.assertIn("metadata.yaml", files)
        self.assertNotIn("mdz-share-settings-unreadable", [c.args[1] for c in emit_mock.call_args_list])

    def test_impossible_yaml_dates_stay_text_without_traceback(self):
        import datetime
        from pdfmd_mdz import share
        from pdfmd_yaml_support import safe_load_settings

        self.set_env_isolated()
        loaded = safe_load_settings(pdfmd.yaml, "bad: 2026-13-45\nleap: 2026-02-30\ngood: 2026-12-29\n")
        self.assertEqual(loaded["bad"], "2026-13-45")
        self.assertEqual(loaded["leap"], "2026-02-30")
        self.assertEqual(loaded["good"], datetime.date(2026, 12, 29))

        proj = self.work / "bad-date"
        doc = self.write(proj / "report.md", "---\ndate: 2026-13-45\n---\n\n# Report\n\nBody.\n")
        self.write(proj / "metadata.yaml", "date: 2026-13-45\n")
        self.write(proj / ".pdfmd" / "config.yaml", "options:\n  note-date: 2026-02-30\n")
        pdfmd.folder_walk.cache_clear()
        plan = share.plan_share(doc)
        self.assertIn("metadata.yaml", plan.included_project_rels)
        self.assertIn(".pdfmd/config.yaml", plan.included_project_rels)
        self.assertEqual(plan.unreadable_settings, [])
        self.assertEqual(plan.warnings, [])
        out = self.work / "bad-date.mdz"
        share.write_shared_mdz(doc, out, plan=plan, check_build=False)
        _, files = self.read_archive(out)
        self.assertIn("metadata.yaml", files)
        self.assertIn(".pdfmd/config.yaml", files)

    def test_a_value_that_does_not_fit_its_tag_is_an_error_of_the_file(self):
        from pdfmd_mdz import share
        from pdfmd_yaml_support import safe_load_settings

        self.set_env_isolated()
        for number, value in enumerate(("!!int foo", "!!float foo", "!!timestamp foo", "!!bool foo", "!!binary é")):
            with self.subTest(value=value):
                with self.assertRaises(pdfmd.yaml.YAMLError):
                    safe_load_settings(pdfmd.yaml, f"toc: {value}\n")
                proj = self.work / f"tag-{number}"
                doc = self.write(proj / "report.md", "# Report\n")
                self.write(proj / ".pdfmd" / "config.yaml", f"options:\n  toc: {value}\n")
                pdfmd.folder_walk.cache_clear()
                plan = share.plan_share(doc)
                self.assertEqual([name for name, _ in plan.unreadable_settings], [".pdfmd/config.yaml"])

    def test_an_impossible_date_does_not_stop_the_readers_of_a_build(self):
        from pdfmd_page import fix_typst_margin, frontmatter_margin_geometry_options

        self.set_env_isolated()
        doc = self.write(self.work / "dated" / "report.md", "---\ndate: 2026-13-45\nmargin: 2cm\n---\n\n# Report\n")
        meta = self.write(self.work / "dated" / "metadata.yaml", "date: 2026-13-45\n")
        self.assertEqual(frontmatter_margin_geometry_options(doc, [], [meta]), ["margin=2cm"])
        self.assertIn("2cm", fix_typst_margin(doc.read_text(encoding="utf-8")))

    @unittest.skipUnless(__import__("shutil").which("pandoc"), "needs Pandoc")
    def test_a_build_goes_through_with_an_impossible_date(self):
        self.set_env_isolated()
        doc = self.write(self.work / "dated" / "report.md", "---\ndate: 2026-13-45\nmargin: 2cm\n---\n\n# Report\n")
        self.write(self.work / "dated" / "metadata.yaml", "date: 2026-13-45\n")
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "report.md", "--stop-at", "markdown", "-o", "all.md", "--embed-metadata"],
                              cwd=doc.parent, env={**os.environ, "PDFMD_NO_PROMPT": "1"}, capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("2026-13-45", (doc.parent / "all.md").read_text(encoding="utf-8"))


class NarrowedShareErrorHandlers(ShareBase):
    def _set_isolated_config(self):
        old = os.environ.get("PDFMD_CONFIG")
        os.environ["PDFMD_CONFIG"] = "off"
        self.addCleanup(lambda: os.environ.__setitem__("PDFMD_CONFIG", old) if old is not None else os.environ.pop("PDFMD_CONFIG", None))

    def test_real_bad_inputs_damaged_pdf_and_full_disk_keep_exact_behaviour(self):
        import argparse
        import errno
        import io
        import shutil
        from contextlib import redirect_stderr, redirect_stdout
        from pdfmd_mdz import share

        self._set_isolated_config()
        proj = self.work / "bad-share"
        doc = self.write(proj / "report.md", "---\ntitle: [\n---\n\nBody.\n")
        self.write(proj / "metadata.yaml", b"\xff\xfeinvalid utf-8:\n  : [\n")
        self.write(proj / "preamble.tex", b"\xff\xfe\\usepackage{foo}\n")

        # Cut-off existing ZIP at the destination is cleanly replaced by share.
        out = self.work / "shared.mdz"
        out.write_bytes(b"PK\x03\x04truncated")
        plan = share.plan_share(doc, output=out)
        share.write_shared_mdz(doc, out, plan=plan, check_build=False)
        self.assertTrue(zipfile.is_zipfile(out))

        # File without read permission is skipped cleanly when writing.
        locked = self.write(proj / "secret.txt", "locked")
        locked.chmod(0o000)
        self.addCleanup(locked.chmod, 0o644)
        if not os.access(locked, os.R_OK):
            out_locked = self.work / "shared-locked.mdz"
            plan_locked = share.plan_share(doc, share_with=["secret.txt"], output=out_locked)
            share.write_shared_mdz(doc, out_locked, plan=plan_locked, check_build=False)
            _, files = self.read_archive(out_locked)
            self.assertNotIn("secret.txt", files)

        # Handler 9 (kept broad): damaged PDF or third-party pypdf error falls back to pdftotext / None.
        bad_pdf = self.write(self.work / "damaged.pdf", b"%PDF-1.4\ntruncated garbage")
        with mock.patch.object(shutil, "which", return_value=None):
            self.assertIsNone(share._extract_pdf_info(bad_pdf))
        fake_pypdf = mock.Mock()
        fake_pypdf.PdfReader.side_effect = KeyError("broken xref")
        with mock.patch.object(pdfmd, "pypdf", fake_pypdf), \
                mock.patch.object(shutil, "which", return_value="/usr/bin/pdftotext"), \
                mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    ["pdftotext"], 0, stdout="Recovered text\f", stderr="")):
            self.assertEqual(share._extract_pdf_info(bad_pdf), (1, "Recovered text"))

        # Full disk on write cleans up the temp file, keeps the earlier archive, and returns exit 1.
        before = out.read_bytes()
        args = argparse.Namespace(
            path=[str(doc)], batch=False, report=False, out=out, share=str(out),
            share_list=False, share_with=[], share_without=[], share_whole=True,
            share_keep=False, json=False, no_auto=None, metadata_file=None, pandoc_options=[],
        )
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(zipfile.ZipFile, "writestr",
                               side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            rc = share.share_command(args)
        self.assertEqual(rc, 1)
        self.assertIn("could not write shared .mdz", stderr.getvalue())
        self.assertIn("No space left on device", stderr.getvalue())
        self.assertEqual(out.read_bytes(), before)
        self.assertEqual(list(self.work.glob(".pdfmd-mdz-*.part")), [])

    def test_listed_errors_for_all_ten_narrowed_handlers_keep_fallback_behaviour(self):
        import argparse
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from pdfmd_base import core
        from pdfmd_engines import tools as engine_tools
        from pdfmd_mdz import share

        self._set_isolated_config()
        proj = self.work / "listed-share"
        ext_bib = self.write(self.work / "refs.bib", "@book{a, title={A}}\n")
        doc = self.write(proj / "report.md", f"---\ntitle: Listed\nbibliography: {ext_bib}\n---\n\nBody.\n")

        # Handler 1: _referenced_and_opened -> document_preambles
        with mock.patch.object(core, "document_preambles", side_effect=OSError("unreadable")):
            used, tree, _ = share._referenced_and_opened(doc, [], proj, None, [], None, ())
            self.assertIsInstance(used, set)
            self.assertEqual(tree, set())

        # Handler 2: _referenced_and_opened -> opened_files
        prev_read = core.BUILD.get("read")
        core.BUILD["read"] = [(str(proj), "report.md")]
        try:
            with mock.patch("pdfmd_attach.opened.opened_files", side_effect=OSError("cannot stat")):
                used, tree, has_opened = share._referenced_and_opened(doc, [], proj, None, [], None, ())
                self.assertTrue(has_opened)
                self.assertEqual(tree, set())
        finally:
            core.BUILD["read"] = prev_read

        # Handler 3: _discover_packages -> document_preambles
        with mock.patch.object(core, "document_preambles",
                               side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")):
            by_stem, default_in, used_pkgs, _needs = share._discover_packages(doc, [], proj, [], None, (), {}, set())
            self.assertEqual((by_stem, default_in, used_pkgs), ({}, set(), set()))

        # Handlers 4, 5, 6: _resolve_context -> effective_no_auto, scaffold_metadata_files, plan_scaffold
        with mock.patch.object(core, "effective_no_auto", side_effect=OSError("cannot read")), \
                mock.patch.object(core, "scaffold_metadata_files",
                                  side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")), \
                mock.patch.object(core, "plan_scaffold", side_effect=RuntimeError("symlink loop")):
            src, base, parts, mfiles, no_auto = share._resolve_context(doc, None, None, None)
            self.assertEqual((src, base, parts, mfiles, no_auto), (doc, proj, [], [], None))

        # Handlers 7 & 8: _external_used_paths -> pandoc_user_data_dir, metadata_cwd
        with mock.patch.object(engine_tools, "pandoc_user_data_dir", side_effect=subprocess.SubprocessError("probe")), \
                mock.patch.object(core, "metadata_cwd", side_effect=RuntimeError("no home")):
            found = share._external_used_paths(doc, proj, [], ())
            self.assertEqual(found, [("refs.bib", ext_bib.resolve())])

        # Handlers 10 & 11: share_command -> effective_no_auto, scaffold_metadata_files
        args = argparse.Namespace(
            path=[str(doc)], batch=False, report=False, out=None, share=None,
            share_list=True, share_with=[], share_without=[], share_whole=False,
            share_keep=False, json=False, no_auto=["lua"], metadata_file=["missing.yaml"], pandoc_options=[],
        )
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(core, "effective_no_auto", side_effect=OSError("cannot read")), \
                mock.patch.object(core, "scaffold_metadata_files",
                                  side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            rc = share.share_command(args)
        self.assertEqual(rc, 0, stderr.getvalue())
        self.assertIn("outside:refs.bib", stdout.getvalue())
        self.assertIn("Total", stdout.getvalue())

    def test_programming_errors_propagate_from_all_ten_narrowed_share_handlers(self):
        import argparse
        from pdfmd_base import core
        from pdfmd_engines import tools as engine_tools
        from pdfmd_mdz import share

        self._set_isolated_config()
        proj = self.work / "bug-share"
        ext_bib = self.write(self.work / "bug-refs.bib", "@book{a, title={A}}\n")
        doc = self.write(proj / "report.md", f"---\ntitle: Bug\nbibliography: {ext_bib}\n---\n\nBody.\n")
        bug = TypeError("unexpected programming bug")

        # 1. _referenced_and_opened: document_preambles
        with self.subTest("share:_referenced_and_opened:document_preambles"), \
                mock.patch.object(core, "document_preambles", side_effect=bug), \
                self.assertRaises(TypeError):
            share._referenced_and_opened(doc, [], proj, None, [], None, ())

        # 2. _referenced_and_opened: opened_files
        prev_read = core.BUILD.get("read")
        core.BUILD["read"] = [(str(proj), "report.md")]
        try:
            with self.subTest("share:_referenced_and_opened:opened_files"), \
                    mock.patch("pdfmd_attach.opened.opened_files", side_effect=bug), \
                    self.assertRaises(TypeError):
                share._referenced_and_opened(doc, [], proj, None, [], None, ())
        finally:
            core.BUILD["read"] = prev_read

        # 3. _discover_packages: document_preambles
        with self.subTest("share:_discover_packages:document_preambles"), \
                mock.patch.object(core, "document_preambles", side_effect=bug), \
                self.assertRaises(TypeError):
            share._discover_packages(doc, [], proj, [], None, (), {}, set())

        # 4. _resolve_context: effective_no_auto
        with self.subTest("share:_resolve_context:effective_no_auto"), \
                mock.patch.object(core, "effective_no_auto", side_effect=bug), \
                self.assertRaises(TypeError):
            share._resolve_context(doc, None, None, None)

        # 5. _resolve_context: scaffold_metadata_files
        with self.subTest("share:_resolve_context:scaffold_metadata_files"), \
                mock.patch.object(core, "scaffold_metadata_files", side_effect=bug), \
                self.assertRaises(TypeError):
            share._resolve_context(doc, None, [], None)

        # 6. _resolve_context: plan_scaffold
        with self.subTest("share:_resolve_context:plan_scaffold"), \
                mock.patch.object(core, "plan_scaffold", side_effect=bug), \
                self.assertRaises(TypeError):
            share._resolve_context(doc, [], [], None)

        # 7. _external_used_paths: pandoc_user_data_dir (first call is inside writer._collect_external_used)
        calls = {"n": 0}
        def fail_on_second():
            calls["n"] += 1
            if calls["n"] >= 2:
                raise bug
            return None

        with self.subTest("share:_external_used_paths:pandoc_user_data_dir"), \
                mock.patch.object(engine_tools, "pandoc_user_data_dir", side_effect=fail_on_second), \
                self.assertRaises(TypeError):
            share._external_used_paths(doc, proj, [], ())

        # 8. _external_used_paths: metadata_cwd (first call is inside writer._collect_external_used)
        cwd_calls = {"n": 0}
        def fail_cwd_on_second(_mfiles, default):
            cwd_calls["n"] += 1
            if cwd_calls["n"] >= 2:
                raise bug
            return default

        with self.subTest("share:_external_used_paths:metadata_cwd"), \
                mock.patch.object(core, "metadata_cwd", side_effect=fail_cwd_on_second), \
                self.assertRaises(TypeError):
            share._external_used_paths(doc, proj, [], ())

        # 10. share_command: effective_no_auto
        args10 = argparse.Namespace(
            path=[str(doc)], batch=False, report=False, out=None, share=None,
            share_list=True, share_with=[], share_without=[], share_whole=False,
            share_keep=False, json=False, no_auto=None, metadata_file=None, pandoc_options=[],
        )
        with self.subTest("share:share_command:effective_no_auto"), \
                mock.patch.object(core, "effective_no_auto", side_effect=bug), \
                self.assertRaises(TypeError):
            share.share_command(args10)

        # 11. share_command: scaffold_metadata_files
        args11 = argparse.Namespace(
            path=[str(doc)], batch=False, report=False, out=None, share=None,
            share_list=True, share_with=[], share_without=[], share_whole=False,
            share_keep=False, json=False, no_auto=[], metadata_file=["m.yaml"], pandoc_options=[],
        )
        with self.subTest("share:share_command:scaffold_metadata_files"), \
                mock.patch.object(core, "scaffold_metadata_files", side_effect=bug), \
                self.assertRaises(TypeError):
            share.share_command(args11)


if __name__ == "__main__":
    unittest.main()
