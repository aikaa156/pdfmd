"""Tests for `.mdz` save-back backend (`lib/pdfmd_mdz/save.py`, docs/design/mdz.md §5)."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
VENDOR_FIXTURES = ROOT / "tests" / "fixtures" / "vendor" / "mdzip-spec" / "fixtures"
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import container, manifest, save, trust, writer  # noqa: E402


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SaveBackBase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.cfg = self.root / "cfg"
        self.cfg.mkdir()
        env_patch = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.cfg),
            "APPDATA": str(self.cfg),
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def make_zip(self, entries: list[tuple[str, bytes, dict]] | dict[str, bytes], name: str = "doc.mdz") -> Path:
        path = self.root / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            if isinstance(entries, dict):
                for key, payload in entries.items():
                    info = zipfile.ZipInfo(key)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    if any(ord(ch) > 127 for ch in key):
                        info.flag_bits |= 0x800
                    zf.writestr(info, payload)
            else:
                for key, payload, opts in entries:
                    info = zipfile.ZipInfo(key)
                    info.compress_type = opts.get("compress_type", zipfile.ZIP_DEFLATED)
                    if "create_system" in opts:
                        info.create_system = opts["create_system"]
                    if "external_attr" in opts:
                        info.external_attr = opts["external_attr"]
                    if opts.get("utf8", any(ord(ch) > 127 for ch in key)):
                        info.flag_bits |= 0x800
                    zf.writestr(info, payload)
        return path

    def read_zip_map(self, path: Path) -> dict[str, bytes]:
        with zipfile.ZipFile(path) as zf:
            return {info.filename: zf.read(info) for info in zf.infolist()}

    def read_zip_infos(self, path: Path) -> dict[str, zipfile.ZipInfo]:
        with zipfile.ZipFile(path) as zf:
            return {info.filename: info for info in zf.infolist()}


class FirstFileTests(SaveBackBase):
    """A save never changes by itself which file opens first [14.1]."""

    def saved(self, entries: dict[str, bytes], new: dict[str, bytes], gone: str | None = None) -> dict:
        archive = self.make_zip(entries, "a.mdz")
        record = save.open_for_editing(archive, self.root / "work")
        for name, payload in new.items():
            (self.root / "work" / name).write_bytes(payload)
        if gone:
            (self.root / "work" / gone).unlink()
        save.save_back(record)
        save.close_editing(record)
        return json.loads(self.read_zip_map(archive)["manifest.json"])

    def test_a_new_file_does_not_take_its_place(self):
        bare = json.dumps({"spec": {"version": "1.2.2"}, "x": 1}).encode()
        for entries in ({"notes.md": b"n"}, {"notes.md": b"n", "manifest.json": bare}):
            for name in ("index.md", "other.md"):
                with self.subTest(entries=list(entries), new=name):
                    self.assertEqual(self.saved(entries, {name: b"new"})["entryPoint"], "notes.md")

    def test_a_manifest_that_needs_no_word_stays_byte_for_byte(self):
        raw = b'{"spec":{"version":"1.2.2"}}'
        archive = self.make_zip({"notes.md": b"n", "manifest.json": raw})
        record = save.open_for_editing(archive, self.root / "work")
        (self.root / "work" / "notes.md").write_bytes(b"changed")
        save.save_back(record)
        self.assertEqual(self.read_zip_map(archive)["manifest.json"], raw)

    def test_where_the_first_is_gone_the_only_one_left_is_named(self):
        self.assertEqual(self.saved({"notes.md": b"n"}, {"other.md": b"o"}, gone="notes.md")["entryPoint"], "other.md")


class OpenSaveCloseTests(SaveBackBase):
    def test_sidecar_paths_are_beside_work_dir(self):
        work = self.root / "editing"
        rec_path = save.record_path_for(work)
        pres_path = save.preserved_path_for(work)
        self.assertEqual(rec_path.parent, self.root)
        self.assertEqual(pres_path.parent, self.root)
        self.assertEqual(rec_path.name, ".editing.mdz-record.json")
        self.assertEqual(pres_path.name, ".editing.mdz-preserved.zip")
        self.assertNotIn(work, rec_path.parents)
        self.assertNotIn(work, pres_path.parents)

    def test_open_refuses_non_empty_work_dir(self):
        archive = self.make_zip({"index.md": b"# Hello\n"})
        work = self.root / "work"
        work.mkdir()
        (work / "existing.txt").write_text("keep", encoding="utf-8")
        with self.assertRaises((container.MdzError, ValueError)):
            save.open_for_editing(archive, work)

    def test_open_save_close_round_trip_and_cleanup(self):
        raw_manifest = json.dumps({
            "spec": {"version": "1.2.2"},
            "mode": "document",
            "entryPoint": "index.md",
            "title": "Demo",
            "x-extra": {"keep": [1, 2, 3]},
        }).encode("utf-8")
        archive = self.make_zip({
            "manifest.json": raw_manifest,
            "index.md": b"# Hello\r\nLine two\r\n",
            "notes.md": b"Plain LF\n",
        })
        work = self.root / "work"
        record = save.open_for_editing(archive, work)

        self.assertTrue(save.record_path_for(work).is_file())
        self.assertTrue(save.preserved_path_for(work).is_file())
        self.assertFalse((work / "manifest.json").exists())
        self.assertFalse((work / ".work.mdz-record.json").exists())
        self.assertEqual((work / "index.md").read_bytes(), b"# Hello\r\nLine two\r\n")
        self.assertEqual(record.entry, "index.md")
        self.assertTrue(record.manifest_present)
        self.assertEqual(record.manifest_raw_sha256, sha256_bytes(raw_manifest))
        self.assertEqual(record.not_unpacked.get("manifest.json"), "manifest")

        loaded = save.load_record(save.record_path_for(work))
        self.assertEqual(loaded.archive_sha256, record.archive_sha256)
        self.assertEqual(loaded.entry, "index.md")
        self.assertFalse(save.has_external_change(loaded))

        result = save.save_back(loaded)
        self.assertEqual(result.path, archive)
        self.assertFalse(result.conflicted)
        self.assertFalse(result.manifest_created)
        self.assertEqual(result.added, [])
        self.assertEqual(result.modified, [])
        self.assertEqual(result.removed, [])
        contents = self.read_zip_map(archive)
        self.assertEqual(contents["manifest.json"], raw_manifest)
        self.assertEqual(contents["index.md"], b"# Hello\r\nLine two\r\n")
        self.assertEqual(contents["notes.md"], b"Plain LF\n")

        save.close_editing(loaded)
        self.assertFalse(work.exists())
        self.assertFalse(save.record_path_for(work).exists())
        self.assertFalse(save.preserved_path_for(work).exists())

    def test_close_editing_keep_folder(self):
        archive = self.make_zip({"index.md": b"# Keep\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        save.close_editing(record, keep_folder=True)
        self.assertTrue(work.is_dir())
        self.assertFalse(save.record_path_for(work).exists())
        self.assertFalse(save.preserved_path_for(work).exists())

    def test_close_keeps_a_folder_with_a_repository_that_the_archive_does_not_hold(self):
        archive = self.make_zip({"index.md": b"# Doc\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        (work / ".git").mkdir()
        (work / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        save.save_back(record)
        with mock.patch.object(save, "emit") as emit_mock:
            kept = save.close_editing(record)
        self.assertEqual(kept, work)
        self.assertTrue((work / ".git" / "HEAD").is_file())
        self.assertEqual([call.args[1] for call in emit_mock.call_args_list], ["mdz-git-kept"])
        self.assertTrue(save.record_path_for(work).is_file())       # it still says which archive the folder belongs to

    def test_close_takes_a_folder_without_a_repository_away(self):
        archive = self.make_zip({"index.md": b"# Doc\n", ".git/HEAD": b"ref: x\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        self.assertIsNone(save.close_editing(record))               # the .git that came in the archive is still in it
        self.assertFalse(work.exists())

    def test_edit_add_delete_and_crlf_preservation(self):
        archive = self.make_zip({
            "index.md": b"# Title\r\nBody\r\n",
            "untouched.md": b"Keep CRLF\r\nSecond\r\n",
            "gone.md": b"Delete me\n",
        })
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        (work / "index.md").write_bytes(b"# Title\r\nEdited\r\n")
        (work / "added.md").write_bytes(b"# Added\n")
        (work / "gone.md").unlink()

        result = save.save_back(record)
        self.assertEqual(result.modified, ["index.md"])
        self.assertEqual(result.added, ["added.md"])
        self.assertEqual(result.removed, ["gone.md"])
        self.assertTrue(result.manifest_created)

        contents = self.read_zip_map(archive)
        self.assertEqual(contents["index.md"], b"# Title\r\nEdited\r\n")
        self.assertEqual(contents["untouched.md"], b"Keep CRLF\r\nSecond\r\n")
        self.assertEqual(contents["added.md"], b"# Added\n")
        self.assertNotIn("gone.md", contents)

        # Second save after first save works cleanly with updated record.
        result2 = save.save_back(record)
        self.assertFalse(result2.conflicted)
        self.assertFalse(result2.manifest_created)
        self.assertEqual(result2.modified, [])
        self.assertEqual(result2.added, [])
        self.assertEqual(result2.removed, [])

    def test_new_junk_skipped_while_history_and_backups_go_in(self):
        archive = self.make_zip({
            "index.md": b"# Doc\n",
            ".backups/report.hst": b"tracked history\n",
            ".hidden-tracked": b"keep me\n",
        })
        work = self.root / "work"
        record = save.open_for_editing(archive, work)

        (work / ".DS_Store").write_bytes(b"junk")
        (work / "Thumbs.db").write_bytes(b"junk")
        (work / "desktop.ini").write_bytes(b"junk")
        (work / "note.bak").write_bytes(b"junk")
        (work / "note.hst").write_bytes(b"junk")
        (work / "index.aux").write_bytes(b"junk")
        (work / ".pdfmd-mdz-stale.part").write_bytes(b"junk")
        (work / ".git").mkdir()
        (work / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (work / "node_modules" / "pkg").mkdir(parents=True)
        (work / "node_modules" / "pkg" / "index.js").write_text("", encoding="utf-8")
        (work / "__pycache__").mkdir()
        (work / "__pycache__" / "x.pyc").write_bytes(b"\x00")
        (work / ".backups" / "new.hst").write_bytes(b"history that began while it was open")
        (work / "keep.txt").write_text("keep", encoding="utf-8")

        result = save.save_back(record)
        self.assertEqual(sorted(result.added), [".backups/new.hst", "keep.txt", "note.bak", "note.hst"])
        contents = self.read_zip_map(archive)
        self.assertIn(".backups/report.hst", contents)
        self.assertIn(".hidden-tracked", contents)
        self.assertIn("keep.txt", contents)
        for junk in (
            ".DS_Store", "Thumbs.db", "desktop.ini",
            "index.aux", ".pdfmd-mdz-stale.part", ".git/HEAD",
            "node_modules/pkg/index.js", "__pycache__/x.pyc",
        ):
            self.assertNotIn(junk, contents, junk)

    def test_new_os_symlink_in_work_dir_never_packed(self):
        if not hasattr(os, "symlink"):
            self.skipTest("os.symlink unavailable")
        outside = self.root / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        archive = self.make_zip({"index.md": b"# Doc\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        try:
            os.symlink(outside, work / "sneaky.md")
        except OSError as error:
            self.skipTest(f"symlinks not permitted: {error}")

        save.save_back(record)
        contents = self.read_zip_map(archive)
        self.assertNotIn("sneaky.md", contents)


class ConflictDetectionTests(SaveBackBase):
    def test_mtime_change_alone_is_not_a_conflict(self):
        archive = self.make_zip({"index.md": b"# Doc\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)

        future = archive.stat().st_mtime + 3600
        os.utime(archive, (future, future))
        self.assertFalse(save.has_external_change(record))

        result = save.save_back(record)
        self.assertFalse(result.conflicted)
        self.assertEqual(result.path, archive)

    def test_external_hash_change_writes_conflict_copy_and_disambiguates(self):
        archive = self.make_zip({"index.md": b"# Original\n"}, name="report.mdz")
        work = self.root / "work"
        record = save.open_for_editing(archive, work)

        # Simulate another device replacing report.mdz in cloud storage.
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("index.md", b"# Remote edit\n")
        self.assertTrue(save.has_external_change(record))

        (work / "index.md").write_bytes(b"# Local edit\n")
        fixed_now = datetime(2026, 12, 28, 14, 30)
        expected = self.root / "report (from this Mac, 14.30).mdz"
        expected_2 = self.root / "report (from this Mac, 14.30 2).mdz"

        with mock.patch.object(save, "emit") as emit_mock:
            result = save.save_back(record, host_label="this Mac", now=fixed_now)
        self.assertTrue(result.conflicted)
        self.assertEqual(result.path, expected)
        self.assertEqual(result.original_path, archive)
        self.assertTrue(expected.is_file())
        self.assertEqual(self.read_zip_map(archive)["index.md"], b"# Remote edit\n")
        self.assertEqual(self.read_zip_map(expected)["index.md"], b"# Local edit\n")
        ids = [call.args[1] for call in emit_mock.call_args_list if len(call.args) >= 2]
        self.assertIn("mdz-save-conflict", ids)

        # Disambiguation when conflict filename already exists.
        cand = save.conflict_path(archive, host_label="this Mac", now=fixed_now)
        self.assertEqual(cand, expected_2)

    def test_overwrite_conflict_replaces_original(self):
        archive = self.make_zip({"index.md": b"# Original\n"}, name="report.mdz")
        work = self.root / "work"
        record = save.open_for_editing(archive, work)

        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("index.md", b"# Remote edit\n")
        (work / "index.md").write_bytes(b"# Local wins\n")

        result = save.save_back(record, overwrite_conflict=True)
        self.assertFalse(result.conflicted)
        self.assertEqual(result.path, archive)
        self.assertEqual(self.read_zip_map(archive)["index.md"], b"# Local wins\n")


class ProducerConformanceTests(SaveBackBase):
    def test_p002_add_support_file_to_manifestless_archive(self):
        archive = self.make_zip({"notes.md": b"# Notes\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        (work / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")

        result = save.save_back(record)
        self.assertTrue(result.manifest_created)
        found = container.read(archive, container.Limits())
        parsed = manifest.parse(container.read_file(found, manifest.NAME))
        self.assertEqual(parsed.entry, "notes.md")
        self.assertEqual(manifest.first_file(found, parsed), "notes.md")
        self.assertEqual(parsed.data["spec"]["version"], writer.SPEC_VERSION)

    def test_p003_add_second_support_file_keeps_readme_resolvable(self):
        archive = self.make_zip({"README.md": b"# Readme\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        (work / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")

        result = save.save_back(record)
        self.assertTrue(result.manifest_created)
        found = container.read(archive, container.Limits())
        parsed = manifest.parse(container.read_file(found, manifest.NAME))
        self.assertEqual(parsed.entry, "README.md")
        self.assertEqual(manifest.first_file(found, parsed), "README.md")

    def test_p006_manifestless_edit_creates_manifest(self):
        archive = self.make_zip({"doc.md": b"# Old\n"})
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        (work / "doc.md").write_text("# New\n", encoding="utf-8")

        result = save.save_back(record)
        self.assertTrue(result.manifest_created)
        found = container.read(archive, container.Limits())
        parsed = manifest.parse(container.read_file(found, manifest.NAME))
        self.assertEqual(manifest.first_file(found, parsed), "doc.md")

    def test_p007_compression_and_utf8_flag(self):
        archive = self.make_zip({
            "index.md": b"# Hello\n",
            "caf\u00e9.md": b"Coffee\n",
            "photo.png": b"\x89PNG\r\n\x1a\n" + b"0" * 64,
        })
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        (work / "na\u00efve.md").write_text("Added\n", encoding="utf-8")
        (work / "shot.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"1" * 64)

        save.save_back(record)
        infos = self.read_zip_infos(archive)
        self.assertEqual(infos["index.md"].compress_type, zipfile.ZIP_DEFLATED)
        self.assertEqual(infos["photo.png"].compress_type, zipfile.ZIP_STORED)
        self.assertEqual(infos["shot.jpg"].compress_type, zipfile.ZIP_STORED)
        self.assertTrue(infos["caf\u00e9.md"].flag_bits & 0x800)
        self.assertTrue(infos["na\u00efve.md"].flag_bits & 0x800)

    def test_p008_symlinks_keep_remove_regular(self):
        fixture = VENDOR_FIXTURES / "symlink-entries.mdz"
        for policy in ("keep", "remove", "regular"):
            with self.subTest(policy=policy):
                target = self.root / f"sym-{policy}.mdz"
                target.write_bytes(fixture.read_bytes())
                work = self.root / f"work-{policy}"
                record = save.open_for_editing(target, work)
                self.assertEqual(sorted(record.symlinks), ["escape.md", "linked", "shortcut.md"])

                (work / "notes.md").write_bytes(b"# Updated notes\n")
                with mock.patch.object(save, "emit") as emit_mock:
                    result = save.save_back(record, symlink_policy=policy)

                infos = self.read_zip_infos(target)
                self.assertEqual(self.read_zip_map(target)["notes.md"], b"# Updated notes\n")
                ids = [call.args[1] for call in emit_mock.call_args_list if len(call.args) >= 2]

                if policy == "keep":
                    self.assertEqual(sorted(result.symlinks_kept), ["escape.md", "linked", "shortcut.md"])
                    self.assertEqual(result.symlinks_removed, [])
                    self.assertEqual(result.symlinks_repaired, [])
                    self.assertIn("mdz-save-symlinks", ids)
                    for name in ("escape.md", "linked", "shortcut.md"):
                        self.assertEqual(stat.S_IFMT(infos[name].external_attr >> 16), stat.S_IFLNK)
                elif policy == "remove":
                    self.assertEqual(result.symlinks_kept, [])
                    self.assertEqual(sorted(result.symlinks_removed), ["escape.md", "linked", "shortcut.md"])
                    self.assertEqual(result.symlinks_repaired, [])
                    self.assertNotIn("mdz-save-symlinks", ids)
                    for name in ("escape.md", "linked", "shortcut.md"):
                        self.assertNotIn(name, infos)
                else:
                    self.assertEqual(result.symlinks_kept, [])
                    self.assertEqual(result.symlinks_removed, [])
                    self.assertEqual(sorted(result.symlinks_repaired), ["escape.md", "linked", "shortcut.md"])
                    self.assertNotIn("mdz-save-symlinks", ids)
                    for name in ("escape.md", "linked", "shortcut.md"):
                        self.assertEqual(stat.S_IFMT(infos[name].external_attr >> 16), 0)
                    self.assertEqual(self.read_zip_map(target)["shortcut.md"], b"notes.md")


class PreservedEntriesAndSelfContainedTests(SaveBackBase):
    def test_unpacked_refusals_sidecar_and_generated_toc_preserved(self):
        toc_bytes = b"# Book\n\n- [Ch 1](parts/ch1.md)\n"
        raw_manifest = json.dumps({
            "spec": {"version": "1.2.2"},
            "mode": "document",
            "entryPoint": "index.md",
            "pdfmd": {
                "layout": 1,
                "main": "report.md",
                "generated": {"index.md": sha256_bytes(toc_bytes)},
            },
        }).encode("utf-8")
        archive = self.make_zip({
            "manifest.json": raw_manifest,
            "index.md": toc_bytes,
            "report.md": b"# Report\n",
            "parts/ch1.md": b"# Ch 1\n",
            "CON.md": b"windows reserved\n",
            "pdfmd/above/global.yaml": b"lang: en\n",
        })
        work = self.root / "work"
        record = save.open_for_editing(archive, work)

        self.assertFalse((work / "CON.md").exists())
        self.assertFalse((work / "pdfmd").exists())
        self.assertFalse((work / "index.md").exists())
        self.assertIn("CON.md", record.not_unpacked)
        self.assertIn("pdfmd/above/global.yaml", record.not_unpacked)
        self.assertIn("index.md", record.not_unpacked)
        self.assertEqual(record.sidecar_entries, ["pdfmd/above/global.yaml"])
        self.assertEqual(record.generated_skipped, ["index.md"])

        (work / "report.md").write_bytes(b"# Updated report\n")
        result = save.save_back(record)
        self.assertIn("CON.md", result.kept_unpacked)
        self.assertIn("pdfmd/above/global.yaml", result.kept_unpacked)
        self.assertIn("index.md", result.kept_unpacked)

        contents = self.read_zip_map(archive)
        self.assertEqual(contents["CON.md"], b"windows reserved\n")
        self.assertEqual(contents["pdfmd/above/global.yaml"], b"lang: en\n")
        self.assertEqual(contents["index.md"], toc_bytes)
        self.assertEqual(contents["report.md"], b"# Updated report\n")

    def test_self_contained_save_when_original_archive_moved(self):
        toc_bytes = b"# Book\n"
        raw_manifest = json.dumps({
            "spec": {"version": "1.2.2"},
            "mode": "document",
            "entryPoint": "index.md",
            "pdfmd": {
                "layout": 1,
                "main": "report.md",
                "generated": {"index.md": sha256_bytes(toc_bytes)},
            },
        }).encode("utf-8")
        archive = self.make_zip({
            "manifest.json": raw_manifest,
            "index.md": toc_bytes,
            "report.md": b"# Report\n",
            "CON.md": b"reserved\n",
            "pdfmd/used/style.csl": b"<style/>",
        })
        work = self.root / "work"
        record = save.open_for_editing(archive, work)

        # Move original archive away before saving.
        moved = self.root / "moved.mdz"
        archive.rename(moved)
        (work / "report.md").write_bytes(b"# Still saves\n")

        result = save.save_back(record, output=self.root / "saved.mdz")
        self.assertTrue(result.path.is_file())
        contents = self.read_zip_map(result.path)
        self.assertEqual(contents["manifest.json"], raw_manifest)
        self.assertEqual(contents["index.md"], toc_bytes)
        self.assertEqual(contents["CON.md"], b"reserved\n")
        self.assertEqual(contents["pdfmd/used/style.csl"], b"<style/>")
        self.assertEqual(contents["report.md"], b"# Still saves\n")

    def test_save_records_trust_digest_in_saved_registry(self):
        archive = self.make_zip({"index.md": b"# Doc\n"})
        trust.record_saved(archive)
        work = self.root / "work"
        record = save.open_for_editing(archive, work)
        (work / "index.md").write_bytes(b"# Mine\n")
        result = save.save_back(record)
        self.assertTrue(trust.was_saved_here(result.path))

    def test_unpack_manifest_option_and_updates_merge(self):
        raw_manifest = json.dumps({
            "spec": {"version": "1.2.2"},
            "mode": "document",
            "entryPoint": "index.md",
            "title": "Old",
            "x-custom": {"nested": 7},
        }).encode("utf-8")
        archive = self.make_zip({
            "manifest.json": raw_manifest,
            "index.md": b"# Hello\n",
        })
        work = self.root / "work"
        record = save.open_for_editing(archive, work, unpack_manifest=True)
        self.assertTrue((work / "manifest.json").is_file())

        save.save_back(record, manifest_updates={"title": "New", "x-custom": {"added": True}})
        parsed = json.loads(self.read_zip_map(archive)["manifest.json"].decode("utf-8"))
        self.assertEqual(parsed["title"], "New")
        self.assertEqual(parsed["x-custom"], {"nested": 7, "added": True})


class ForeignStaysForeignTests(SaveBackBase):
    """Editing a stranger's archive and saving it says nothing about its code."""

    CODE = {"report.md": b"# Hi\n", "report.lua": b"-- code\n"}

    def decide(self, path: Path) -> trust.TrustDecision:
        found = container.read(path, container.Limits())
        return trust.decide_trust(path, found, manifest.Manifest(), "report.md", Namespace(trust_embedded=False), interactive=False)

    def edit_and_save(self, archive: Path, name: str = "work", **kwargs) -> save.SaveResult:
        work = self.root / name
        self.record = save.open_for_editing(archive, work, entry="report.md")
        (work / "report.md").write_bytes(b"# Edited " + name.encode() + b"\n")
        return save.save_back(self.record, **kwargs)

    def test_code_of_a_foreign_archive_stays_held_after_a_save(self):
        archive = self.make_zip(self.CODE)
        self.assertFalse(self.decide(archive).allowed)
        self.edit_and_save(archive)
        self.assertFalse(self.decide(archive).allowed)
        self.edit_and_save(archive, "again")
        self.assertFalse(self.decide(archive).allowed)

    def test_a_conflict_copy_of_a_foreign_archive_is_foreign_too(self):
        archive = self.make_zip(self.CODE)
        work = self.root / "work"
        record = save.open_for_editing(archive, work, entry="report.md")
        archive.write_bytes(self.make_zip({"report.md": b"# Theirs\n"}, "other.mdz").read_bytes())
        result = save.save_back(record)
        self.assertTrue(result.conflicted)
        self.assertFalse(self.decide(result.path).allowed)

    def test_editing_is_remembered_by_content_and_apart_from_the_code(self):
        archive = self.make_zip(self.CODE)
        self.assertFalse(trust.may_edit(archive))
        self.edit_and_save(archive)
        self.assertTrue(trust.may_edit(archive))
        archive.write_bytes(self.make_zip({"report.md": b"# Somebody else's\n"}, "other.mdz").read_bytes())
        self.assertFalse(trust.may_edit(archive))

    def test_allowing_to_edit_before_any_save_is_remembered(self):
        archive = self.make_zip(self.CODE)
        trust.record_editing(archive)
        self.assertTrue(trust.may_edit(archive))
        self.assertFalse(self.decide(archive).allowed)

    def test_an_archive_saved_here_may_be_edited(self):
        archive = self.make_zip(self.CODE)
        trust.record_saved(archive)
        self.assertTrue(trust.may_edit(archive))
        self.edit_and_save(archive)
        self.assertTrue(self.decide(archive).allowed)

    def test_code_allowed_for_good_stays_allowed_when_it_is_edited_here(self):
        archive = self.make_zip(self.CODE)
        found = container.read(archive, container.Limits())
        items = trust.inspect_code(found, manifest.Manifest(), "report.md")
        trust.remember_trust(archive, trust.code_digest(items), trust.archive_digest(archive), ["report.lua"])
        work = self.root / "work"
        record = save.open_for_editing(archive, work, entry="report.md")
        (work / "report.lua").write_bytes(b"-- changed by the person\n")
        save.save_back(record)
        self.assertEqual(self.decide(archive).reason, "remembered")

    def test_a_record_without_the_field_counts_as_foreign(self):
        archive = self.make_zip(self.CODE)
        trust.record_saved(archive)
        work = self.root / "work"
        save.open_for_editing(archive, work, entry="report.md")
        path = save.record_path_for(work)
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["foreign"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertTrue(save.load_record(path).foreign)


@unittest.skipUnless(sys.platform == "darwin", "macOS extended attributes")
class SaveExtendedAttributes(SaveBackBase):
    TAGS = b"bplist00\xa1\x01TBlue\x08\n\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0f"
    QUARANTINE = b"0081;65000000;Safari;"

    def test_save_back_keeps_finder_tags_and_quarantine(self):
        from pdfmd_base import xattr

        archive = self.make_zip({"report.md": b"# One\n"})
        xattr.set_xattr(archive, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(archive, "com.apple.quarantine", self.QUARANTINE)
        work = self.root / "work"
        record = save.open_for_editing(archive, work, entry="report.md")
        (work / "report.md").write_bytes(b"# Two\n")
        result = save.save_back(record)
        self.assertFalse(result.conflicted)
        self.assertEqual(xattr.get_xattr(archive, "com.apple.metadata:_kMDItemUserTags"), self.TAGS)
        self.assertEqual(xattr.get_xattr(archive, "com.apple.quarantine"), self.QUARANTINE)
        self.assertEqual(trust.has_system_mark(archive), "com.apple.quarantine")

    def test_conflict_copy_keeps_extended_attributes_from_target(self):
        from pdfmd_base import xattr

        archive = self.make_zip({"report.md": b"# One\n"})
        xattr.set_xattr(archive, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(archive, "com.apple.quarantine", self.QUARANTINE)
        work = self.root / "work"
        record = save.open_for_editing(archive, work, entry="report.md")
        # External modification to archive
        external = self.make_zip({"report.md": b"# External\n"}, name="ext.mdz")
        archive.write_bytes(external.read_bytes())
        xattr.set_xattr(archive, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(archive, "com.apple.quarantine", self.QUARANTINE)
        (work / "report.md").write_bytes(b"# Mine\n")
        result = save.save_back(record, now=datetime(2026, 12, 29, 14, 30))
        self.assertTrue(result.conflicted)
        self.assertEqual(xattr.get_xattr(result.path, "com.apple.metadata:_kMDItemUserTags"), self.TAGS)
        self.assertEqual(xattr.get_xattr(result.path, "com.apple.quarantine"), self.QUARANTINE)

    def test_read_only_archive_keeps_download_mark_and_tags(self):
        import stat
        from pdfmd_base import xattr

        archive = self.make_zip({"report.md": b"# One\n"})
        xattr.set_xattr(archive, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(archive, "com.apple.quarantine", self.QUARANTINE)
        archive.chmod(0o444)
        self.addCleanup(lambda: archive.exists() and archive.chmod(0o644))
        work = self.root / "work-ro"
        record = save.open_for_editing(archive, work, entry="report.md")
        (work / "report.md").write_bytes(b"# Two\n")
        result = save.save_back(record)
        self.assertFalse(result.conflicted)
        self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o444)
        self.assertEqual(xattr.get_xattr(archive, "com.apple.metadata:_kMDItemUserTags"), self.TAGS)
        self.assertEqual(xattr.get_xattr(archive, "com.apple.quarantine"), self.QUARANTINE)
        self.assertEqual(trust.has_system_mark(archive), "com.apple.quarantine")

    def test_conflict_copy_keeps_opened_archive_marks_not_replacement(self):
        from pdfmd_base import xattr

        other_tags = b"bplist00\xa1\x01SRed\x08\n\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0e"
        archive = self.make_zip({"report.md": b"# One\n"})
        xattr.set_xattr(archive, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(archive, "com.apple.quarantine", self.QUARANTINE)
        work = self.root / "work-conflict"
        record = save.open_for_editing(archive, work, entry="report.md")
        # Another program replaces the archive with an unquarantined file carrying different tags.
        external = self.make_zip({"report.md": b"# External\n"}, name="ext-other.mdz")
        xattr.set_xattr(external, "com.apple.metadata:_kMDItemUserTags", other_tags)
        external.replace(archive)
        self.assertIsNone(xattr.get_xattr(archive, "com.apple.quarantine"))
        (work / "report.md").write_bytes(b"# Mine\n")
        result = save.save_back(record, now=datetime(2026, 12, 29, 14, 30))
        self.assertTrue(result.conflicted)
        self.assertEqual(xattr.get_xattr(result.path, "com.apple.metadata:_kMDItemUserTags"), self.TAGS)
        self.assertEqual(xattr.get_xattr(result.path, "com.apple.quarantine"), self.QUARANTINE)
        self.assertEqual(trust.has_system_mark(result.path), "com.apple.quarantine")

    def test_quarantine_write_failure_warns_and_writes_xattrs_before_mode(self):
        import errno
        from pdfmd_base import xattr

        archive = self.make_zip({"report.md": b"# One\n"})
        xattr.set_xattr(archive, "com.apple.metadata:_kMDItemUserTags", self.TAGS)
        xattr.set_xattr(archive, "com.apple.quarantine", self.QUARANTINE)
        work = self.root / "work-qwarn"
        record = save.open_for_editing(archive, work, entry="report.md")
        (work / "report.md").write_bytes(b"# Two\n")
        events: list[str] = []
        real_set = xattr.set_xattr
        real_mode = save._usual_mode

        def tracked_set(path, name, value):
            events.append(f"xattr:{name}")
            if name == "com.apple.quarantine":
                raise OSError(errno.EACCES, "Permission denied", str(path))
            return real_set(path, name, value)

        def tracked_mode(temp, old):
            events.append("mode")
            return real_mode(temp, old)

        with mock.patch.object(xattr, "set_xattr", side_effect=tracked_set), \
                mock.patch.object(save, "_usual_mode", side_effect=tracked_mode), \
                mock.patch.object(save, "emit") as emit_mock:
            save.save_back(record)
        self.assertEqual(xattr.get_xattr(archive, "com.apple.metadata:_kMDItemUserTags"), self.TAGS)
        self.assertIn("mode", events)
        xattr_indices = [i for i, e in enumerate(events) if e.startswith("xattr:")]
        self.assertTrue(xattr_indices and max(xattr_indices) < events.index("mode"), events)
        warnings = [c.args for c in emit_mock.call_args_list if c.args[1] == "mdz-save-quarantine"]
        self.assertEqual(len(warnings), 1, emit_mock.call_args_list)
        self.assertEqual(warnings[0][0], "warning")
        self.assertIn("com.apple.quarantine", warnings[0][2])


if __name__ == "__main__":
    unittest.main()
