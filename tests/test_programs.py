"""Tests for lib/pdfmd_install/programs.json, programs.py, git installation (MinGit / macOS CLT / Linux),
safe multi-file folder extraction (extract_tree), macOS /usr/bin/git stub guard, and git-path / tectonic-path security.
No test touches the network."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.request  # noqa: F401  (loaded before a test plays a Mac: there it asks for _scproxy, which only a Mac has)
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pdfmd  # noqa: E402
import pdfmd_install  # noqa: E402


def _zip_bytes(entries: dict[str, bytes], *, symlinks: dict[str, str] | None = None,
               raw_names: list[tuple[str, bytes]] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zi = zipfile.ZipInfo(name)
            zi.external_attr = 0o100755 << 16
            zf.writestr(zi, data)
        for name, data in (raw_names or []):
            zi = zipfile.ZipInfo(name)
            zi.external_attr = 0o100644 << 16
            zf.writestr(zi, data)
        for name, target in (symlinks or {}).items():
            zi = zipfile.ZipInfo(name)
            zi.external_attr = 0o120777 << 16
            zf.writestr(zi, target.encode("utf-8"))
    return buf.getvalue()


class _FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, *, content_length: int | None = None):
        super().__init__(data)
        self.headers = {} if content_length is None else {"Content-Length": str(content_length)}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ProgramsCatalogueTests(unittest.TestCase):
    EXPECTED_IDS = [
        "pandoc", "git", "typst", "tectonic",
        "tesseract", "soffice", "calibre", "dot", "mmdc", "d2", "resvg", "node",
        "poppler", "ghostscript", "qpdf", "mutool", "chrome",
    ]

    def test_programs_json_schema_rows_ways_ids_needs_and_install_kinds(self):
        from pdfmd_engines.tools import TOOL_KEYS
        from pdfmd_install import programs

        rows = programs.load()
        ids = [row["id"] for row in rows]
        self.assertEqual(ids, self.EXPECTED_IDS)
        self.assertEqual(len(ids), len(set(ids)))
        id_set = set(ids)

        required_keys = {"id", "goal", "name", "way", "install", "probe", "minimum", "path", "needs", "licence", "start", "sizes"}
        for row in rows:
            with self.subTest(program=row["id"]):
                self.assertTrue(required_keys.issubset(row.keys()), f"missing keys in {row['id']}")
                self.assertIn(row["goal"], programs.GOALS)
                self.assertIn(row["way"], programs.WAYS)
                self.assertIn(row["start"], programs.START_MODES)
                self.assertIsInstance(row["name"], str)
                self.assertTrue(row["name"])
                self.assertIsInstance(row["licence"], str)
                self.assertTrue(row["licence"])
                self.assertIsInstance(row["needs"], list)
                for dep in row["needs"]:
                    self.assertIn(dep, id_set, f"{row['id']} needs unknown id {dep!r}")
                probe = row["probe"]
                self.assertIsInstance(probe, dict)
                self.assertIsInstance(probe.get("programs"), list)
                self.assertTrue(probe["programs"])
                self.assertIsInstance(probe.get("args"), list)
                if row["install"] is not None:
                    self.assertEqual(pdfmd.install_kind(row["install"]), row["install"])
                if row["path"] is not None:
                    self.assertIn(row["path"], TOOL_KEYS)
                for os_name in ("mac", "windows", "linux"):
                    self.assertIn(os_name, row["sizes"])
                    size_entry = row["sizes"][os_name]
                    self.assertIn("download", size_entry)
                    self.assertIn("disk", size_entry)
                    override = row.get(os_name)
                    if override is not None and "way" in override:
                        self.assertIn(override["way"], programs.WAYS)

        # Start rows match colophon-setup.md
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id["pandoc"]["start"], "ticked")
        self.assertEqual(by_id["typst"]["start"], "ticked")
        self.assertEqual(by_id["git"]["start"], "shown")
        self.assertEqual(by_id["tectonic"]["start"], "shown")
        for other in self.EXPECTED_IDS[4:]:
            self.assertEqual(by_id[other]["start"], "no", other)

        # Converse: every single-program --install kind is named by a row in programs.json
        non_program_kinds = {"full", "core", "core:typst", "core:tex", "cortex",
                             "math", "diagram", "emoji", "batchocr", "fonts", "translit",
                             "ocr", "tui", "kit", "template", "csl", "eisvogel", "pikepdf", "mupdf"}
        install_kinds_in_json = {row["install"] for row in rows if row["install"] is not None}
        for kind in pdfmd.INSTALL_KINDS:
            if kind not in non_program_kinds:
                self.assertIn(kind, install_kinds_in_json, f"--install {kind} missing from programs.json")
        for diag in ("diagram:d2", "diagram:dot", "diagram:resvg"):
            self.assertIn(diag, install_kinds_in_json)

    def test_every_pin_in_programs_json_is_complete_including_git_and_sizes(self):
        """Covers pandoc, git (MinGit), typst and tectonic: 64-hex SHA-256 and positive byte size on every pinned asset.
        `scripts/pin_programs.py --write` fills them."""
        from pdfmd_install import programs

        pinned_rows = {row["id"]: row for row in programs.load() if "pin" in row}
        self.assertEqual(set(pinned_rows), {"pandoc", "git", "typst", "tectonic", "qpdf"})
        expected_min_assets = {"pandoc": 6, "git": 2, "typst": 6, "tectonic": 5, "qpdf": 2}
        for program_id, row in pinned_rows.items():
            pin = row["pin"]
            self.assertTrue(pin.get("tag"), f"{program_id}: missing tag")
            self.assertRegex(str(pin.get("version", "")), r"^[0-9][0-9.]*$", program_id)
            assets = pin.get("assets") or {}
            self.assertGreaterEqual(len(assets), expected_min_assets[program_id], program_id)
            for platform_key, info in assets.items():
                with self.subTest(program=program_id, platform=platform_key):
                    system, machine = platform_key.split("/", 1)
                    got = programs.pinned_asset(program_id, system, machine)
                    self.assertIsNotNone(got)
                    version, filename, url, sha256 = got
                    self.assertEqual(version, pin["version"])
                    self.assertEqual(filename, info["file"])
                    self.assertRegex(sha256, r"^[0-9a-f]{64}$")
                    self.assertEqual(url, f"https://github.com/{pin['repository']}/releases/download/{pin['tag']}/{filename}")
                    self.assertIsInstance(info.get("size"), int)
                    self.assertGreater(info["size"], 0)
            size = row["sizes"]["windows"]
            self.assertGreater(size["disk"], size["download"], f"{program_id}: Colophon asks for this much room on Windows")

    def test_the_size_on_the_disk_is_read_from_the_table_of_contents(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("pin_programs", ROOT / "scripts" / "pin_programs.py")
        pin_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pin_mod)

        def archive(*files):
            held = io.BytesIO()
            with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as bundle:
                for name, size in files:
                    bundle.writestr(name, b"x" * size)
            return held
        archives = {"typst.zip": archive(("typst-x/typst.exe", 5000), ("typst-x/README", 70)), "MinGit.zip": archive(("cmd/git.exe", 300), ("etc/x", 20))}
        pins = {name: {"repository": "o/r", "tag": "v1", "version": "1", "assets": assets} for name, assets in {
            "typst": {"windows/x86_64": {"file": "typst.zip", "size": 9}, "linux/x86_64": {"file": "typst.tar.xz", "size": 9}},
            "git": {"windows/x86_64": {"file": "MinGit.zip", "size": 9}}}.items()}
        disks = pin_mod.collect_disk_sizes(pins, lambda url, _size: archives[url.rsplit("/", 1)[1]])
        self.assertEqual(disks, {"typst": {"windows/x86_64": 5000}, "git": {"windows/x86_64": 320}}, "one executable, but git's whole folder")
        rows = [{"id": "typst", "sizes": {s: {"download": 1, "disk": 7} for s in ("windows", "linux")}}]
        sizes = pin_mod._update_document({"programs": rows}, pins, disks)["programs"][0]["sizes"]
        self.assertEqual((sizes["windows"]["disk"], sizes["linux"]["disk"]), (5000, None), "an old size does not stay beside a new release")

    def test_pin_programs_script_updates_only_pins_and_sizes_in_stable_one_asset_per_line_json(self):
        import importlib.util
        from pdfmd_install import programs

        spec = importlib.util.spec_from_file_location("pin_programs", ROOT / "scripts" / "pin_programs.py")
        pin_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pin_mod)

        fake_releases = {
            "jgm/pandoc": {"tag_name": "3.15", "assets": [
                {"name": f"pandoc-3.15-{suffix}", "browser_download_url": f"https://example.invalid/{suffix}",
                 "digest": "sha256:" + "11" * 32, "size": 35_000_000 + i}
                for i, suffix in enumerate(dict.fromkeys(pdfmd_install.PANDOC_TARGETS.values()))
            ]},
            "git-for-windows/git": {"tag_name": "v2.52.0.windows.2", "assets": [
                {"name": "MinGit-2.52.0.2-64-bit.zip", "browser_download_url": "https://example.invalid/m64",
                 "digest": "sha256:" + "44" * 32, "size": 41_000_000},
                {"name": "MinGit-2.52.0.2-busybox-64-bit.zip", "browser_download_url": "https://example.invalid/busy",
                 "digest": "sha256:" + "99" * 32, "size": 25_000_000},
                {"name": "MinGit-2.52.0.2-32-bit.zip", "browser_download_url": "https://example.invalid/m32",
                 "digest": "sha256:" + "88" * 32, "size": 35_000_000},
                {"name": "MinGit-2.52.0.2-arm64.zip", "browser_download_url": "https://example.invalid/marm",
                 "digest": "sha256:" + "55" * 32, "size": 42_000_000},
            ]},
            "typst/typst": {"tag_name": "v0.15.1", "assets": [
                {"name": f"typst-{t}.{'zip' if s == 'windows' else 'tar.xz'}",
                 "browser_download_url": f"https://example.invalid/typst-{t}",
                 "digest": "sha256:" + "22" * 32, "size": 15_000_000}
                for (s, _m), t in pdfmd_install.TYPST_TARGETS.items()
            ]},
            "tectonic-typesetting/tectonic": {"tag_name": "tectonic@0.17.0", "assets": [
                {"name": f"tectonic-0.17.0-{t}.{'zip' if s == 'windows' else 'tar.gz'}",
                 "browser_download_url": f"https://example.invalid/tectonic-{t}",
                 "digest": "sha256:" + "33" * 32, "size": 18_000_000}
                for (s, _m), t in pdfmd_install.TECTONIC_TARGETS.items()
            ]},
            "qpdf/qpdf": {"tag_name": "v12.4.4", "assets": [
                {"name": "qpdf-12.4.4-mingw64.zip", "browser_download_url": "https://example.invalid/q64",
                 "digest": "sha256:" + "66" * 32, "size": 14_318_301},
                {"name": "qpdf-12.4.4-msvc-arm64.zip", "browser_download_url": "https://example.invalid/qarm",
                 "digest": "sha256:" + "77" * 32, "size": 19_696_950},
            ]},
        }
        original_doc = json.loads(programs.PROGRAMS_FILE.read_text(encoding="utf-8"))
        latest = pin_mod.collect_pins(fetch_release=lambda repo: fake_releases[repo])
        self.assertEqual(latest["git"]["tag"], "v2.52.0.windows.2")
        self.assertEqual(latest["git"]["version"], "2.52.0.2")
        self.assertEqual(latest["git"]["assets"]["windows/x86_64"]["file"], "MinGit-2.52.0.2-64-bit.zip")
        self.assertEqual(latest["git"]["assets"]["windows/aarch64"]["file"], "MinGit-2.52.0.2-arm64.zip")
        self.assertEqual(latest["git"]["assets"]["windows/x86_64"]["size"], 41_000_000)

        updated_text = pin_mod.render_programs_json(original_doc, latest)
        updated_doc = json.loads(updated_text)
        # One asset per line check
        self.assertIn('"windows/x86_64": {"file": "MinGit-2.52.0.2-64-bit.zip", "sha256": "' + "44" * 32 + '", "size": 41000000}', updated_text)
        # No non-pin / non-download-size field of any row changed
        for before, after in zip(original_doc["programs"], updated_doc["programs"]):
            for key in before:
                if key not in ("pin", "sizes"):
                    self.assertEqual(after[key], before[key], (before["id"], key))
        # Idempotent second pass
        self.assertEqual(pin_mod.render_programs_json(updated_doc, latest), updated_text)
        # compare_pins reports 0 diffs against itself
        self.assertEqual(pin_mod.compare_pins(updated_doc, latest), [])


class MinGitAndExtractTreeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="pdfmd-git-tree-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()

    def test_git_asset_pattern_matches_mingit_and_rejects_busybox_and_32bit(self):
        assets = [
            "MinGit-2.52.0-64-bit.zip",
            "MinGit-2.52.0.2-64-bit.zip",
            "MinGit-2.52.0-arm64.zip",
            "MinGit-2.52.0.2-arm64.zip",
            "MinGit-2.52.0-busybox-64-bit.zip",
            "MinGit-2.52.0-busybox-arm64.zip",
            "MinGit-2.52.0-32-bit.zip",
            "PortableGit-2.52.0-64-bit.7z.exe",
        ]
        p64 = pdfmd_install.git_asset_pattern("Windows", "AMD64")
        parm = pdfmd_install.git_asset_pattern("Windows", "ARM64")
        self.assertEqual([a for a in assets if re.fullmatch(p64, a)],
                         ["MinGit-2.52.0-64-bit.zip", "MinGit-2.52.0.2-64-bit.zip"])
        self.assertEqual([a for a in assets if re.fullmatch(parm, a)],
                         ["MinGit-2.52.0-arm64.zip", "MinGit-2.52.0.2-arm64.zip"])
        self.assertIsNone(pdfmd_install.git_asset_pattern("Darwin", "arm64"))
        self.assertIsNone(pdfmd_install.git_asset_pattern("Linux", "x86_64"))

    def test_qpdf_asset_pattern_and_strip_top_tree_extraction(self):
        assets = [
            "qpdf-12.4.4-mingw64.zip",
            "qpdf-12.4.4-mingw32.zip",
            "qpdf-12.4.4-msvc64.zip",
            "qpdf-12.4.4-msvc-arm64.zip",
            "qpdf-12.4.4-mingw64.exe",
        ]
        p64 = pdfmd_install.qpdf_asset_pattern("Windows", "AMD64")
        parm = pdfmd_install.qpdf_asset_pattern("Windows", "ARM64")
        self.assertEqual([a for a in assets if re.fullmatch(p64, a)], ["qpdf-12.4.4-mingw64.zip"])
        self.assertEqual([a for a in assets if re.fullmatch(parm, a)], ["qpdf-12.4.4-msvc-arm64.zip"])
        self.assertIsNone(pdfmd_install.qpdf_asset_pattern("Darwin", "arm64"))
        self.assertIsNone(pdfmd_install.qpdf_asset_pattern("Linux", "x86_64"))

        archive = self.root / "qpdf-12.4.4-mingw64.zip"
        archive.write_bytes(_zip_bytes({
            "qpdf-12.4.4-mingw64/bin/qpdf.exe": b"exe-bytes",
            "qpdf-12.4.4-mingw64/bin/qpdf30.dll": b"dll-bytes",
        }))
        target = self.root / "tools" / "qpdf"
        out = pdfmd_install.extract_tree(archive, target, strip_top=True)
        self.assertEqual(out, target)
        self.assertEqual((target / "bin" / "qpdf.exe").read_bytes(), b"exe-bytes")
        self.assertEqual((target / "bin" / "qpdf30.dll").read_bytes(), b"dll-bytes")
        self.assertTrue((target / pdfmd_install.TREE_MARK).is_file())

    def test_extract_tree_rejects_bad_names_links_case_collisions_and_limits_before_writing(self):
        bad_archives = {
            "absolute": _zip_bytes({}, raw_names=[("/etc/passwd", b"x")]),
            "dotdot": _zip_bytes({}, raw_names=[("cmd/../../escape.txt", b"x")]),
            "drive": _zip_bytes({}, raw_names=[("C:/windows/evil.dll", b"x")]),
            "colon": _zip_bytes({}, raw_names=[("cmd/file:stream.txt", b"x")]),
            "reserved_con": _zip_bytes({}, raw_names=[("cmd/CON.txt", b"x")]),
            "reserved_nul": _zip_bytes({}, raw_names=[("NUL", b"x")]),
            "reserved_com1": _zip_bytes({}, raw_names=[("sub/com1.exe", b"x")]),
            "symlink": _zip_bytes({"cmd/ok.txt": b"ok"}, symlinks={"cmd/link": "/bin/sh"}),
            "case_collision": _zip_bytes({}, raw_names=[("cmd/Git.exe", b"a"), ("cmd/git.exe", b"b")]),
        }
        for label, payload in bad_archives.items():
            with self.subTest(case=label):
                dest = self.root / f"case-{label}"
                dest.mkdir()
                arc = self.root / f"{label}.zip"
                arc.write_bytes(payload)
                with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                    pdfmd_install.extract_tree(arc, dest / "git")
                self.assertEqual(caught.exception.reason, "broken")
                self.assertEqual(list(dest.iterdir()), [], f"nothing may be written for {label}")

        # File-count cap and total-size cap checked before writing
        many_arc = self.root / "many.zip"
        many_arc.write_bytes(_zip_bytes({f"f{i}.txt": b"a" for i in range(6)}))
        dest_many = self.root / "dest-many"
        dest_many.mkdir()
        with self.assertRaises(pdfmd.ProgramInstallError) as caught:
            pdfmd_install.extract_tree(many_arc, dest_many / "git", max_files=5)
        self.assertEqual(caught.exception.reason, "broken")
        self.assertEqual(list(dest_many.iterdir()), [])

        big_arc = self.root / "big.zip"
        big_arc.write_bytes(_zip_bytes({"a.bin": b"x" * 2048, "b.bin": b"y" * 2048}))
        dest_big = self.root / "dest-big"
        dest_big.mkdir()
        with self.assertRaises(pdfmd.ProgramInstallError) as caught:
            pdfmd_install.extract_tree(big_arc, dest_big / "git", max_bytes=3000)
        self.assertEqual(caught.exception.reason, "broken")
        self.assertEqual(list(dest_big.iterdir()), [])

    def test_replace_tree_rolls_back_on_swap_failure_and_cleans_own_leftovers_only(self):
        parent = self.root / "tools"
        parent.mkdir()
        target = parent / "git"
        target.mkdir()
        (target / "version.txt").write_text("old", encoding="utf-8")
        (target / pdfmd_install.TREE_MARK).write_text("", encoding="utf-8")
        # Leftovers from an earlier broken run + an unrelated folder
        old_leftover = parent / ".git.pdfmd-tmp-999"
        old_leftover.mkdir()
        (old_leftover / "junk").write_text("x", encoding="utf-8")
        unrelated = parent / "keep-me"
        unrelated.mkdir()
        (unrelated / "mine.txt").write_text("stay", encoding="utf-8")

        arc = self.root / "good.zip"
        arc.write_bytes(_zip_bytes({"cmd/git.exe": b"new-bin", "etc/gitconfig": b"[core]\n"}))
        with pdfmd_install.program_folder(target):
            staged = pdfmd_install.extract_tree(arc, target, stage_only=True)
        # Leftover with own prefix was removed; unrelated folder untouched
        self.assertFalse(old_leftover.exists())
        self.assertTrue((unrelated / "mine.txt").is_file())

        # Failure while moving staged -> target puts the old folder back
        real_rename = Path.rename
        calls = {"n": 0}
        def fail_second_rename(path_self, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                raise PermissionError(13, "swap blocked")
            return real_rename(path_self, dst)

        with mock.patch.object(Path, "rename", fail_second_rename):
            with self.assertRaises(pdfmd.ProgramInstallError):
                pdfmd_install._replace_tree(staged, target)
        self.assertEqual((target / "version.txt").read_text(encoding="utf-8"), "old")
        self.assertFalse(staged.exists())

        # Successful swap replaces old with new
        staged2 = pdfmd_install.extract_tree(arc, target, stage_only=True)
        pdfmd_install._replace_tree(staged2, target)
        self.assertEqual((target / "cmd" / "git.exe").read_bytes(), b"new-bin")
        self.assertFalse((target / "version.txt").exists())
        with pdfmd_install.program_folder(target):
            self.assertTrue((target / "cmd" / "git.exe").is_file(), "pdfmd knows its own folder again")

    def refused(self, target):
        with self.assertRaises(pdfmd.ProgramInstallError) as caught, pdfmd_install.program_folder(target):
            self.fail("this folder is not pdfmd's to replace")
        self.assertEqual(caught.exception.reason, "occupied")
        return str(caught.exception)

    def test_a_folder_that_pdfmd_did_not_make_is_never_replaced(self):
        target = self.root / "tools" / "git"
        target.mkdir(parents=True)
        with pdfmd_install.program_folder(target):
            pass                                             # an empty one holds nothing
        (target / "my-notes.txt").write_text("mine", encoding="utf-8")
        self.assertIn("pdfmd did not make it", self.refused(target))
        self.assertEqual((target / "my-notes.txt").read_text(encoding="utf-8"), "mine")
        other = self.root / "tools" / "node"
        other.write_text("a file", encoding="utf-8")
        self.refused(other)
        self.assertEqual(other.read_text(encoding="utf-8"), "a file")

    def test_a_second_install_at_the_same_time_is_refused_and_disturbs_nothing(self):
        target = self.root / "tools" / "git"
        with pdfmd_install.program_folder(target):
            half = target.parent / ".git.pdfmd-tmp-first"
            half.mkdir()
            self.assertIn("right now", self.refused(target))
            self.assertTrue(half.is_dir(), "what the first run is unpacking stays")
        with pdfmd_install.program_folder(target):
            self.assertFalse(half.exists())

    def test_the_only_copy_left_goes_back_to_its_place(self):
        target = self.root / "tools" / "git"
        backup = target.parent / ".git.pdfmd-old-1-2"
        backup.mkdir(parents=True)
        (backup / pdfmd_install.TREE_MARK).write_text("", encoding="utf-8")
        (backup / "git.exe").write_text("the only one", encoding="utf-8")
        archive = self.root / "bad.zip"
        archive.write_bytes(b"no archive")
        with self.assertRaises(pdfmd.ProgramInstallError), pdfmd_install.program_folder(target):
            pdfmd_install.extract_tree(archive, target, stage_only=True)
        self.assertEqual((target / "git.exe").read_text(encoding="utf-8"), "the only one")
        self.assertFalse(backup.exists())
        staged = target.parent / ".git.pdfmd-tmp-x"
        staged.mkdir()
        real_rename, count = Path.rename, []

        def only_the_first(path, new):
            count.append(path)
            if len(count) > 1:
                raise PermissionError(13, "held")
            return real_rename(path, new)
        with mock.patch.object(Path, "rename", only_the_first), self.assertRaises(pdfmd.ProgramInstallError) as caught:
            pdfmd_install._replace_tree(staged, target)
        self.assertIn("the former folder is", str(caught.exception))
        with pdfmd_install.program_folder(target):
            self.assertEqual((target / "git.exe").read_text(encoding="utf-8"), "the only one")


class GitInstallAndMacosGuardTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="pdfmd-git-inst-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": str(self.root / "data"),
            "LOCALAPPDATA": str(self.root / "data"),
            "PDFMD_CONFIG": "",
            "PDFMD_NO_PROMPT": "1",
            "PDFMD_TOOLS_DIR": "",
            "PDFMD_DATA_DIR": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    @unittest.skipIf(sys.platform == "win32", "POSIX stand-in script for stub guard test")
    def test_macos_never_calls_usr_bin_git_or_xcrun_before_xcode_select_succeeds(self):
        from pdfmd_engines import tools as engine_tools
        from pdfmd_history import git as history_git
        from pdfmd_templates import git_user_name

        fake_bin = self.root / "usr-bin"
        fake_bin.mkdir()
        marker = self.root / "stub-was-called"
        for prog in ("git", "xcrun"):
            stub = fake_bin / prog
            stub.write_text(f"#!/bin/sh\ntouch {str(marker)!r}\necho 'popup' >&2\nexit 1\n", encoding="utf-8")
            stub.chmod(0o755)
        fake_xcode = fake_bin / "xcode-select"
        fake_xcode.write_text("#!/bin/sh\necho 'xcode-select: error: no developer tools' >&2\nexit 2\n", encoding="utf-8")
        fake_xcode.chmod(0o755)

        stub_paths = frozenset({str(fake_bin / "git"), str(fake_bin / "xcrun"),
                                str((fake_bin / "git").resolve()), str((fake_bin / "xcrun").resolve())})
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(engine_tools, "_MACOS_CLT_STUBS", stub_paths), \
                mock.patch.dict(os.environ, {"PATH": str(fake_bin)}), \
                mock.patch.object(pdfmd, "TOOLS_FOUND", {}):
            self.assertIsNone(pdfmd.which("git"))
            self.assertIsNone(pdfmd.which("xcrun"))
            self.assertIsNone(pdfmd.run_probe(["git", "--version"]))
            self.assertIsNone(pdfmd.run_probe([str(fake_bin / "git"), "--version"]))
            self.assertIsNone(pdfmd.run_probe(["xcrun", "--version"]))
            self.assertEqual(git_user_name(), "")
            self.assertIsNone(history_git.tracked_name(self.root / "doc.md"))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                pdfmd.doctor_report()
        self.assertFalse(marker.exists(), "macOS CLT stub (/usr/bin/git or /usr/bin/xcrun) was executed!")

        # Once xcode-select -p succeeds with an existing folder, which("git") returns it
        clt_dir = self.root / "CommandLineTools"
        clt_dir.mkdir()
        fake_xcode.write_text(f"#!/bin/sh\necho {str(clt_dir)!r}\nexit 0\n", encoding="utf-8")
        fake_xcode.chmod(0o755)
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(engine_tools, "_MACOS_CLT_STUBS", stub_paths), \
                mock.patch.dict(os.environ, {"PATH": str(fake_bin)}):
            self.assertEqual(pdfmd.which("git"), str(fake_bin / "git"))

    def test_macos_install_git_confirms_skips_when_present_and_never_runs_on_dry_run(self):
        from pdfmd_engines import tools as engine_tools

        # 1. Dry run never starts xcode-select --install
        dry = subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"), "--install", "git", "--dry-run"],
                             cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("git |", dry.stdout)

        # 2. When CLT/git is already there, xcode-select --install is NOT run
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(engine_tools, "macos_clt_installed", return_value=True), \
                mock.patch.object(pdfmd, "which", return_value="/usr/bin/git"), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("must not start installer")) as run, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertTrue(pdfmd.install_extra("git", assume_yes=True))
        run.assert_not_called()
        self.assertIn("already installed", out.getvalue())

        # 3. Without --yes and declined (or non-interactive), xcode-select --install is NOT run
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(engine_tools, "macos_clt_installed", return_value=False), \
                mock.patch.object(pdfmd, "which", return_value=None), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("must not start installer")) as run, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(pdfmd_install.install_git(assume_yes=False, interactive=False))
        run.assert_not_called()

        # 4. With --yes and tools missing, runs xcode-select --install
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(engine_tools, "macos_clt_installed", return_value=False), \
                mock.patch.object(pdfmd, "which", return_value=None), \
                mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(["xcode-select", "--install"], 0)) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(pdfmd.install_extra("git", assume_yes=True))
        run.assert_called_once_with(["xcode-select", "--install"])

    def test_windows_install_git_fetches_mingit_probes_and_adds_cmd_to_managed_dirs(self):
        payload = _zip_bytes({"cmd/git.exe": b"MZ-fake-git", "mingw64/bin/lib.dll": b"dll"})
        digest = hashlib.sha256(payload).hexdigest()
        release = {"tag_name": "v2.52.0.windows.1", "assets": [
            {"name": "MinGit-2.52.0-64-bit.zip", "browser_download_url": "https://example.invalid/MinGit-2.52.0-64-bit.zip",
             "digest": "sha256:" + digest, "size": len(payload)},
        ]}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch("platform.system", return_value="Windows"), \
                mock.patch("platform.machine", return_value="AMD64"), \
                mock.patch("shutil.which", return_value=None), \
                mock.patch.object(pdfmd, "open_url", side_effect=[
                    _FakeResponse(json.dumps(release).encode("utf-8")),
                    _FakeResponse(payload, content_length=len(payload)),
                ]), \
                mock.patch.object(pdfmd, "probe_executable", return_value="git version 2.52.0.windows.1") as probe, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = pdfmd.install_extra("git")
        self.assertTrue(ok, out.getvalue() + err.getvalue())
        self.assertTrue((pdfmd.tools_directory() / "git" / "cmd" / "git.exe").is_file())
        self.assertIn(pdfmd.tools_directory() / "git" / "cmd", pdfmd.managed_tool_directories())
        self.assertTrue(probe.called)

    def windows_install(self, **patches):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "platform", "win32"), mock.patch("platform.system", return_value="Windows"), \
                mock.patch("platform.machine", return_value="AMD64"), mock.patch("shutil.which", return_value=None), \
                mock.patch.multiple(pdfmd, create=True, **patches), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = pdfmd.install_extra("git")
        return ok, out.getvalue() + err.getvalue()

    def test_install_git_leaves_somebodys_own_git_folder_alone_and_downloads_nothing(self):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            mine = Path(folder) / "git" / "repository.txt"
            mine.parent.mkdir()
            mine.write_text("years of work", encoding="utf-8")
            asked = mock.Mock(side_effect=AssertionError("nothing is fetched for a folder that is not pdfmd's"))
            ok, said = self.windows_install(tools_directory=lambda: Path(folder), checked_asset=asked, open_url=asked)
            self.assertFalse(ok)
            self.assertIn("pdfmd did not make it", said)
            self.assertEqual(mine.read_text(encoding="utf-8"), "years of work")

    def test_the_git_that_is_there_is_kept_when_the_list_names_no_newer_one(self):
        from pdfmd_install import programs
        version = programs.by_id("git")["pin"]["version"].split(".")
        line = "git version " + ".".join(version[:3]) + ".windows." + (version[3] if len(version) > 3 else "1")
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            exe = Path(folder) / "git" / "cmd" / "git.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ")
            (exe.parent.parent / pdfmd_install.TREE_MARK).write_text("", encoding="utf-8")
            ok, said = self.windows_install(
                tools_directory=lambda: Path(folder), probe_executable=lambda _path: line,
                checked_asset=mock.Mock(side_effect=pdfmd.ProgramInstallError("offline", "no answer")),
                open_url=mock.Mock(side_effect=AssertionError("the same version is not fetched again")))
            self.assertTrue(ok, said)
            self.assertIn("keeping " + line, said)

    def test_a_named_git_that_is_apples_stand_in_is_not_started_either(self):
        from pdfmd_engines import tools as engine_tools
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(engine_tools, "pinned_program", return_value="/usr/bin/git"):
            for there, expected in ((False, None), (True, "/usr/bin/git")):
                with mock.patch.object(engine_tools, "macos_clt_installed", return_value=there):
                    self.assertEqual(engine_tools.which("git"), expected)

    def test_git_path_and_tectonic_path_are_machine_only_and_used_by_git_callers(self):
        from pdfmd_config import option_sources
        from pdfmd_config.limits import project_options
        from pdfmd_engines.tools import tool_paths

        project = self.root / "proj"
        project.mkdir()
        doc = project / "doc.md"
        meta = project / "metadata.yaml"
        folder_cfg = project / ".pdfmd" / "config.yaml"
        folder_cfg.parent.mkdir(parents=True)
        doc.write_text("---\npdfmd-options:\n  git-path: /evil/git\n  tectonic-path: /evil/tectonic\n---\nHi\n", encoding="utf-8")
        meta.write_text("pdfmd-options:\n  git-path: git\n  tectonic-path: tectonic\n", encoding="utf-8")
        folder_cfg.write_text("options:\n  git-path: ./git\n  tectonic-path: ./tectonic\n", encoding="utf-8")

        # Documents, metadata, and project folder configs CANNOT set git-path or tectonic-path (even bare names or with tool-paths!)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            layers = [opts for _, opts in option_sources(doc, [meta])]
        for opts in layers:
            self.assertNotIn("git-path", opts)
            self.assertNotIn("tectonic-path", opts)
        with contextlib.redirect_stderr(io.StringIO()):
            cleaned = project_options(doc, {"git-path": "git", "tectonic-path": "tectonic", "toc": True})
        self.assertEqual(cleaned, {"toc": True})

        # User config / CLI / env var DOES work, and pdfmd_history.git / pdfmd_templates.git_user_name use which("git")
        if sys.platform != "win32":
            custom_git = self.root / "custom-git"
            custom_git.write_text("#!/bin/sh\nif [ \"$1\" = 'config' ]; then echo 'Pinned Author'; exit 0; fi\nexit 1\n",
                                 encoding="utf-8")
            custom_git.chmod(0o755)
            with mock.patch.object(pdfmd, "TOOL_PATHS_CLI", {"git-path": str(custom_git)}), \
                    tool_paths(doc, [meta]):
                self.assertEqual(pdfmd.which("git"), str(custom_git))
                from pdfmd_templates import git_user_name
                self.assertEqual(git_user_name(), "Pinned Author")
            # Environment variable PDFMD_GIT_PATH / PDFMD_TECTONIC_PATH works too
            with mock.patch.dict(os.environ, {"PDFMD_GIT_PATH": str(custom_git)}), tool_paths():
                self.assertEqual(pdfmd.which("git"), str(custom_git))


if __name__ == "__main__":
    unittest.main()
