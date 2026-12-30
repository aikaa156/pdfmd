"""Automatic and explicit server-side version keeping in `.backups/`:
periodic pre-save copies (`history-minutes`), pre-build copies (`history-before-build`),
`POST /api/history`, `keeps.failed`, containment, retention safety, concurrency and edge cases."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)
from env_support import can_symlink  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

import pdfmd  # noqa: E402
from pdfmd_mdz import FOREIGN, HELD, workspace  # noqa: E402
from pdfmd_serve import Core  # noqa: E402
from pdfmd_serve.commands import serve_core, unsaved_place  # noqa: E402
from pdfmd_serve.unsaved import new_folder  # noqa: E402

IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0

FAKE_BUILD = r"""
import json, sys
from pathlib import Path
source = Path(sys.argv[-1])
out = source.with_suffix(".pdf")
out.write_bytes(b"%PDF-1.4\n")
print(json.dumps({"api": 1, "status": "ok", "outputs": [{"format": "pdf", "path": str(out)}], "warnings": [], "error": None}))
"""


class KeepFixture(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="pdfmd-keep-")
        self.addCleanup(holder.cleanup)
        self.base = Path(holder.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.cfg = self.base / "cfg"
        self.env = {
            key: value for key, value in os.environ.items()
            if key not in (HELD, FOREIGN, "TEXINPUTS", "GIT_DIR", "GIT_WORK_TREE")
        }
        self.env.update({
            "HOME": str(self.base / "home"),
            "USERPROFILE": str(self.base / "home"),
            "XDG_CONFIG_HOME": str(self.cfg),
            "APPDATA": str(self.cfg),
            "XDG_DATA_HOME": str(self.base / "data"),
            "LOCALAPPDATA": str(self.base / "data"),
            "XDG_CACHE_HOME": str(self.base / "cache"),
            "PDFMD_CONFIG": str(self.cfg / "pdfmd" / "config.yaml"),
            "PDFMD_NO_PROMPT": "1",
        })
        (self.base / "home").mkdir()
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        pdfmd.load_config.cache_clear()
        pdfmd.folder_walk.cache_clear()
        self.addCleanup(pdfmd.load_config.cache_clear)
        self.addCleanup(pdfmd.folder_walk.cache_clear)

    def write_config(self, text: str) -> Path:
        path = self.cfg / "pdfmd" / "config.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        pdfmd.load_config.cache_clear()
        return path

    def make(self, name: str, content: str | bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_bytes(content.encode("utf-8"))           # no \r\n on Windows
        return path

    def serve(self, folder: Path | None = None, *, fake_build: bool = False) -> Core:
        core = serve_core(folder or self.root)
        self.addCleanup(core.close)
        if fake_build:
            script = self.base / "fake_build.py"
            script.write_text(FAKE_BUILD, encoding="utf-8")
            core.build_command = lambda source, engine="", **kw: [sys.executable, str(script), str(source)]
        return core

    def backups_of(self, folder: Path | None = None) -> list[Path]:
        bdir = (folder or self.root) / ".backups"
        if not bdir.is_dir():
            return []
        return sorted(p for p in bdir.iterdir() if p.is_file() and not p.name.endswith(".hst") and p.name != ".gitignore")

    def save_text(self, core: Core, name: str, text: str, **extra) -> tuple[int, dict]:
        st, got = core.handle("GET", f"/api/file?path={name}")
        self.assertEqual(st, 200, got)
        return core.handle("PUT", "/api/file", {"path": name, "text": text, "hash": got["hash"], **extra})


class SaveSnapshots(KeepFixture):
    def test_first_save_keeps_copy_and_respects_history_minutes(self):
        self.make("report.md", "# Title\n\nOriginal.\n")
        core = self.serve()

        t0 = datetime(2026, 12, 30, 10, 0, 0)
        with mock.patch("pdfmd_history.keep._now", return_value=t0):
            st, ans = self.save_text(core, "report.md", "# Title\n\nEdit 1.\n")
        self.assertEqual(st, 200, ans)
        self.assertIsNone(ans["keeps"]["failed"])
        copies = self.backups_of()
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), b"# Title\n\nOriginal.\n")

        # 5 minutes later (< 15): no new copy
        t1 = t0 + timedelta(minutes=5)
        with mock.patch("pdfmd_history.keep._now", return_value=t1):
            st, ans = self.save_text(core, "report.md", "# Title\n\nEdit 2.\n")
        self.assertEqual(st, 200, ans)
        self.assertEqual(len(self.backups_of()), 1)

        # 16 minutes later (> 15) and disk differs from newest: keeps Edit 2
        t2 = t0 + timedelta(minutes=16)
        with mock.patch("pdfmd_history.keep._now", return_value=t2):
            st, ans = self.save_text(core, "report.md", "# Title\n\nEdit 3.\n")
        self.assertEqual(st, 200, ans)
        copies = self.backups_of()
        self.assertEqual(len(copies), 2)
        self.assertEqual(copies[-1].read_bytes(), b"# Title\n\nEdit 2.\n")

        # 40 minutes later, but disk reverted to match newest copy: no new copy
        self.make("report.md", "# Title\n\nEdit 2.\n")
        t3 = t0 + timedelta(minutes=40)
        with mock.patch("pdfmd_history.keep._now", return_value=t3):
            st, ans = self.save_text(core, "report.md", "# Title\n\nEdit 4.\n")
        self.assertEqual(st, 200, ans)
        self.assertEqual(len(self.backups_of()), 2)

    def test_history_minutes_zero_and_negative(self):
        self.make("report.md", "# One\n")
        self.write_config("options:\n  history-minutes: 0\n")
        core = self.serve()
        st, ans = self.save_text(core, "report.md", "# Two\n")
        self.assertEqual(st, 200, ans)
        self.assertEqual(self.backups_of(), [])

        self.write_config("options:\n  history-minutes: -1\n")
        st, ans = self.save_text(core, "report.md", "# Three\n")
        self.assertEqual(st, 200, ans)
        self.assertEqual(len(self.backups_of()), 1)
        self.assertEqual(self.backups_of()[0].read_bytes(), b"# Two\n")

        # Immediate second save still keeps a copy because minutes < 0
        st, ans = self.save_text(core, "report.md", "# Four\n")
        self.assertEqual(st, 200, ans)
        self.assertEqual(len(self.backups_of()), 2)

    def test_settings_are_read_from_user_config_only(self):
        self.make(".pdfmd/config.yaml", "options:\n  history-minutes: 0\n  history-before-build: false\n")
        self.make("report.md", "---\ntitle: T\npdfmd-options:\n  history-minutes: 0\n  history-before-build: false\n---\n\nBody.\n")
        core = self.serve()
        st, hist = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, hist)
        self.assertEqual(hist["keeps"]["minutes"], 15)
        self.assertTrue(hist["keeps"]["beforeBuild"])
        self.assertTrue(hist["keeps"]["copies"])
        st, _ = self.save_text(core, "report.md", "---\ntitle: T\npdfmd-options:\n  history-minutes: 0\n  history-before-build: false\n---\n\nEdited.\n")
        self.assertEqual(st, 200)
        self.assertEqual(len(self.backups_of()), 1)

    def test_save_writes_file_only_once_and_conflict_keeps_nothing(self):
        self.make("report.md", "# Start\n")
        core = self.serve()
        writes = []
        orig = core.write_bytes

        def spy(path, data):
            writes.append(path)
            return orig(path, data)

        core.write_bytes = spy
        st, got = core.handle("GET", "/api/file?path=report.md")
        self.assertEqual(st, 200)

        # External program changes the file meanwhile -> 409 conflict keeps NOTHING
        self.make("report.md", "# External\n")
        st, refused = core.handle("PUT", "/api/file", {"path": "report.md", "text": "# Mine\n", "hash": got["hash"]})
        self.assertEqual(st, 409, refused)
        self.assertEqual(refused["code"], "conflict")
        self.assertEqual(self.backups_of(), [])
        self.assertEqual(writes, [])

        # Valid save writes report.md exactly ONCE
        st, ans = self.save_text(core, "report.md", "# Saved\n")
        self.assertEqual(st, 200, ans)
        self.assertEqual(writes, [self.root / "report.md"])
        self.assertEqual(len(self.backups_of()), 1)
        self.assertEqual(self.backups_of()[0].read_bytes(), b"# External\n")

    def test_save_keeps_non_utf8_and_crlf_byte_for_byte(self):
        raw_cp1251 = "# \xcf\xf0\xe8\xe2\xe5\xf2\r\n\r\n\xd2\xe5\xea\xf1\xf2\r\n".encode("latin-1")
        self.make("ru.md", raw_cp1251)
        core = self.serve()
        st, got = core.handle("GET", "/api/file?path=ru.md&encoding=windows-1251")
        self.assertEqual(st, 200, got)
        st, saved = core.handle("PUT", "/api/file", {
            "path": "ru.md", "text": got["text"] + "More\n",
            "hash": got["hash"], "convertEncoding": "utf-8", "convertLineEnding": "lf",
        })
        self.assertEqual(st, 200, saved)
        copies = self.backups_of()
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), raw_cp1251)

        # Windows CRLF file converted to LF keeps original CRLF copy byte-for-byte
        raw_crlf = b"# Win\r\n\r\nLine 1\r\nLine 2\r\n"
        self.make("win.md", raw_crlf)
        st, got = core.handle("GET", "/api/file?path=win.md")
        st, saved = core.handle("PUT", "/api/file", {
            "path": "win.md", "text": "# Win\n\nLine 1\nLine 2\n",
            "hash": got["hash"], "convertLineEnding": "lf",
        })
        self.assertEqual(st, 200, saved)
        win_copies = [p for p in self.backups_of() if p.name.startswith("win.")]
        self.assertEqual(len(win_copies), 1)
        self.assertEqual(win_copies[0].read_bytes(), raw_crlf)


class ExplicitKeepRoute(KeepFixture):
    def test_post_history_keeps_and_deduplicates(self):
        self.make("report.md", "# Alpha\n\nFirst draft.\n")
        core = self.serve()
        st, ans = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, ans)
        self.assertTrue(ans["kept"])
        self.assertEqual(ans["path"], "report.md")
        self.assertIsNone(ans["keeps"]["failed"])
        ver = ans["version"]
        self.assertTrue(ver["id"].startswith("copy:.backups/report."))
        self.assertEqual(ver["source"], "copy")
        self.assertTrue(ver["text"])
        self.assertEqual(ver["change"], {"what": "first", "heading": None})

        # Unchanged disk -> kept: False with same newest version
        st, again = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, again)
        self.assertFalse(again["kept"])
        self.assertEqual(again["version"]["id"], ver["id"])
        self.assertEqual(len(self.backups_of()), 1)

        # Disk changed -> kept: True with new version and change summary
        self.make("report.md", "# Alpha\n\nFirst draft.\n\n## Methods\n\nDetails.\n")
        st, second = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, second)
        self.assertTrue(second["kept"])
        self.assertNotEqual(second["version"]["id"], ver["id"])
        self.assertEqual(second["version"]["change"], {"what": "added", "heading": "Methods"})
        self.assertEqual(len(self.backups_of()), 2)

    def test_post_history_keeps_the_text_of_an_open_window(self):
        path = self.root / "report.md"
        self.make("report.md", "")
        path.write_bytes(b"\xef\xbb\xbf# Alpha\r\n\r\nOn the disk.\r\n")
        core = self.serve()
        st, ans = core.handle("POST", "/api/history", {"path": "report.md", "text": "# Alpha\n\nIn the window \u00e9.\n"})
        self.assertEqual(st, 200, ans)
        self.assertTrue(ans["kept"])
        self.assertEqual([p.read_bytes() for p in self.backups_of()], [b"\xef\xbb\xbf# Alpha\r\n\r\nIn the window \xc3\xa9.\r\n"])
        self.assertEqual(path.read_bytes(), b"\xef\xbb\xbf# Alpha\r\n\r\nOn the disk.\r\n", "the file is not written")
        st, text = core.handle("GET", "/api/history/text?path=report.md&id=" + quote(ans["version"]["id"]), None)
        self.assertEqual((st, text["text"].replace("\r\n", "\n").lstrip("\ufeff")), (200, "# Alpha\n\nIn the window \u00e9.\n"))
        st, again = core.handle("POST", "/api/history", {"path": "report.md", "text": "# Alpha\n\nIn the window \u00e9.\n"})
        self.assertEqual((st, again["kept"]), (200, False))
        for bad in (5, ["a"], "half \ud800"):
            st, ans = core.handle("POST", "/api/history", {"path": "report.md", "text": bad})
            self.assertEqual((st, ans["code"]), (400, "text"), bad)
        self.assertEqual(len(self.backups_of()), 1)

    def test_post_history_works_when_automatic_keeping_off_and_refuses_binary(self):
        self.write_config("options:\n  history-minutes: 0\n  history-before-build: false\n  backup:\n    keep: 0\n")
        self.make("report.md", "# Manual\n")
        self.make("pic.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        core = self.serve()

        st, ans = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, ans)
        self.assertTrue(ans["kept"])
        self.assertEqual(len(self.backups_of()), 1)

        st, err = core.handle("POST", "/api/history", {"path": "pic.png"})
        self.assertEqual(st, 415, err)
        self.assertEqual(err["code"], "binary")

        st, err = core.handle("POST", "/api/history", {"path": "missing.md"})
        self.assertEqual(st, 404, err)

    def test_post_history_non_utf8_and_non_ascii_names(self):
        raw = b"caf\xe9\r\n"
        self.make("отчёт — résumé.md", raw)
        core = self.serve()
        st, ans = core.handle("POST", "/api/history", {"path": "отчёт — résumé.md"})
        self.assertEqual(st, 200, ans)
        self.assertTrue(ans["kept"])
        self.assertFalse(ans["version"]["text"])
        self.assertIsNone(ans["version"]["change"])
        copies = self.backups_of()
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), raw)

        st, again = core.handle("POST", "/api/history", {"path": "отчёт — résumé.md"})
        self.assertEqual(st, 200, again)
        self.assertFalse(again["kept"])


class BuildSnapshots(KeepFixture):
    def test_pre_build_keeps_document_and_parts_and_respects_toggle(self):
        self.make("report.md", "---\ntitle: Book\npdfmd-options:\n  parts: auto\n---\n")
        self.make("parts/01-intro.md", "# Intro\n\nPart one.\n")
        self.make("parts/02-end.md", "# End\n\nPart two.\n")
        core = self.serve(fake_build=True)

        st, ans = core.handle("POST", "/api/build", {"file": "report.md"})
        self.assertEqual(st, 202, ans)
        self.assertIsNone(ans["keeps"]["failed"])
        end = list(core.find_job(ans["job"]).events())[-1][2]
        self.assertTrue(end["ok"], end)
        self.assertIsNone(end["keeps"]["failed"])

        self.assertEqual(len(self.backups_of(self.root)), 1)
        self.assertEqual(len(self.backups_of(self.root / "parts")), 2)

        # Second build without edits keeps no extra copies
        st, ans2 = core.handle("POST", "/api/build", {"file": "report.md"})
        self.assertEqual(st, 202, ans2)
        list(core.find_job(ans2["job"]).events())
        self.assertEqual(len(self.backups_of(self.root)), 1)
        self.assertEqual(len(self.backups_of(self.root / "parts")), 2)

        # Edit one part only -> only that part gets a new copy
        self.make("parts/01-intro.md", "# Intro\n\nRevised part one.\n")
        st, ans3 = core.handle("POST", "/api/build", {"file": "report.md"})
        self.assertEqual(st, 202, ans3)
        list(core.find_job(ans3["job"]).events())
        self.assertEqual(len(self.backups_of(self.root)), 1)
        self.assertEqual(len(self.backups_of(self.root / "parts")), 3)

        # With history-before-build: false, nothing kept before build
        self.write_config("options:\n  history-before-build: false\n")
        self.make("parts/02-end.md", "# End\n\nEdited with off.\n")
        st, ans4 = core.handle("POST", "/api/build", {"file": "report.md"})
        self.assertEqual(st, 202, ans4)
        list(core.find_job(ans4["job"]).events())
        self.assertEqual(len(self.backups_of(self.root / "parts")), 3)

    def test_build_with_backup_enabled_keeps_one_copy_not_two(self):
        self.make("report.md", "---\ntitle: One Copy\npdfmd-options:\n  backup: true\n  stamp: {enabled: true, store: file}\n---\n\n# Hi\n\nHello.\n")
        core = self.serve()
        st, ans = core.handle("POST", "/api/build", {"file": "report.md", "engine": "inkmd"})
        self.assertEqual(st, 202, ans)
        end = list(core.find_job(ans["job"]).events())[-1][2]
        self.assertTrue(end["ok"], end)
        self.assertEqual(len(self.backups_of()), 1)

    def test_api_build_and_api_put_keep_versions_with_pure_json_stdout(self):
        self.make("report.md", "# Via API\n\nHello.\n")
        env_with_prompt = {k: v for k, v in self.env.items() if k != "PDFMD_NO_PROMPT"}
        # Even without PDFMD_NO_PROMPT, notice-backup-folder must not pollute JSON stdout
        done_get = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), "--api", "GET", "/api/file?path=report.md"],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", env=env_with_prompt,
        )
        self.assertEqual(done_get.returncode, 0, done_get.stderr)
        got = json.loads(done_get.stdout)

        done_put = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), "--api", "PUT", "/api/file",
             json.dumps({"path": "report.md", "text": "# Via API\n\nUpdated.\n", "hash": got["hash"]})],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", env=env_with_prompt,
        )
        self.assertEqual(done_put.returncode, 0, done_put.stderr)
        saved = json.loads(done_put.stdout)
        self.assertIsNone(saved["keeps"]["failed"])
        self.assertEqual(len(self.backups_of()), 1)

        done_build = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), "--api", "POST", "/api/build",
             json.dumps({"file": "report.md", "engine": "inkmd"})],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", env=env_with_prompt,
        )
        self.assertEqual(done_build.returncode, 0, done_build.stderr)
        built = json.loads(done_build.stdout)
        self.assertTrue(built["ok"], built)
        self.assertIsNone(built["keeps"]["failed"])
        self.assertEqual(len(self.backups_of()), 2)

    def test_terminal_pdfmd_does_not_use_studio_history_settings(self):
        doc = self.make("report.md", "# Plain\n\nTerminal build.\n")
        done = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), "--engine=inkmd", str(doc)],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", env=self.env,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.backups_of(), [])


class FailureHandlingAndRecovery(KeepFixture):
    @unittest.skipIf(IS_ROOT or os.name == "nt", "needs POSIX non-root chmod")
    def test_readonly_backups_dir_does_not_stop_save_or_build_and_recovers(self):
        self.make("report.md", "# Before\n")
        bdir = self.root / ".backups"
        bdir.mkdir()
        os.chmod(bdir, 0o500)
        self.addCleanup(lambda: os.chmod(bdir, 0o700) if bdir.exists() else None)
        core = self.serve(fake_build=True)

        # Save goes on and reports keeps.failed
        st, saved = self.save_text(core, "report.md", "# After save\n")
        self.assertEqual(st, 200, saved)
        self.assertEqual((self.root / "report.md").read_text(encoding="utf-8"), "# After save\n")
        self.assertEqual(saved["keeps"]["failed"]["code"], "permission")
        self.assertTrue(saved["keeps"]["failed"]["message"])

        # GET /api/history reports keeps.failed
        st, hist = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, hist)
        self.assertEqual(hist["keeps"]["failed"]["code"], "permission")

        # Build goes on and reports keeps.failed
        st, built = core.handle("POST", "/api/build", {"file": "report.md"})
        self.assertEqual(st, 202, built)
        self.assertEqual(built["keeps"]["failed"]["code"], "permission")
        end = list(core.find_job(built["job"]).events())[-1][2]
        self.assertTrue(end["ok"], end)
        self.assertEqual(end["keeps"]["failed"]["code"], "permission")

        # POST /api/history reports failure cleanly and records keeps.failed
        st, err = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 403, err)
        self.assertEqual(err["code"], "permission")
        self.assertEqual(err["keeps"]["failed"]["code"], "permission")

        # Fix permissions -> next save works and clears keeps.failed to null
        os.chmod(bdir, 0o700)
        st, saved2 = self.save_text(core, "report.md", "# After fix\n")
        self.assertEqual(st, 200, saved2)
        self.assertIsNone(saved2["keeps"]["failed"])
        self.assertEqual(len(self.backups_of()), 1)

        st, hist2 = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, hist2)
        self.assertIsNone(hist2["keeps"]["failed"])

    def test_backups_as_regular_file_and_enospc_and_outside_symlink(self):
        self.make("report.md", "# Text\n")
        # 1. .backups is a regular file
        self.make(".backups", "not a folder")
        core = self.serve()
        st, saved = self.save_text(core, "report.md", "# Edited 1\n")
        self.assertEqual(st, 200, saved)
        self.assertEqual(saved["keeps"]["failed"]["code"], "not_a_folder")
        self.assertEqual((self.root / "report.md").read_text(encoding="utf-8"), "# Edited 1\n")
        (self.root / ".backups").unlink()

        # 2. Disk full (ENOSPC)
        with mock.patch("pdfmd_history.record.write_snapshot", side_effect=OSError(28, "No space left on device")):
            st, saved = self.save_text(core, "report.md", "# Edited 2\n")
        self.assertEqual(st, 200, saved)
        self.assertEqual(saved["keeps"]["failed"]["code"], "no_space")
        self.assertEqual((self.root / "report.md").read_text(encoding="utf-8"), "# Edited 2\n")

        # 3. Symlink leaving the project
        if (self.root / ".backups").is_dir():
            shutil.rmtree(self.root / ".backups")
        if can_symlink():
            outside = self.base / "outside"
            outside.mkdir()
            (self.root / ".backups").symlink_to(outside)
            st, saved = self.save_text(core, "report.md", "# Edited 3\n")
            self.assertEqual(st, 200, saved)
            self.assertEqual(saved["keeps"]["failed"]["code"], "outside")
            self.assertEqual(list(outside.iterdir()), [])
            (self.root / ".backups").unlink()

        # 4. Works again -> keeps.failed becomes None
        st, saved = self.save_text(core, "report.md", "# Edited 4\n")
        self.assertEqual(st, 200, saved)
        self.assertIsNone(saved["keeps"]["failed"])
        self.assertEqual(len(self.backups_of()), 1)


class RetentionAndSafety(KeepFixture):
    def test_history_keep_clears_automatic_copies_only_and_none_when_the_list_is_unreadable(self):
        self.write_config("options:\n  history-minutes: -1\n  history-keep: 2\n  backup:\n    keep: 1\n")
        self.make("report.md", "# v0\n")
        named = self.make(".backups/report.md.submitted.bak", "# submitted\n")
        own = [self.make(f".backups/{name}", f"# {name}\n") for name in ("report.20260101-100000.md.bak", "report.md.20260102-100000.bak",
                                                                          "report_20260103-100000.md")]
        core = self.serve()

        for idx in range(1, 5):
            st, ans = self.save_text(core, "report.md", f"# v{idx}\n")
            self.assertEqual(st, 200, ans)

        names = [p.name for p in self.backups_of()]
        self.assertIn(named.name, names, "person's named copy must never be pruned")
        for path in own:
            self.assertIn(path.name, names, "a copy of the person's, or of an older pdfmd, stays")
        self.assertEqual(sorted(p.read_text(encoding="utf-8") for p in self.automatic()), ["# v2\n", "# v3\n"])       # two of one second do not sort by name

        # If listing backup dir fails, nothing is pruned
        if not IS_ROOT and os.name != "nt":
            bdir = self.root / ".backups"
            os.chmod(bdir, 0o300)  # write+exec, no read
            self.addCleanup(lambda: os.chmod(bdir, 0o700))
            st, ans = self.save_text(core, "report.md", "# v5\n")
            self.assertEqual(st, 200, ans)
            self.assertIsNotNone(ans["keeps"]["failed"])
            os.chmod(bdir, 0o700)
            self.assertIn(named.name, [p.name for p in self.backups_of()])
            self.assertEqual(len(self.backups_of()), 6)

    def automatic(self):
        return [p for p in self.backups_of() if p.name.endswith(".auto.bak")]

    def test_the_person_is_told_once_when_a_fifth_is_left(self):
        self.write_config("options:\n  history-minutes: -1\n  history-keep: 5\n")
        self.make("report.md", "# v0\n")
        core = self.serve()
        told = []
        for idx in range(1, 9):
            st, ans = self.save_text(core, "report.md", f"# v{idx}\n")
            self.assertEqual(st, 200, ans)
            told.append(ans["keeps"]["warning"])
        self.assertEqual([i for i, w in enumerate(told, 1) if w], [4], "the fourth of five, and never again")
        self.assertEqual({k: told[3][k] for k in ("file", "count", "limit")}, {"file": "report.md", "count": 4, "limit": 5})
        self.assertIn("4 of 5", told[3]["message"])
        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(listed["keeps"]["automatic"], {"count": 5, "limit": 5, "near": True})

    def test_the_limits_from_the_setup(self):
        from pdfmd_history import keep
        for options, limits, first in (("", (50, 20), 40), ("  history-keep: 10\n  history-warn-percent: 50\n", (10, 50), 5),
                                       ("  history-keep: -1\n", (-1, 20), None), ("  history-warn-percent: 0\n", (50, 0), None),
                                       ("  history-keep: 1\n", (1, 20), 1), ("  history-keep: many\n", (50, 20), 40)):
            with self.subTest(options=options):
                self.write_config("options:\n  history-minutes: -1\n" + options)
                self.assertEqual(keep.history_limits(), limits)
                self.assertEqual(keep._warns_from(*limits), first)
        self.write_config("options:\n  history-minutes: -1\n  history-keep: 0\n")
        self.make("report.md", "# v0\n")
        core = self.serve()
        self.assertEqual(self.save_text(core, "report.md", "# v1\n")[0], 200)
        self.assertEqual(self.backups_of(), [])
        self.assertFalse(core.handle("GET", "/api/history?path=report.md")[1]["keeps"]["copies"])

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_automatic_copies_stay_out_of_git(self):
        def untracked():
            return subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=self.root, capture_output=True, text=True, encoding="utf-8").stdout
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, capture_output=True)
        self.write_config("options:\n  history-git: off\n  history-minutes: -1\n")
        self.make("report.md", "# v0\n")
        self.make("part/other.md", "# v0\n")
        self.make("part/.backups/other.md.submitted.bak", "# mine\n")
        core = self.serve()
        for name in ("report.md", "part/other.md"):
            self.assertEqual(self.save_text(core, name, "# v1\n")[0], 200)
        said = untracked()
        self.assertNotIn(".auto.bak", said)
        self.assertNotIn(".gitignore", said)
        self.assertIn("other.md.submitted.bak", said, "a copy that was there is still the person's to commit")
        # a rule of the person's own stays as it is
        rules = self.root / ".backups" / ".gitignore"
        rules.write_text("# mine\n", encoding="utf-8")
        self.assertEqual(self.save_text(core, "report.md", "# v2\n")[0], 200)
        self.assertEqual(rules.read_text(encoding="utf-8"), "# mine\n")


class NothingIsLostByAName(KeepFixture):
    """What a reviewer found in the first form of this: names, settings and rights that cost a save or a version."""

    def automatic(self, folder=".backups"):
        return sorted(p for p in (self.root / folder).glob("*.auto.bak"))

    def saves(self, core, name, texts, hours=1, start=datetime(2026, 12, 30, 1, 0, 0)):
        for idx, text in enumerate(texts):
            when = start + timedelta(hours=hours * idx)
            with mock.patch("pdfmd_history.keep._now", return_value=when), \
                 mock.patch("pdfmd_history.keep._monotonic", return_value=1e9 + 3600 * hours * idx):
                st, ans = self.save_text(core, name, text)
            self.assertEqual(st, 200, ans)
        return ans

    def test_a_wrong_backup_setting_never_stops_a_save_or_a_build(self):
        for wrong, code in (("keep: banana", "backup_setting"), ("format: '%Y'", None)):        # an automatic copy needs no format
            with self.subTest(wrong=wrong):
                head = f"---\npdfmd-options:\n  backup:\n    {wrong}\n---\n"
                self.make("report.md", head + "# Old\n")
                core = self.serve()
                self.assertEqual(core.handle("GET", "/api/history?path=report.md")[0], 200)
                self.assertEqual(core.handle("POST", "/api/history", {"path": "report.md"})[0], 400)
                from pdfmd_serve import history as serve_history
                self.assertEqual((serve_history.keep_before_build(core, self.root / "report.md")["failed"] or {}).get("code"), code)
                st, ans = self.save_text(core, "report.md", "# The correction\n")
                self.assertEqual(st, 200, ans)
                self.assertEqual((ans["keeps"]["failed"] or {}).get("code"), code)
                self.assertEqual((self.root / "report.md").read_text(encoding="utf-8"), "# The correction\n")

    def test_a_date_in_the_name_of_the_text_itself(self):
        self.write_config("options:\n  history-keep: 3\n")
        for name in ("20260101-100000 note.md", "20260101100000.md", "20990101-100000 plan.md"):
            with self.subTest(name=name):
                self.make(name, "v0")
                core = self.serve()
                self.saves(core, name, [f"v{i}" for i in range(1, 9)])
                kept = [p.read_text(encoding="utf-8") for p in self.automatic() if p.name.startswith(name + ".")]
                self.assertEqual(kept, ["v5", "v6", "v7"], "the newest stay")
                self.saves(core, name, ["quick 1", "quick 2"], hours=0, start=datetime(2026, 12, 30, 8, 1, 0))
                self.assertEqual(len([p for p in self.automatic() if p.name.startswith(name + ".")]), 3)
                self.assertNotIn("quick 1", [p.read_text(encoding="utf-8") for p in self.automatic()], "within the 15 minutes")

    def test_two_texts_of_one_name_in_a_shared_folder(self):
        self.write_config("options:\n  history-keep: 2\n  backup:\n    dir: ../.backups\n")
        self.make("x/report.md", "X-old")
        self.make("y/report.md", "Y-old")
        core = self.serve()
        self.saves(core, "x/report.md", ["X-new"])
        self.saves(core, "y/report.md", ["Y1", "Y2", "Y3", "Y4"])
        kept = sorted(p.read_text(encoding="utf-8") for p in self.automatic())
        self.assertEqual(kept, ["X-old", "Y2", "Y3"])
        for name, texts in (("x/report.md", 1), ("y/report.md", 2)):
            st, listed = core.handle("GET", f"/api/history?path={name}")
            self.assertEqual((len(listed["versions"]), listed["keeps"]["automatic"]["count"]), (texts, texts), listed)

    def test_a_name_that_begins_with_another_name(self):
        self.make("data.csv", "old,1\n")
        self.make("data.csv.md", "# About\n")
        core = self.serve()
        self.saves(core, "data.csv.md", ["# About it\n"])
        self.saves(core, "data.csv", ["new,2\n"])
        self.assertEqual([p.read_text(encoding="utf-8") for p in self.automatic()], ["old,1\n", "# About\n"])
        self.assertEqual(len(core.handle("GET", "/api/history?path=data.csv")[1]["versions"]), 1)

    @unittest.skipIf(os.name == "nt", "rights of POSIX")
    def test_a_private_text_has_private_copies(self):
        doc = self.make("report.md", "# Secret\n")
        doc.chmod(0o600)
        core = self.serve()
        self.saves(core, "report.md", ["# Secret 2\n"])
        copy = pdfmd.backup_before_edit(doc)
        for path in (*self.automatic(), copy):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
        self.assertEqual(copy.stat().st_mtime_ns, doc.stat().st_mtime_ns, "like shutil.copy2")
        doc.chmod(0o400)
        self.assertEqual(stat.S_IMODE(pdfmd.backup_before_edit(doc).stat().st_mode), 0o400)
        self.assertEqual([p.name for p in (self.root / ".backups").iterdir() if p.name.endswith(".tmp")], [])
        doc.chmod(0o600)

    def test_a_strangers_format_cannot_hold_up_a_save(self):
        self.make("a.md", "---\npdfmd-options:\n  backup:\n    format: '{name}.%c-%c-%c-%c-%c-%cZ'\n---\nold\n")
        self.make(".backups/a.md." + "x" * 180 + "-" * 20, "")
        core = self.serve()
        began = time.monotonic()
        self.saves(core, "a.md", ["new\n"])
        self.assertEqual(core.handle("GET", "/api/history?path=a.md")[0], 200)
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(len(self.automatic()), 1)

    def test_a_copy_from_the_future_does_not_stop_the_others(self):
        self.make("a.md", "old")
        self.make(".backups/a.md.20990101-000000.bak", "from a wrong clock")
        core = self.serve()
        self.assertEqual(self.save_text(core, "a.md", "new")[0], 200)
        self.assertEqual([p.read_text(encoding="utf-8") for p in self.automatic()], ["old"])

    def test_a_disk_without_hard_links(self):
        doc = self.make("a.md", "old")
        core = self.serve()
        with mock.patch("os.link", side_effect=OSError(22, "Invalid argument")):
            self.saves(core, "a.md", ["new"])
            self.assertEqual(pdfmd.backup_before_edit(doc).read_text(encoding="utf-8"), "new")
        self.assertEqual([p.read_text(encoding="utf-8") for p in self.automatic()], ["old"])

    def test_a_copy_that_was_asked_for_stays(self):
        self.write_config("options:\n  history-keep: 2\n")
        self.make("a.md", "asked for")
        core = self.serve()
        st, kept = core.handle("POST", "/api/history", {"path": "a.md"})
        self.assertTrue(kept["kept"])
        self.assertFalse(core.handle("POST", "/api/history", {"path": "a.md"})[1]["kept"], "the same bytes are not kept twice")
        asked = self.backups_of()[0]
        self.saves(core, "a.md", [f"v{i}" for i in range(6)], start=datetime.now() + timedelta(hours=1))
        self.assertEqual(asked.read_text(encoding="utf-8"), "asked for")
        self.assertEqual(len(self.automatic()), 2)


class WhereNothingIsKeptAndMdz(KeepFixture):
    def test_reader_window_outside_and_unsaved_keep_nothing(self):
        # 1. PDF reader window
        self.make("doc.pdf", b"%PDF-1.4\n")
        core = self.serve()
        core.reader_file = "doc.pdf"
        st, err = core.handle("POST", "/api/history", {"path": "doc.pdf"})
        self.assertEqual(st, 403, err)
        self.assertEqual(err["code"], "reader")
        self.assertEqual(self.backups_of(), [])

        # 2. Outside project
        core.reader_file = None
        st, err = core.handle("POST", "/api/history", {"path": "../outside.md"})
        self.assertEqual(st, 403, err)
        self.assertEqual(err["code"], "outside")

        # 3. Unsaved folder
        folder = new_folder(unsaved_place())
        unsaved_core = self.serve(folder, fake_build=True)
        self.assertIsNotNone(unsaved_core.unsaved)
        st, hist = unsaved_core.handle("GET", "/api/history?path=untitled.md")
        self.assertEqual(st, 200, hist)
        self.assertFalse(hist["keeps"]["copies"])

        st, saved = self.save_text(unsaved_core, "untitled.md", "# Draft\n")
        self.assertEqual(st, 200, saved)
        self.assertIsNone(saved["keeps"]["failed"])
        self.assertEqual(self.backups_of(folder), [])

        st, built = unsaved_core.handle("POST", "/api/build", {"file": "untitled.md"})
        self.assertEqual(st, 202, built)
        list(unsaved_core.find_job(built["job"]).events())
        self.assertEqual(self.backups_of(folder), [])

        st, err = unsaved_core.handle("POST", "/api/history", {"path": "untitled.md"})
        self.assertEqual(st, 403, err)
        self.assertEqual(err["code"], "unsaved")
        self.assertEqual(self.backups_of(folder), [])

    def test_protected_mdz_refuses_and_opened_mdz_saves_into_archive_not_share(self):
        archive = self.base / "book.mdz"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("report.md", "# Start\n")
        place = self.base / "data" / "pdfmd" / "studio" / "mdz"
        space = workspace.open_archive(archive, place)
        self.addCleanup(space.unlock)
        space.enter()
        core = serve_core(space.folder, archive=space)
        self.addCleanup(core.close)

        # Protected: POST /api/history refused, keeps.copies is False
        st, hist = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, hist)
        self.assertFalse(hist["keeps"]["copies"])
        st, err = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 403, err)
        self.assertEqual(err["code"], "protected")
        self.assertEqual(self.backups_of(space.folder), [])

        # Enable editing -> save keeps copy in unpacked .backups/
        st, _ = core.handle("PUT", "/api/mdz", {"editing": True})
        self.assertEqual(st, 200)
        st, saved = self.save_text(core, "report.md", "# Revised\n")
        self.assertEqual(st, 200, saved)
        unpacked_copies = self.backups_of(space.folder)
        self.assertEqual(len(unpacked_copies), 1)
        self.assertEqual(unpacked_copies[0].read_bytes(), b"# Start\n")

        # Ordinary save (POST /api/mdz) puts copies into the archive
        st, mdz_saved = core.handle("POST", "/api/mdz", {})
        self.assertEqual(st, 200, mdz_saved)
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.startswith(".backups/report.") and n.endswith(".auto.bak") for n in names), names)

        # Copy for sharing leaves .backups out by default
        st, plan = core.handle("POST", "/api/share/plan", {"file": "report.md"})
        self.assertEqual(st, 200, plan)
        by_row = {row["name"]: row for row in plan["rows"]}
        self.assertEqual(by_row["backups"]["default"], "out")
        self.assertEqual(by_row["backups"]["choice"], "out")
        from pdfmd_mdz import share as mdz_share
        shared_out = self.base / "shared.mdz"
        mdz_share.write_shared_mdz(space.folder / "report.md", shared_out, check_build=False)
        with zipfile.ZipFile(shared_out) as zf:
            shared_names = zf.namelist()
        self.assertFalse(any(".backups" in n or n.endswith(".bak") for n in shared_names), shared_names)


class ConcurrencyClockAndPerformance(KeepFixture):
    def test_concurrent_requests_and_two_servers_never_overwrite_a_version(self):
        self.make("report.md", "# Base\n")
        core1 = self.serve()
        core2 = self.serve()
        # Two threads on one server + two servers on one folder writing snapshots concurrently
        fixed = datetime(2026, 12, 30, 12, 0, 0)
        from pdfmd_history import record
        errors = []
        created = []
        lock = threading.Lock()
        barrier = threading.Barrier(6)

        def worker(idx: int):
            try:
                barrier.wait(5)
                target = record.write_snapshot(
                    self.root / ".backups",
                    pdfmd.backup_template("typed"),
                    self.root / "report.md",
                    f"# Copy {idx}\n".encode("utf-8"),
                    options={},
                    now=fixed,
                )
                with lock:
                    created.append((target, f"# Copy {idx}\n".encode("utf-8")))
            except BaseException as exc:
                with lock:
                    errors.append(exc)

        (self.root / ".backups").mkdir()
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(len({p for p, _ in created}), 6)
        for p, expected in created:
            self.assertEqual(p.read_bytes(), expected)

        # Also test concurrent POST /api/history on two servers
        self.make("report.md", "# Shared\n")
        results = []
        b2 = threading.Barrier(2)

        def ask(c):
            b2.wait(5)
            results.append(c.handle("POST", "/api/history", {"path": "report.md"}))

        t1 = threading.Thread(target=ask, args=(core1,))
        t2 = threading.Thread(target=ask, args=(core2,))
        t1.start()
        t2.start()
        t1.join(10)
        t2.join(10)
        for st, ans in results:
            self.assertEqual(st, 200, ans)

    def test_clock_moved_backwards_orders_newest_and_does_not_lose_text(self):
        self.write_config("options:\n  history-minutes: 15\n  history-keep: 1\n")
        self.make("report.md", "# Future\n")
        core = self.serve()
        t_future = datetime(2026, 12, 30, 14, 0, 0)
        t_back = datetime(2026, 12, 30, 12, 0, 0)

        with mock.patch("pdfmd_history.keep._now", return_value=t_future):
            st, ans = self.save_text(core, "report.md", "# After future\n")
        self.assertEqual(st, 200, ans)
        first = self.backups_of()[0]

        # Clock jumps back 2 hours; explicit keep and build still keep new version sorted AFTER first
        with mock.patch("pdfmd_history.keep._now", return_value=t_back):
            st, kept = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, kept)
        self.assertTrue(kept["kept"])
        self.assertIn("20261230-140000", kept["version"]["id"], "not before the newest, though the clock says so")

        # Listing has the newly kept version FIRST (newest)
        st, hist = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, hist)
        self.assertEqual(hist["versions"][0]["id"], kept["version"]["id"])

        # Subsequent POST /api/history sees nothing changed (the same bytes as the newest)
        with mock.patch("pdfmd_history.keep._now", return_value=t_back):
            st, again = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, again)
        self.assertFalse(again["kept"])
        self.assertEqual(again["version"]["id"], kept["version"]["id"])

        # Monotonic fallback: 16 real minutes pass while wall clock is still behind -> save keeps copy
        # and history-keep: 1 drops `first`, NOT the brand-new copy!
        mono_start = time.monotonic()
        with mock.patch("pdfmd_history.keep._now", return_value=t_back), \
             mock.patch("pdfmd_history.keep._monotonic", return_value=mono_start + 1000):
            self.make("report.md", "# Third\n")
            st, saved = self.save_text(core, "report.md", "# Fourth\n")
        self.assertEqual(st, 200, saved)
        copies = self.backups_of()
        self.assertEqual(len(copies), 2)
        self.assertNotIn(first, copies)
        self.assertIn(b"# Third\n", [p.read_bytes() for p in copies])

    def test_finding_newest_does_not_read_500_copies_and_hard_text_starts_no_subprocesses(self):
        body = ("# Section\n\n" + ("word " * 20) + "\n\n") * 9000
        text = body[:1024 * 1024]
        self.make("big.md", text)
        bdir = self.root / ".backups"
        bdir.mkdir()
        for i in range(500):
            day = 1 + (i // 60)
            minute = i % 60
            (bdir / f"big.202611{day:02d}-10{minute:02d}00.md.bak").write_bytes(b"small old copy\n")
        # Make newest recent (< 15 min) so save doesn't even read the newest copy
        newest = bdir / "big.20261230-100000.md.bak"
        newest.write_bytes(b"newest copy\n")

        core = self.serve()
        orig_read_bytes = Path.read_bytes
        backup_reads = []

        def tracked_read(path_self):
            if ".backups" in path_self.parts:
                backup_reads.append(path_self.name)
            return orig_read_bytes(path_self)

        with mock.patch.object(Path, "read_bytes", tracked_read), \
             mock.patch("pdfmd_history.keep._now", return_value=datetime(2026, 12, 30, 10, 5, 0)):
            st, ans = self.save_text(core, "big.md", text[:-5] + "1234\n")
        self.assertEqual(st, 200, ans)
        self.assertEqual(backup_reads, [], "within history-minutes, zero backup files should be read")

        # Past 15 min, at most 1 backup (the newest) is checked (0 reads when size differs!)
        with mock.patch.object(Path, "read_bytes", tracked_read), \
             mock.patch("pdfmd_history.keep._now", return_value=datetime(2026, 12, 30, 10, 20, 0)):
            st, ans = self.save_text(core, "big.md", text[:-5] + "5678\n")
        self.assertEqual(st, 200, ans)
        self.assertLessEqual(len(backup_reads), 1)

        # Hard text (200,000 comment openings) on POST /api/history: fast and starts 0 subprocesses
        hard = "<!-- " * 200_000 + "\n# Heading\n"
        self.make("hard.md", hard)
        t0 = time.perf_counter()
        with mock.patch("subprocess.run", side_effect=AssertionError("should not spawn subprocess")), \
             mock.patch("subprocess.Popen", side_effect=AssertionError("should not spawn Popen")):
            st, ans = core.handle("POST", "/api/history", {"path": "hard.md"})
        self.assertEqual(st, 200, ans)
        self.assertTrue(ans["kept"])
        self.assertLess(time.perf_counter() - t0, 5.0)


class SettingsAndCliJson(KeepFixture):
    def test_cli_history_json_has_extended_keeps_fields(self):
        self.write_config("options:\n  history-minutes: 25\n  history-before-build: false\n")
        doc = self.make("report.md", "# Title\n\nBody.\n")
        done = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), "--history", "--json", str(doc)],
            cwd=str(self.root), capture_output=True, text=True, encoding="utf-8", env=self.env,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        self.assertEqual(set(data["keeps"]), {"copies", "keep", "git", "branch", "minutes", "beforeBuild", "automatic", "failed"})
        self.assertFalse(data["keeps"]["copies"])
        self.assertEqual(data["keeps"]["minutes"], 25)
        self.assertFalse(data["keeps"]["beforeBuild"])
        self.assertIsNone(data["keeps"]["failed"])

    def test_setup_rows_exist_and_are_user_only(self):
        import pdfmd_setup
        from pdfmd_setup import inventory, registry

        self.assertEqual(inventory.OPTIONS["history-minutes"], "options.history-minutes")
        self.assertEqual(inventory.OPTIONS["history-before-build"], "options.history-before-build")
        self.assertEqual(inventory.OPTIONS["history-keep-failed"], "options.history-keep-failed")
        self.assertEqual(inventory.OPTIONS["history-lock-seconds"], "options.history-lock-seconds")
        self.assertNotIn("options.history-minutes", registry.FOLDER_OPTIONS)
        self.assertNotIn("options.history-before-build", registry.FOLDER_OPTIONS)
        self.assertNotIn("options.history-keep-failed", registry.FOLDER_OPTIONS)
        self.assertNotIn("options.history-lock-seconds", registry.FOLDER_OPTIONS)
        rows = {row.key: row for row in pdfmd_setup.settings_for(pdfmd.NO_AUTO_KINDS)}
        self.assertIn("options.history-minutes", rows)
        self.assertIn("options.history-before-build", rows)
        self.assertIn("options.history-keep-failed", rows)
        self.assertIn("options.history-lock-seconds", rows)


if __name__ == "__main__":
    unittest.main()
