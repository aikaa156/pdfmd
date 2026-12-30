"""Version names (`PUT /api/history/name`), named-copy retention under `history-keep`,
studio failed builds in `.hst` and history lists (`history-keep-failed`), older pdfmd
(`v3.36.62`) `.hst` round-trip compatibility, concurrent `.hst` writes, blocked contexts,
and non-blocking `.hst` failure handling."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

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

FAKE_BUILD_SCRIPT = r"""
import json, os, sys, time
from pathlib import Path

mode = os.environ.get("FAKE_MODE", "fail")
source = Path(sys.argv[-1])
if mode == "slow":
    time.sleep(30)
if mode == "ok":
    out = source.with_suffix(".pdf")
    out.write_bytes(b"%PDF-1.4\n")
    print(json.dumps({
        "api": 1, "status": "ok",
        "engine": {"requested": "lualatex", "used": "lualatex"},
        "outputs": [{"format": "pdf", "path": str(out)}],
        "warnings": [], "error": None,
        "timings": {"total_s": 0.8},
    }))
    sys.exit(0)
if mode == "garbage":
    print("not valid json")
    sys.exit(1)
msg = os.environ.get("FAKE_MSG", "Undefined control sequence.\nMore details on line 2.")
summary = os.environ.get("FAKE_SUMMARY", "Undefined control sequence.")
line = int(os.environ.get("FAKE_LINE", "9"))
took = float(os.environ.get("FAKE_TOOK", "1.4"))
warnings = []
if line > 0:
    warnings.append({"id": "tex-error-location", "message": f"near line {line}", "source": str(source.resolve()), "line": line})
print(json.dumps({
    "api": 1, "status": "error",
    "engine": {"requested": "lualatex", "used": None, "chosen": "lualatex"},
    "outputs": [],
    "warnings": warnings,
    "error": {"id": "build-failed", "message": msg, "summary": summary, "fix": None},
    "timings": {"total_s": took},
}))
sys.exit(1)
"""


def _wait_job(core: Core, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st, ans = core.handle("GET", f"/api/job/{job_id}")
        if st == 200 and ans.get("state") == "ended":
            return ans
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


class HistoryNamesFixture(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="pdfmd-hnames-")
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
            script.write_text(FAKE_BUILD_SCRIPT, encoding="utf-8")
            core.build_command = lambda source, engine="", **kw: [sys.executable, str(script), str(source)]
        return core

    def save_text(self, core: Core, name: str, text: str) -> tuple[int, dict]:
        st, got = core.handle("GET", f"/api/file?path={name}")
        self.assertEqual(st, 200, got)
        return core.handle("PUT", "/api/file", {"path": name, "text": text, "hash": got["hash"]})

    def run_cli(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "pdfmd"), *args],
            cwd=str(cwd or self.root),
            env={**self.env, "PATH": os.environ.get("PATH", "")},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )


class VersionNamingTests(HistoryNamesFixture):
    def test_name_copy_rename_clear_and_cli_json(self):
        self.make("report.md", "# Title\n\nVersion 1.\n")
        core = self.serve()
        st, kept = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, kept)
        vid = kept["version"]["id"]
        self.assertIsNone(kept["version"]["title"])

        # Give it a name (with outer spaces that get trimmed, plus Unicode and pipe)
        st, named = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": vid, "name": "  Қазақша | 最終稿 \\ Draft 1  ",
        })
        self.assertEqual(st, 200, named)
        self.assertEqual(named["version"]["id"], vid)
        self.assertEqual(named["version"]["title"], "Қазақша | 最終稿 \\ Draft 1")

        # GET /api/history shows the exact same version with title
        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, listed)
        self.assertEqual(listed["versions"][0], named["version"])

        # pdfmd --history FILE --json shows title
        done = self.run_cli("--history", "report.md", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertEqual(payload["versions"][0]["title"], "Қазақша | 最終稿 \\ Draft 1")

        # Rename replaces the previous name without leaving duplicate lines
        st, renamed = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": vid, "name": "Before submission",
        })
        self.assertEqual(st, 200, renamed)
        self.assertEqual(renamed["version"]["title"], "Before submission")
        hst_text = (self.root / ".backups" / "report.hst").read_text(encoding="utf-8")
        self.assertNotIn("Қазақша", hst_text)
        self.assertIn("Before submission", hst_text)

        # Empty / whitespace-only name takes it away
        st, cleared = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": vid, "name": "   ",
        })
        self.assertEqual(st, 200, cleared)
        self.assertIsNone(cleared["version"]["title"])
        st, listed2 = core.handle("GET", "/api/history?path=report.md")
        self.assertIsNone(listed2["versions"][0]["title"])

    def test_name_now_keeps_disk_first_and_names_it(self):
        self.make("report.md", "# Title\n\nInitial text.\n")
        core = self.serve()

        st, ans = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": "now", "name": "Snapshot now",
        })
        self.assertEqual(st, 200, ans)
        self.assertEqual(ans["version"]["source"], "copy")
        self.assertEqual(ans["version"]["title"], "Snapshot now")
        self.assertTrue(ans["version"]["text"])

        # Naming `now` again with unchanged disk reuses that copy instead of duplicating
        st, ans2 = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": "now", "name": "Updated now",
        })
        self.assertEqual(st, 200, ans2)
        self.assertEqual(ans2["version"]["id"], ans["version"]["id"])
        self.assertEqual(ans2["version"]["title"], "Updated now")

        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(len(listed["versions"]), 1)
        self.assertEqual(listed["versions"][0]["title"], "Updated now")

    def test_name_validation_refuses_control_chars_and_multiline(self):
        self.make("report.md", "# Title\n\nText.\n")
        core = self.serve()
        _, kept = core.handle("POST", "/api/history", {"path": "report.md"})
        vid = kept["version"]["id"]

        for bad in ("a\nb", "a\rb", "a\tb", "a\x00b", "a\x1fb", "a\x7fb", "a\x85b", "a\u2028b", "a\u2029b", 123, None):
            st, err = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": vid, "name": bad})
            self.assertEqual(st, 400, f"expected 400 for {bad!r}, got {st} {err}")
            self.assertEqual(err["code"], "name")

        # Unknown id -> 404; unknown body key -> 400
        st, err = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": "copy:missing", "name": "X"})
        self.assertEqual(st, 404)
        self.assertEqual(err["code"], "no_version")
        st, err = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": vid, "name": "X", "extra": 1})
        self.assertEqual(st, 400)
        self.assertEqual(err["code"], "body")

    def test_name_commit_and_standalone_build(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        self.make("report.md", "# Intro\n\nCommitted text.\n")
        env = {**self.env, "PATH": os.environ.get("PATH", ""),
               "GIT_AUTHOR_NAME": "A", "GIT_AUTHOR_EMAIL": "a@example.com",
               "GIT_COMMITTER_NAME": "A", "GIT_COMMITTER_EMAIL": "a@example.com"}
        for cmd in (["git", "init"], ["git", "add", "report.md"], ["git", "commit", "-m", "Original subject"]):
            res = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(res.returncode, 0, res.stderr)

        # Also add a standalone .hst compiled entry
        self.make(".backups/report.hst",
                  "# pdfmd history of report.md\n"
                  "2026-10-03 11:00:00 | compiled | with pdfmd v3.36.0 | out=report.pdf\n")
        core = self.serve()
        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, listed)
        commit_row = next(v for v in listed["versions"] if v["source"] == "commit")
        build_row = next(v for v in listed["versions"] if v["source"] == "build")
        self.assertEqual(commit_row["title"], "Original subject")
        self.assertIsNone(build_row["title"])

        # Name the commit -> overrides commit subject
        st, c_named = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": commit_row["id"], "name": "Advisor review",
        })
        self.assertEqual(st, 200, c_named)
        self.assertEqual(c_named["version"]["title"], "Advisor review")

        # Name the standalone build
        st, b_named = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": build_row["id"], "name": "Journal PDF",
        })
        self.assertEqual(st, 200, b_named)
        self.assertEqual(b_named["version"]["title"], "Journal PDF")

        # Clear the commit name -> restores commit subject
        st, c_cleared = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": commit_row["id"], "name": "",
        })
        self.assertEqual(st, 200, c_cleared)
        self.assertEqual(c_cleared["version"]["title"], "Original subject")

    def test_named_same_text_copy_is_not_hidden_and_stale_name_is_ignored(self):
        self.make("report.md", "# Title\n\nBody.\n")
        self.make(".backups/report.20261001-100000.md.bak", "# Title\n\nBody.\n")
        self.make(".backups/report.20261002-100000.md.bak", "# Title\n\nBody.\n")
        core = self.serve()

        # Before naming, the newer identical plain copy is deduplicated
        st, before = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(len(before["versions"]), 1)

        # Name the newer identical copy directly -> now visible!
        newer_id = "copy:.backups/report.20261002-100000.md.bak"
        st, named = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": newer_id, "name": "Same text milestone",
        })
        self.assertEqual(st, 200, named)
        self.assertEqual(named["version"]["title"], "Same text milestone")
        st, after = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(len(after["versions"]), 2)
        self.assertEqual(after["versions"][0]["title"], "Same text milestone")

        # Delete the named copy from disk -> stale name does no harm and is not shown
        (self.root / ".backups" / "report.20261002-100000.md.bak").unlink()
        st, gone = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, gone)
        self.assertEqual(len(gone["versions"]), 1)
        self.assertIsNone(gone["versions"][0]["title"])

    def test_filename_with_spaces_and_private_permissions_and_shared_dir(self):
        doc = self.make("my report (1).md", "# Hello\n\nPrivate.\n")
        if os.name != "nt":
            doc.chmod(0o600)
        core = self.serve()
        st, ans = core.handle("PUT", "/api/history/name", {
            "path": "my report (1).md", "id": "now", "name": "Private milestone",
        })
        self.assertEqual(st, 200, ans)
        self.assertEqual(ans["version"]["title"], "Private milestone")
        hst = self.root / ".backups" / "my report (1).hst"
        self.assertTrue(hst.is_file())
        if os.name != "nt" and not IS_ROOT:
            self.assertEqual(stat.S_IMODE(hst.stat().st_mode) & 0o077, 0)

        # Shared backup dir (configured in user setup so both a/report.md and b/report.md really share ../.backups/report.hst)
        self.write_config("options:\n  backup:\n    dir: ../.backups\n  history-minutes: -1\n")
        self.make("a/report.md", "# A\n\nInitial A.\n")
        self.make("b/report.md", "# B\n\nInitial B.\n")
        core_shared = self.serve(fake_build=True)
        # Pre-save automatic copies have per-document tags in the shared folder
        st_sa, _ = self.save_text(core_shared, "a/report.md", "# A\n\nEdited A.\n")
        self.assertEqual(st_sa, 200)
        st_sb, _ = self.save_text(core_shared, "b/report.md", "# B\n\nEdited B.\n")
        self.assertEqual(st_sb, 200)
        st_la0, la0 = core_shared.handle("GET", "/api/history?path=a/report.md")
        self.assertEqual(st_la0, 200)
        a_id = la0["versions"][0]["id"]
        st_a, ans_a = core_shared.handle("PUT", "/api/history/name", {"path": "a/report.md", "id": a_id, "name": "Only A"})
        self.assertEqual(st_a, 200, ans_a)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Only A failed."}):
            _, started = core_shared.handle("POST", "/api/build", {"file": "a/report.md"})
            _wait_job(core_shared, started["job"])
        self.assertTrue((self.root / ".backups" / "report.hst").is_file())
        st_la, la = core_shared.handle("GET", "/api/history?path=a/report.md")
        st_lb, lb = core_shared.handle("GET", "/api/history?path=b/report.md")
        a_titles = [v["title"] for v in la["versions"] if v["title"]]
        a_failed = [v for v in la["versions"] if v["build"] and not v["build"]["ok"]]
        self.assertEqual(a_titles, ["Only A"])
        self.assertEqual(len(a_failed), 1)
        self.assertEqual(a_failed[0]["build"]["error"], "Only A failed.")
        # b/report.md sees neither A's name nor A's failed build
        self.assertEqual(len(lb["versions"]), 1)
        self.assertIsNone(lb["versions"][0]["title"])
        self.assertIsNone(lb["versions"][0]["build"])


class NamedRetentionTests(HistoryNamesFixture):
    def test_history_keep_never_clears_or_counts_named_automatic_copy(self):
        self.write_config("options:\n  history-minutes: -1\n  history-keep: 3\n  history-warn-percent: 34\n")
        self.make("report.md", "# Title\n\nV0.\n")
        core = self.serve()

        t0 = datetime(2026, 12, 30, 10, 0, 0)
        # Create 3 automatic copies: V0 (oldest), V1, V2
        for i in range(1, 4):
            with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(minutes=i)):
                st, ans = self.save_text(core, "report.md", f"# Title\n\nV{i}.\n")
                self.assertEqual(st, 200, ans)

        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(len(listed["versions"]), 3)
        self.assertEqual(listed["keeps"]["automatic"]["count"], 3)
        oldest = listed["versions"][-1]

        # Name the oldest automatic copy -> count drops to 2!
        st, named = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": oldest["id"], "name": "Keep forever",
        })
        self.assertEqual(st, 200, named)
        st, listed2 = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(listed2["keeps"]["automatic"]["count"], 2)

        # Save 2 more versions -> 4th copy brings unnamed to 3 (none deleted); 5th deletes V1, NOT oldest!
        for i in (4, 5):
            with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(minutes=i)):
                st, ans = self.save_text(core, "report.md", f"# Title\n\nV{i}.\n")
                self.assertEqual(st, 200, ans)

        st, listed3 = core.handle("GET", "/api/history?path=report.md")
        ids = [v["id"] for v in listed3["versions"]]
        self.assertIn(oldest["id"], ids)
        self.assertEqual(len(ids), 4)  # 1 named + 3 unnamed
        self.assertEqual(listed3["keeps"]["automatic"]["count"], 3)

        # Un-name oldest -> count becomes 4, next save prunes oldest down to 3!
        st, cleared = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": oldest["id"], "name": "",
        })
        self.assertEqual(st, 200, cleared)
        st, listed4 = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(listed4["keeps"]["automatic"]["count"], 4)
        with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(minutes=6)):
            self.save_text(core, "report.md", "# Title\n\nV6.\n")
        st, listed5 = core.handle("GET", "/api/history?path=report.md")
        self.assertNotIn(oldest["id"], [v["id"] for v in listed5["versions"]])
        self.assertEqual(listed5["keeps"]["automatic"]["count"], 3)


class FailedBuildsTests(HistoryNamesFixture):
    def test_failed_studio_build_recorded_with_version_duration_and_sentence(self):
        self.make("report.md", "# Title\n\nBroken \\badcmd.\n")
        core = self.serve(fake_build=True)

        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Undefined control sequence.", "FAKE_TOOK": "2.3", "FAKE_LINE": "3"}):
            st, started = core.handle("POST", "/api/build", {"file": "report.md"})
            self.assertEqual(st, 202, started)
            end = _wait_job(core, started["job"])
            self.assertFalse(end["ok"])
            self.assertIsNone(end["keeps"]["failed"])

        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, listed)
        self.assertEqual(len(listed["versions"]), 1)
        row = listed["versions"][0]
        self.assertEqual(row["source"], "copy")
        self.assertIsNotNone(row["build"])
        self.assertFalse(row["build"]["ok"])
        self.assertEqual(row["build"]["error"], "Undefined control sequence.")
        self.assertAlmostEqual(row["build"]["seconds"], 2.3, places=1)
        self.assertEqual(row["build"]["engine"], "lualatex")
        self.assertEqual(row["build"]["line"], 3)
        self.assertEqual(row["build"]["version"], row["id"])
        self.assertTrue(row["build"]["when"])

        # CLI --history --json reports the exact same failed build
        done = self.run_cli("--history", "report.md", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        cli_row = json.loads(done.stdout)["versions"][0]
        self.assertFalse(cli_row["build"]["ok"])
        self.assertEqual(cli_row["build"]["error"], "Undefined control sequence.")

    def test_stopped_build_is_not_recorded_as_failed(self):
        self.make("report.md", "# Title\n\nSlow.\n")
        core = self.serve(fake_build=True)

        with mock.patch.dict(os.environ, {"FAKE_MODE": "slow"}):
            st, started = core.handle("POST", "/api/build", {"file": "report.md"})
            self.assertEqual(st, 202, started)
            st_stop, _ = core.handle("DELETE", f"/api/job/{started['job']}")
            self.assertEqual(st_stop, 200)
            end = _wait_job(core, started["job"])
            self.assertTrue(end.get("stopped"))

        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, listed)
        # Pre-build copy exists, but NO failed build is attached or listed
        self.assertEqual(len(listed["versions"]), 1)
        self.assertIsNone(listed["versions"][0]["build"])

    def test_history_keep_failed_setting_default_zero_negative_and_user_only(self):
        self.make("report.md", "---\ntitle: T\npdfmd-options:\n  history-keep-failed: 0\n---\n\n# T\n")
        self.make(".pdfmd/config.yaml", "options:\n  history-keep-failed: 0\n")
        core = self.serve(fake_build=True)

        # User setup defaults to 20 (front matter and .pdfmd/config.yaml are ignored)
        for i in range(23):
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": f"Error {i}"}):
                st, started = core.handle("POST", "/api/build", {"file": "report.md"})
                self.assertEqual(st, 202, started)
                _wait_job(core, started["job"])
        st, listed = core.handle("GET", "/api/history?path=report.md&limit=50")
        failed_rows = [v for v in listed["versions"] if v["build"] and not v["build"]["ok"]]
        self.assertEqual(len(failed_rows), 20)
        self.assertEqual(failed_rows[0]["build"]["error"], "Error 22")
        self.assertEqual(failed_rows[-1]["build"]["error"], "Error 3")

        # User setup = 0: records nothing
        self.write_config("options:\n  history-keep-failed: 0\n")
        self.make("zero.md", "# Zero\n")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Ignored"}):
            st, started = core.handle("POST", "/api/build", {"file": "zero.md"})
            _wait_job(core, started["job"])
        self.assertFalse((self.root / ".backups" / "zero.hst").exists())

        # User setup = -1: keeps all
        self.write_config("options:\n  history-keep-failed: -1\n")
        self.make("all.md", "# All\n")
        for i in range(22):
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": f"All {i}"}):
                st, started = core.handle("POST", "/api/build", {"file": "all.md"})
                _wait_job(core, started["job"])
        st, listed_all = core.handle("GET", "/api/history?path=all.md&limit=50")
        all_failed = [v for v in listed_all["versions"] if v["build"] and not v["build"]["ok"]]
        self.assertEqual(len(all_failed), 22)

    def test_failed_build_without_prebuild_copy_and_can_be_named(self):
        self.write_config("options:\n  history-before-build: false\n")
        self.make("report.md", "# T\n")
        core = self.serve(fake_build=True)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Missing font."}):
            st, started = core.handle("POST", "/api/build", {"file": "report.md"})
            _wait_job(core, started["job"])
        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(len(listed["versions"]), 1)
        row = listed["versions"][0]
        self.assertEqual(row["source"], "build")
        self.assertFalse(row["text"])
        self.assertFalse(row["build"]["ok"])
        self.assertIsNone(row["build"]["version"])

        # Can name a standalone failed build too
        st, named = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": row["id"], "name": "Font bug",
        })
        self.assertEqual(st, 200, named)
        self.assertEqual(named["version"]["title"], "Font bug")

    def test_cli_build_failure_does_not_record_studio_failed_build(self):
        self.make("bad.md", "# Bad\n")
        done = self.run_cli("bad.md", "--engine", "nonexistent-engine-xyz")
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse((self.root / ".backups" / "bad.hst").exists())

    def test_setup_registration_for_history_keep_failed(self):
        from pdfmd_setup import inventory, registry
        self.assertEqual(inventory.OPTIONS.get("history-keep-failed"), "options.history-keep-failed")
        self.assertIn("options.history-keep-failed", registry.UNSET)
        self.assertEqual(registry.UNSET["options.history-keep-failed"], "20")
        keys = {row.key for row in registry.settings_for(())}
        self.assertIn("options.history-keep-failed", keys)


class CompatibilityAndConcurrencyTests(HistoryNamesFixture):
    def test_older_pdfmd_v3_36_62_reads_and_preserves_names_and_failed_builds(self):
        # Load the exact hst.py code from commit ff747fd7 (v3.36.62)
        proc = subprocess.run(
            ["git", "show", "ff747fd7:lib/pdfmd_history/hst.py"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        )
        if proc.returncode != 0:
            self.skipTest("v3.36.62 commit ff747fd7 not available in this checkout")
        mod = types.ModuleType("old_hst_v3_36_62")
        sys.modules["old_hst_v3_36_62"] = mod
        self.addCleanup(sys.modules.pop, "old_hst_v3_36_62", None)
        exec(compile(proc.stdout, "v3.36.62:hst.py", "exec"), mod.__dict__)
        ns = mod.__dict__

        self.make("report.md", "# Title\n\nBody.\n")
        self.make(".backups/report.20261001-100000.md.bak", "# Title\n\nOne.\n")
        self.make(".backups/report.20261002-100000.md.bak", "# Title\n\nTwo.\n")
        core = self.serve(fake_build=True)

        # Give TWO different versions the SAME name in the same second, plus record two failed builds
        st, _ = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": "copy:.backups/report.20261001-100000.md.bak", "name": "Same | name",
        })
        self.assertEqual(st, 200)
        st, _ = core.handle("PUT", "/api/history/name", {
            "path": "report.md", "id": "copy:.backups/report.20261002-100000.md.bak", "name": "Same | name",
        })
        self.assertEqual(st, 200)
        for _ in range(2):
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Pipe | error"}):
                st, started = core.handle("POST", "/api/build", {"file": "report.md"})
                _wait_job(core, started["job"])

        hst_path = self.root / ".backups" / "report.hst"
        # Old pdfmd v3.36.62 reads and writes .hst again (adding a compiled entry)
        old_entries, old_other = ns["read_file"](hst_path)
        self.assertTrue(old_other)
        added = ns["add_entry"](
            hst_path,
            ns["Entry"]("2026-12-30 12:00:00", "compiled", "with pdfmd v3.36.62", (("out", "report.pdf"),)),
            "report.md",
        )
        self.assertTrue(added)

        # New pdfmd still sees BOTH names, BOTH failed builds, AND the new compile entry
        st, listed = core.handle("GET", "/api/history?path=report.md&limit=50")
        self.assertEqual(st, 200, listed)
        named_titles = [v["title"] for v in listed["versions"] if v["title"] == "Same | name"]
        self.assertEqual(len(named_titles), 2)
        failed_rows = [v for v in listed["versions"] if v["build"] and not v["build"]["ok"]]
        self.assertEqual(len(failed_rows), 2)
        ok_rows = [v for v in listed["versions"] if v["build"] and v["build"]["ok"]]
        self.assertEqual(len(ok_rows), 1)

    def test_two_servers_writing_one_hst_lose_no_line(self):
        self.make("report.md", "# Title\n\nBody.\n")
        ids = []
        for i in range(12):
            fname = f".backups/report.20261001-1000{i:02d}.md.bak"
            self.make(fname, f"# Title\n\nVersion {i}.\n")
            ids.append(f"copy:{fname}")

        # Two independent subprocesses writing names concurrently to the exact same .hst
        worker_code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]) / "lib"))
import pdfmd
from pdfmd_serve.commands import serve_core
core = serve_core(Path(sys.argv[2]))
for ident, label in json.loads(sys.argv[3]):
    st, ans = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": ident, "name": label})
    assert st == 200, ans
core.close()
"""
        half1 = [[ids[i], f"Name {i}"] for i in range(0, 6)]
        half2 = [[ids[i], f"Name {i}"] for i in range(6, 12)]
        p1 = subprocess.Popen(
            [sys.executable, "-c", worker_code, str(ROOT), str(self.root), json.dumps(half1)],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        p2 = subprocess.Popen(
            [sys.executable, "-c", worker_code, str(ROOT), str(self.root), json.dumps(half2)],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        out1, err1 = p1.communicate(timeout=30)
        out2, err2 = p2.communicate(timeout=30)
        self.assertEqual(p1.returncode, 0, err1)
        self.assertEqual(p2.returncode, 0, err2)

        core = self.serve()
        st, listed = core.handle("GET", "/api/history?path=report.md&limit=50")
        self.assertEqual(st, 200, listed)
        by_id = {v["id"]: v["title"] for v in listed["versions"]}
        for i, ident in enumerate(ids):
            self.assertEqual(by_id.get(ident), f"Name {i}")


class BlockedAndBrokenHstTests(HistoryNamesFixture):
    def test_blocked_contexts_match_post_history_codes(self):
        # 1. PDF reader window -> 403 reader
        self.make("doc.pdf", b"%PDF-1.4\n")
        reader = Core(self.root)
        reader.reader_file = "doc.pdf"
        st, err = reader.handle("PUT", "/api/history/name", {"path": "doc.pdf", "id": "now", "name": "X"})
        self.assertEqual(st, 403)
        self.assertEqual(err["code"], "reader")

        # 2. Unsaved text folder -> 403 unsaved; failed build writes no .hst
        folder = new_folder(unsaved_place())
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / "untitled.md").write_text("# Unsaved\n", encoding="utf-8")
        unsaved_core = self.serve(folder, fake_build=True)
        st, err = unsaved_core.handle("PUT", "/api/history/name", {"path": "untitled.md", "id": "now", "name": "X"})
        self.assertEqual(st, 403)
        self.assertEqual(err["code"], "unsaved")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Err"}):
            st, started = unsaved_core.handle("POST", "/api/build", {"file": "untitled.md"})
            _wait_job(unsaved_core, started["job"])
        self.assertFalse((folder / ".backups" / "untitled.hst").exists())

        # 3. Protected .mdz -> 403 protected
        mdz_path = self.base / "foreign.mdz"
        with zipfile.ZipFile(mdz_path, "w") as zf:
            zf.writestr("index.md", "# Foreign\n")
            zf.writestr("manifest.json", json.dumps({"entry": "index.md"}))
        opened = workspace.open_archive(mdz_path, self.base / "mdz-work")
        self.addCleanup(opened.close)
        opened.protected = True
        mdz_core = serve_core(opened.folder, archive=opened)
        self.addCleanup(mdz_core.close)
        st, err = mdz_core.handle("PUT", "/api/history/name", {"path": "index.md", "id": "now", "name": "X"})
        self.assertEqual(st, 403)
        self.assertEqual(err["code"], "protected")

        # 4. Path outside project -> 403 outside
        self.make("report.md", "# R\n")
        core = self.serve()
        st, err = core.handle("PUT", "/api/history/name", {"path": "../outside.md", "id": "now", "name": "X"})
        self.assertEqual(st, 403)
        self.assertEqual(err["code"], "outside")

    def test_broken_hst_folder_readonly_damaged_and_escaping_symlink(self):
        self.make("report.md", "# Title\n\nBody.\n")
        core = self.serve(fake_build=True)
        st, kept = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, kept)
        vid = kept["version"]["id"]
        hst = self.root / ".backups" / "report.hst"

        # 1. .hst is a folder
        hst.mkdir(parents=True)
        st, err = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": vid, "name": "X"})
        self.assertEqual(st, 409, err)
        self.assertEqual(err["code"], "not_a_file")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Fail 1"}):
            st_b, started = core.handle("POST", "/api/build", {"file": "report.md"})
            end = _wait_job(core, started["job"])
            self.assertFalse(end["ok"])
            self.assertEqual(end["keeps"]["failed"]["code"], "not_a_file")
        st_s, saved = self.save_text(core, "report.md", "# Title\n\nBody 2.\n")
        self.assertEqual(st_s, 200, saved)
        self.assertEqual(saved["keeps"]["failed"]["code"], "not_a_file")
        hst.rmdir()

        # 2. .hst is damaged (invalid UTF-8 / binary) -> refused, never wiped, build & save go on
        bad_bytes = b"\xff\xfe\x00\x01corrupt"
        hst.write_bytes(bad_bytes)
        st, err = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": vid, "name": "X"})
        self.assertEqual(st, 422, err)
        self.assertEqual(err["code"], "damaged")
        self.assertEqual(hst.read_bytes(), bad_bytes)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Fail 2"}):
            _, started = core.handle("POST", "/api/build", {"file": "report.md"})
            end = _wait_job(core, started["job"])
            self.assertEqual(end["keeps"]["failed"]["code"], "damaged")
            self.assertEqual(hst.read_bytes(), bad_bytes)
        st_s, saved = self.save_text(core, "report.md", "# Title\n\nBody 3.\n")
        self.assertEqual(st_s, 200, saved)
        self.assertEqual(saved["keeps"]["failed"]["code"], "damaged")
        hst.unlink()

        # 3. .hst is read-only (0444)
        hst.write_text("# pdfmd history of report.md\n", encoding="utf-8")
        hst.chmod(0o444)
        try:
            st, err = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": vid, "name": "X"})
            self.assertEqual(st, 403, err)
            self.assertEqual(err["code"], "permission")
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Fail 3"}):
                _, started = core.handle("POST", "/api/build", {"file": "report.md"})
                end = _wait_job(core, started["job"])
                self.assertEqual(end["keeps"]["failed"]["code"], "permission")
        finally:
            hst.chmod(0o644)
            hst.unlink()

        # 4. .hst leaves project by a symlink
        if can_symlink():
            outside = self.base / "outside.hst"
            hst.symlink_to(outside)
            try:
                st, err = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": vid, "name": "X"})
                self.assertEqual(st, 403, err)
                self.assertEqual(err["code"], "outside")
                self.assertFalse(outside.exists())
                with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Fail 4"}):
                    _, started = core.handle("POST", "/api/build", {"file": "report.md"})
                    end = _wait_job(core, started["job"])
                    self.assertEqual(end["keeps"]["failed"]["code"], "outside")
                    self.assertFalse(outside.exists())
                st_s, saved = self.save_text(core, "report.md", "# Title\n\nBody 4.\n")
                self.assertEqual(st_s, 200, saved)
                self.assertEqual(saved["keeps"]["failed"]["code"], "outside")
            finally:
                hst.unlink()

    def test_bad_frontmatter_setting_and_enospc_on_hst(self):
        self.make("badopt.md", "---\ntitle: T\npdfmd-options:\n  backup:\n    keep: bogus\n---\n\n# T\n")
        core = self.serve(fake_build=True)
        st, err = core.handle("PUT", "/api/history/name", {"path": "badopt.md", "id": "now", "name": "X"})
        self.assertEqual(st, 400, err)
        self.assertEqual(err["code"], "backup_setting")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Err"}):
            _, started = core.handle("POST", "/api/build", {"file": "badopt.md"})
            end = _wait_job(core, started["job"])
            self.assertFalse(end["ok"])
            self.assertEqual(end["keeps"]["failed"]["code"], "backup_setting")

        # Disk full (ENOSPC) while writing .hst
        self.make("full.md", "# Full\n")
        st, kept = core.handle("POST", "/api/history", {"path": "full.md"})
        self.assertEqual(st, 200, kept)
        vid = kept["version"]["id"]
        with mock.patch("pdfmd_history.hst.write_bytes_atomic", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            st, err = core.handle("PUT", "/api/history/name", {"path": "full.md", "id": vid, "name": "X"})
            self.assertEqual(st, 507, err)
            self.assertEqual(err["code"], "no_space")
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Disk full build"}):
                _, started = core.handle("POST", "/api/build", {"file": "full.md"})
                end = _wait_job(core, started["job"])
                self.assertFalse(end["ok"])
                self.assertEqual(end["keeps"]["failed"]["code"], "no_space")

    def test_one_shot_api_build_failure_and_post_history_preserves_title(self):
        self.make("report.md", "# T\n\nBody.\n")
        core = self.serve(fake_build=True)
        st, named = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": "now", "name": "Ready"})
        self.assertEqual(st, 200, named)
        # POST /api/history with unchanged disk returns the already-named version with its title
        st, kept = core.handle("POST", "/api/history", {"path": "report.md"})
        self.assertEqual(st, 200, kept)
        self.assertFalse(kept["kept"])
        self.assertEqual(kept["version"]["title"], "Ready")

        # One-shot --api POST /api/build failure records in .hst
        done = self.run_cli("--api", "POST", "/api/build", json.dumps({"file": "report.md", "engine": "nonexistent-engine-xyz"}))
        self.assertEqual(done.returncode, 1)
        payload = json.loads(done.stdout)
        self.assertFalse(payload["ok"])
        self.assertIsNone(payload["keeps"]["failed"])
        st, listed = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(st, 200, listed)
        failed = [v for v in listed["versions"] if v["build"] and not v["build"]["ok"]]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["build"]["version"], named["version"]["id"])

    def test_parts_document_cli_json_carries_names_and_failed_builds(self):
        self.make("main.md", "---\ntitle: Book\npdfmd-options:\n  parts: auto\n---\n\n# Book\n")
        self.make("parts/10-intro.md", "# Intro\n\nHello.\n")
        core = self.serve(fake_build=True)
        st, named = core.handle("PUT", "/api/history/name", {"path": "parts/10-intro.md", "id": "now", "name": "Part draft"})
        self.assertEqual(st, 200, named)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Part build error."}):
            _, started = core.handle("POST", "/api/build", {"file": "parts/10-intro.md"})
            _wait_job(core, started["job"])

        done = self.run_cli("--history", "main.md", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        part_rows = [v for v in data["versions"] if v.get("document") == "parts/10-intro.md"]
        self.assertEqual(len(part_rows), 1)
        self.assertEqual(part_rows[0]["title"], "Part draft")
        self.assertIsNotNone(part_rows[0]["build"])
        self.assertFalse(part_rows[0]["build"]["ok"])
        self.assertEqual(part_rows[0]["build"]["error"], "Part build error.")
        self.assertEqual(part_rows[0]["build"]["version"], part_rows[0]["id"])


class ReviewerRepairsTests(HistoryNamesFixture):
    def test_1_moved_shared_backup_keeps_named_automatic_copy(self):
        self.write_config("options:\n  history-minutes: -1\n  history-keep: 2\n  backup:\n    dir: ../.backups\n")
        self.make("sub/a.md", "v0\n")
        core = self.serve()
        t0 = datetime(2026, 12, 30, 10, 0, 0)
        with mock.patch("pdfmd_history.keep._now", return_value=t0):
            st, ans = self.save_text(core, "sub/a.md", "v1\n")
            self.assertEqual(st, 200, ans)
        st, listed = core.handle("GET", "/api/history?path=sub/a.md")
        self.assertEqual(st, 200, listed)
        first_id = listed["versions"][-1]["id"]
        st, named = core.handle("PUT", "/api/history/name", {"path": "sub/a.md", "id": first_id, "name": "KEEP ME"})
        self.assertEqual(st, 200, named)

        for i in range(2, 5):
            with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(seconds=i)):
                st, ans = self.save_text(core, "sub/a.md", f"v{i}\n")
                self.assertEqual(st, 200, ans)
        core.close()

        moved = self.base / "moved-project"
        os.chdir(self.base)                                   # Windows renames no folder that is a program's working one
        self.root.rename(moved)
        self.root = moved

        core2 = self.serve(moved)
        st, after_move = core2.handle("GET", "/api/history?path=sub/a.md")
        self.assertEqual(st, 200, after_move)
        self.assertIn("KEEP ME", [v["title"] for v in after_move["versions"]])
        self.assertEqual(after_move["versions"][-1]["id"], first_id)

        for i in range(5, 8):
            with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(seconds=i)):
                st, ans = self.save_text(core2, "sub/a.md", f"v{i}\n")
                self.assertEqual(st, 200, ans)
        st, final_list = core2.handle("GET", "/api/history?path=sub/a.md")
        self.assertEqual(st, 200, final_list)
        self.assertIn("KEEP ME", [v["title"] for v in final_list["versions"]])
        self.assertIn(first_id, [v["id"] for v in final_list["versions"]])

    def test_2_unpacked_history_preserved_on_name_and_failed_build(self):
        # Part A: naming a version in an unpacked document keeps its prior build history
        self.make("n.md", "x\n")
        old_hst = "2026-01-01 10:00:00 | compiled | one\n2026-01-02 10:00:00 | compiled | two\n"
        unpacked_n = self.make("n.unpacked/n.hst", old_hst)
        core = self.serve(fake_build=True)
        st, before = core.handle("GET", "/api/history?path=n.md")
        self.assertEqual(st, 200, before)
        self.assertEqual(len(before["versions"]), 2)
        st, named = core.handle("PUT", "/api/history/name", {
            "path": "n.md", "id": before["versions"][0]["id"], "name": "nm",
        })
        self.assertEqual(st, 200, named)
        st, after = core.handle("GET", "/api/history?path=n.md")
        self.assertEqual(st, 200, after)
        self.assertEqual(len(after["versions"]), 2)
        self.assertEqual(after["versions"][0]["title"], "nm")
        self.assertEqual(unpacked_n.read_text(encoding="utf-8"), old_hst)

        # Part B: a failed build on an unpacked document keeps prior entries and names
        self.make("m.md", "x\n")
        old_m_hst = "2026-01-01 10:00:00 | compiled | one\n2026-01-02 10:00:00 | compiled | two\n# pdfmd-name copy:x | y\n"
        unpacked_m = self.make("m.unpacked/m.hst", old_m_hst)
        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Boom."}):
            st, started = core.handle("POST", "/api/build", {"file": "m.md"})
            self.assertEqual(st, 202, started)
            _wait_job(core, started["job"])
        st, m_after = core.handle("GET", "/api/history?path=m.md")
        self.assertEqual(st, 200, m_after)
        self.assertEqual(len(m_after["versions"]), 3)
        self.assertEqual(sum(1 for v in m_after["versions"] if v["build"] and v["build"]["ok"]), 2)
        self.assertEqual(sum(1 for v in m_after["versions"] if v["build"] and not v["build"]["ok"]), 1)
        self.assertIn("# pdfmd-name copy:x | y", (self.root / ".backups" / "m.hst").read_text(encoding="utf-8"))
        self.assertEqual(unpacked_m.read_text(encoding="utf-8"), old_m_hst)

    def test_3_unicode_digits_and_huge_numbers_in_hst_and_copy_names(self):
        from pdfmd_history import record, versions

        for label, bad in (
            ("sup", "line=\u00b2 took=\u00b2"),
            ("huge", "line=" + "9" * 5000 + " took=" + "9" * 5000),
            ("arabic", "line=\u0662 took=\u0661.\u0665"),
        ):
            sub = self.root / label
            sub.mkdir()
            (sub / "n.md").write_text("x\n", encoding="utf-8")
            (sub / ".backups").mkdir()
            (sub / ".backups" / "n.hst").write_text(
                f"# pdfmd-failed 2026-01-01 10:00:00 | e | bid=a {bad}\n"
                "\u0662\u0660\u0662\u0666-\u0660\u0661-\u0660\u0661 \u0661\u0660:\u0660\u0660:\u0660\u0660 | compiled | bad date\n",
                encoding="utf-8",
            )
            core = self.serve(sub, fake_build=True)
            st, listed = core.handle("GET", "/api/history?path=n.md")
            self.assertEqual(st, 200, listed)
            self.assertEqual(len(listed["versions"]), 1)
            self.assertIsNone(listed["versions"][0]["build"]["line"])
            self.assertIsNone(listed["versions"][0]["build"]["seconds"])
            st, named = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "q"})
            self.assertEqual(st, 200, named)
            st, saved = self.save_text(core, "n.md", "y\n")
            self.assertEqual(st, 200, saved)
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Err"}):
                st, started = core.handle("POST", "/api/build", {"file": "n.md"})
                self.assertEqual(st, 202, started)
                _wait_job(core, started["job"])
            # Query limit with unicode or huge digits -> clean 400
            for bad_lim in ("\u00b2", "\u0665", "9" * 5000):
                st_l, err_l = core.handle("GET", f"/api/history?path=n.md&limit={bad_lim}")
                self.assertEqual(st_l, 400, err_l)
                self.assertEqual(err_l["code"], "limit")
            core.close()

        # Copy names with huge collision counters or unicode digits never raise
        doc = self.make("copycheck.md", "x\n")
        key_huge = record.backup_sort_key_from_parts("copycheck.20260101-100000-" + "9" * 5000 + ".md.bak", 100.0, doc)
        self.assertIsInstance(key_huge, tuple)
        key_uni = record.backup_sort_key_from_parts("copycheck.\u0662\u0660\u0662\u0666\u0660\u0661\u0660\u0661-\u0661\u0660\u0660\u0660\u0660\u0660.md.bak", 100.0, doc)
        self.assertEqual(key_uni[0], 100.0)
        v = versions.Version(100.0, "backup", "20260101100000", "copycheck.20260101-100000.md.bak", document=doc)
        self.assertIsNone(versions.resolve("\u00b2", [v]))
        self.assertIsNone(versions.resolve("\u0661", [v]))
        self.assertIsNone(versions.resolve("9" * 5000, [v]))

    def test_4_damaged_hst_not_overwritten_by_terminal_writers(self):
        from pdfmd_history import hst, record

        doc = self.make("n.md", "# T\n\nBody.\n\n<!-- ============================================================\n     BUILD NOTES\n\n     Compiled with pdfmd v3.36.0 -- 2026-01-01 10:00:00\n     ============================================================ -->\n")
        bad_bytes = b"# pdfmd-name copy:x | Important\n2026-01-01 10:00:00 | note | caf\xe9\n"
        hst_path = self.make(".backups/n.hst", bad_bytes)

        # 1. record.write_history does not overwrite damaged .hst and emits warning with diagnostic id
        emitted: list[tuple] = []
        with mock.patch("pdfmd_history.record.emit", side_effect=lambda *a, **kw: emitted.append((a, kw))):
            ok = record.write_history(hst_path, hst.Entry("2026-01-02 10:00:00", "compiled", "new"), doc, [], False)
        self.assertFalse(ok)
        self.assertEqual(hst_path.read_bytes(), bad_bytes)
        self.assertTrue(any(a[0] == "warning" and a[1] for a, _ in emitted), emitted)

        # 2. hst.add_entry refuses damaged .hst without overwriting
        with self.assertRaises(hst.HstDamaged):
            hst.add_entry(hst_path, hst.Entry("2026-01-02 10:00:00", "note", "new"), "n.md")
        self.assertEqual(hst_path.read_bytes(), bad_bytes)

        # 3. --history-to-file and --history-to-notes do not overwrite damaged .hst
        orig_doc = doc.read_text(encoding="utf-8")
        done_to_file = self.run_cli("--history-to-file", "n.md")
        self.assertNotEqual(done_to_file.returncode, 0)
        self.assertEqual(hst_path.read_bytes(), bad_bytes)
        self.assertEqual(doc.read_text(encoding="utf-8"), orig_doc)

        done_to_notes = self.run_cli("--history-to-notes", "n.md")
        self.assertNotEqual(done_to_notes.returncode, 0)
        self.assertEqual(hst_path.read_bytes(), bad_bytes)
        self.assertEqual(doc.read_text(encoding="utf-8"), orig_doc)

    def test_5_writers_use_hst_lock_and_never_proceed_unlocked(self):
        from pdfmd_history import hst, record

        # 5a: finish_history(False) holds hst.locked() so concurrent set_version_name cannot be overwritten
        doc = self.make("n.md", "x\n")
        hst_path = self.root / ".backups" / "n.hst"
        before = hst.render([hst.Entry("2026-01-01 10:00:00", "compiled", "old")], "n.md").encode("utf-8")
        hst_path.parent.mkdir(parents=True, exist_ok=True)
        hst_path.write_bytes(before)
        hst.add_entry(hst_path, hst.Entry("2026-01-02 10:00:00", "compiled", "new"), "n.md")
        after = hst_path.read_bytes()

        lock_calls: list[Path] = []
        orig_locked = hst.locked

        def spy_locked(p, *args, **kwargs):
            lock_calls.append(p)
            return orig_locked(p, *args, **kwargs)

        pdfmd.BUILD["history-pending"] = [(hst_path, None, doc, {}, before, after)]
        with mock.patch("pdfmd_history.hst.locked", side_effect=spy_locked):
            record.finish_history(False)
        self.assertTrue(any(p.resolve() == hst_path.resolve() for p in lock_calls), "finish_history(False) must acquire hst.locked")
        self.assertEqual(hst_path.read_bytes(), before)

        # Also verify if another process holds the lock with timeout=0, finish_history(False) writes nothing
        hst_path.write_bytes(after)
        pdfmd.BUILD["history-pending"] = [(hst_path, None, doc, {}, before, after)]
        self.write_config("options:\n  history-lock-seconds: 0\n")
        with hst.locked(hst_path):
            emitted: list[tuple] = []
            # Run finish_history in another thread so it contends with the held lock
            def run_finish():
                with mock.patch("pdfmd_history.record.emit", side_effect=lambda *a, **kw: emitted.append((a, kw))):
                    record.finish_history(False)
            th = threading.Thread(target=run_finish)
            th.start()
            th.join(timeout=5)
            self.assertFalse(th.is_alive())
            self.assertEqual(hst_path.read_bytes(), after)
            self.assertTrue(any(a[0] == "warning" and a[1] for a, _ in emitted), emitted)
        self.write_config("")

        # 5b: --history-to-file and --history-to-notes acquire hst.locked()
        doc2 = self.make(
            "m.md",
            "# M\n\n<!-- ============================================================\n"
            "     BUILD NOTES\n\n"
            "     Compiled with pdfmd v3.36.0 -- 2026-01-01 10:00:00\n"
            "     ============================================================ -->\n",
        )
        m_hst = self.root / ".backups" / "m.hst"
        lock_calls.clear()
        args_tf = types.SimpleNamespace(
            merge_history=None, out=None, path=[doc2], metadata_file=None,
            history_to_file=True, history_to_notes=False, dry_run=False,
        )
        from pdfmd_history import backups as hist_backups
        with mock.patch("pdfmd_history.hst.locked", side_effect=spy_locked):
            rc = hist_backups.history_command(args_tf)
        self.assertEqual(rc, 0)
        self.assertTrue(any(p.resolve() == m_hst.resolve() for p in lock_calls), "--history-to-file must acquire hst.locked")

        lock_calls.clear()
        args_tn = types.SimpleNamespace(
            merge_history=None, out=None, path=[doc2], metadata_file=None,
            history_to_file=False, history_to_notes=True, dry_run=False,
        )
        with mock.patch("pdfmd_history.hst.locked", side_effect=spy_locked):
            rc = hist_backups.history_command(args_tn)
        self.assertEqual(rc, 0)
        self.assertTrue(any(p.resolve() == m_hst.resolve() for p in lock_calls), "--history-to-notes must acquire hst.locked")

        # 5c: locked() NEVER yields when the OS lock cannot be acquired (Unix or Windows)
        fake_msvcrt = types.SimpleNamespace(
            LK_NBLCK=2, LK_LOCK=1, LK_UNLCK=0,
            locking=mock.Mock(side_effect=OSError(errno.EDEADLK, "Resource deadlock avoided")),
        )
        lock_dir = self.base / "locks"
        lock_dir.mkdir(exist_ok=True)
        with mock.patch("pdfmd_history.hst._lock_folders", return_value=[lock_dir]), \
             mock.patch.object(hst.os, "name", "nt"), \
             mock.patch.dict(sys.modules, {"msvcrt": fake_msvcrt}):
            entered = False
            with self.assertRaises(hst.HstLockTimeout):
                with hst.locked(hst_path, timeout=0):
                    entered = True
            self.assertFalse(entered)

    def test_6_same_stem_files_isolate_failed_builds_and_trimming(self):
        self.make("a.md", "md\n")
        self.make("a.tex", "\\documentclass{article}\n\\begin{document}x\\end{document}\n")
        core = self.serve(fake_build=True)
        core.history_keep_failed = 2

        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "MDERR"}):
            _, started = core.handle("POST", "/api/build", {"file": "a.md"})
            _wait_job(core, started["job"])

        st_tex, tex_list = core.handle("GET", "/api/history?path=a.tex")
        self.assertEqual(st_tex, 200, tex_list)
        self.assertEqual([v for v in tex_list["versions"] if v["build"] and not v["build"]["ok"]], [])

        for i in range(2):
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": f"TEXERR {i}"}):
                _, started = core.handle("POST", "/api/build", {"file": "a.tex"})
                _wait_job(core, started["job"])

        st_md, md_list = core.handle("GET", "/api/history?path=a.md")
        st_tex2, tex_list2 = core.handle("GET", "/api/history?path=a.tex")
        md_errs = [v["build"]["error"] for v in md_list["versions"] if v["build"] and not v["build"]["ok"]]
        tex_errs = [v["build"]["error"] for v in tex_list2["versions"] if v["build"] and not v["build"]["ok"]]
        self.assertEqual(md_errs, ["MDERR"])
        self.assertEqual(tex_errs, ["TEXERR 1", "TEXERR 0"])

    def test_7_backup_keep_never_prunes_or_counts_named_version(self):
        from pdfmd_history import backups as hist_backups

        doc = self.make("n.md", "v0\n")
        self.make("metadata.yaml", "pdfmd-options:\n  backup: {enabled: true, keep: 1}\n")
        core = self.serve()
        t0 = datetime(2026, 12, 30, 10, 0, 0)
        with mock.patch("pdfmd_history.keep._now", return_value=t0):
            st, named = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "Submitted"})
            self.assertEqual(st, 200, named)
        named_file = self.root / named["version"]["id"].removeprefix("copy:")
        self.assertTrue(named_file.is_file())

        # Build 1 -> keeps unnamed v1; named v0 stays and is not counted!
        doc.write_text("v1\n", encoding="utf-8")
        with mock.patch("pdfmd_history.record.datetime") as dt:
            dt.now.return_value = t0 + timedelta(seconds=10)
            dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            hist_backups.backup_after_success(doc, [self.root / "metadata.yaml"], True, False)
        self.assertTrue(named_file.is_file(), "backup.keep must not delete a named copy")
        baks_after_1 = sorted(p.name for p in (self.root / ".backups").glob("*.bak"))
        self.assertEqual(len(baks_after_1), 2)

        # Build 2 -> keeps unnamed v2, prunes unnamed v1, STILL keeps named v0!
        doc.write_text("v2\n", encoding="utf-8")
        with mock.patch("pdfmd_history.record.datetime") as dt:
            dt.now.return_value = t0 + timedelta(seconds=20)
            dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            hist_backups.backup_after_success(doc, [self.root / "metadata.yaml"], True, False)
        self.assertTrue(named_file.is_file(), "backup.keep must still keep named copy after second prune")
        baks_after_2 = sorted(p.name for p in (self.root / ".backups").glob("*.bak"))
        self.assertEqual(len(baks_after_2), 2)

    def test_8_named_failed_build_kept_not_counted_and_id_stable(self):
        self.make("n.md", "x\n")
        core = self.serve(fake_build=True)
        core.history_keep_failed = 2
        t0 = datetime(2026, 12, 30, 10, 0, 0)

        for i in range(2):
            with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(seconds=i * 10)), \
                 mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": f"Fail {i}"}):
                _, started = core.handle("POST", "/api/build", {"file": "n.md"})
                _wait_job(core, started["job"])

        st, v1 = core.handle("GET", "/api/history?path=n.md")
        self.assertEqual(st, 200, v1)
        standalone = [v for v in v1["versions"] if v["source"] == "build"][0]
        named_id = standalone["id"]
        st, named = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": named_id, "name": "first look"})
        self.assertEqual(st, 200, named)

        # Two more failing builds so the first unnamed one is dropped beyond keep=2
        for i in (2, 3):
            with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(seconds=i * 10)), \
                 mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": f"Fail {i}"}):
                _, started = core.handle("POST", "/api/build", {"file": "n.md"})
                _wait_job(core, started["job"])

        st, v2 = core.handle("GET", "/api/history?path=n.md")
        self.assertEqual(st, 200, v2)
        by_id = {v["id"]: v for v in v2["versions"]}
        self.assertIn(named_id, by_id, f"named failed build lost its id: {v2['versions']}")
        self.assertEqual(by_id[named_id]["title"], "first look")
        # 2 unnamed failed builds + 1 named failed build = 3 failed builds total
        failed_rows = [v for v in v2["versions"] if v["build"] and not v["build"]["ok"]]
        self.assertEqual(len(failed_rows), 3)

    def test_9_handwritten_hst_lines_preserved_verbatim(self):
        self.make("n.md", "x\n")
        original = (
            "\ufeff# mine one\r\n"
            "2026-01-01 10:00:00 | note | first | my own words after a bar | k=v\r\n"
            "\r\n"
            "free text\r\n"
            "# pdfmd history of my thoughts: keep\r\n"
            "2026-01-02 10:00:00 | sent | to X\x0btail"
        )
        hst_path = self.make(".backups/n.hst", original.encode("utf-8"))
        core = self.serve(fake_build=True)

        st, named = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "nm"})
        self.assertEqual(st, 200, named)
        raw_after = hst_path.read_bytes().decode("utf-8")
        self.assertTrue(raw_after.startswith("\ufeff"))
        for expected in (
            "# mine one\r\n",
            "2026-01-01 10:00:00 | note | first | my own words after a bar | k=v\r\n",
            "\r\nfree text\r\n",
            "# pdfmd history of my thoughts: keep\r\n",
            "2026-01-02 10:00:00 | sent | to X\x0btail",
        ):
            self.assertIn(expected, raw_after)
        self.assertNotIn("# free text", raw_after)

        # Clearing the name restores the exact original bytes
        st, cleared = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": named["version"]["id"], "name": ""})
        self.assertEqual(st, 200, cleared)
        self.assertEqual(hst_path.read_bytes(), original.encode("utf-8"))

    def test_10_symlink_hst_inside_project_writes_target_and_keeps_link(self):
        if not can_symlink():
            self.skipTest("symlinks unavailable")
        self.make("n.md", "x\n")
        real_hst = self.make("real.hst", "# r\n")
        (self.root / ".backups").mkdir(exist_ok=True)
        link = self.root / ".backups" / "n.hst"
        link.symlink_to("../real.hst")

        core = self.serve(fake_build=True)
        st, named = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "nm"})
        self.assertEqual(st, 200, named)
        self.assertTrue(link.is_symlink(), ".backups/n.hst symlink was replaced by a plain file")
        real_text = real_hst.read_text(encoding="utf-8")
        self.assertIn("# r\n", real_text)
        self.assertIn("nm", real_text)

        # A link that the system cannot open though its target is there (Windows, one written with "/"): nothing of the target is lost.
        from pdfmd_history import hst
        exists = os.path.exists
        with mock.patch.object(hst.os.path, "exists", lambda path: Path(path) != link and exists(path)):
            hst.set_version_name(link, "copy:.backups/x.md.bak", "other", "n.md", project_root=self.root)
        real_text = real_hst.read_text(encoding="utf-8")
        for part in ("# r\n", "nm", "other"):
            self.assertIn(part, real_text)

        with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Sym error."}):
            _, started = core.handle("POST", "/api/build", {"file": "n.md"})
            _wait_job(core, started["job"])
        self.assertTrue(link.is_symlink())
        self.assertIn("Sym error.", real_hst.read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
    def test_a_linked_hst_is_followed_only_to_a_hst_of_the_document(self):
        if not can_symlink():
            self.skipTest("symlinks unavailable")
        stamped = "---\npdfmd-options:\n  stamp: {store: file, enabled: true}\n---\nx\n"
        outside = self.base / "shellrc"
        outside.write_text("export A=1\n", encoding="utf-8")
        inside = self.make("run.sh", "echo hi\n")
        if os.name != "nt":
            outside.chmod(0o600)
        self.make("n.md", stamped)
        (self.root / ".backups").mkdir(exist_ok=True)
        link = self.root / ".backups" / "n.hst"
        for target in ("../../shellrc", "../../made.hst", "../run.sh"):        # outside, outside and not there yet, inside but no history
            with self.subTest(target=target):
                link.symlink_to(target)
                done = self.run_cli("n.md", "--to", "html")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("history not recorded", done.stderr + done.stdout)
                for command in ("--history-to-file", "--history-to-notes"):
                    self.run_cli(command, "n.md")
                core = self.serve(fake_build=True)
                st, _ = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "nm"})
                self.assertGreaterEqual(st, 400)
                core.close()
                self.assertEqual(outside.read_text(encoding="utf-8"), "export A=1\n")
                self.assertEqual(inside.read_text(encoding="utf-8"), "echo hi\n")
                self.assertFalse((self.base / "made.hst").exists())
                if os.name != "nt":
                    self.assertEqual(outside.stat().st_mode & 0o777, 0o600)
                link.unlink()
        real = self.make("real.hst", "# r\n")
        if os.name != "nt":
            real.chmod(0o600)
        link.symlink_to("../real.hst")
        self.assertEqual(self.run_cli("n.md", "--to", "html").returncode, 0)
        self.assertTrue(link.is_symlink())
        self.assertIn("compiled", real.read_text(encoding="utf-8"))
        if os.name != "nt":
            self.assertEqual(real.stat().st_mode & 0o777, 0o600, "a followed file keeps its own permissions")

    @unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
    def test_an_unpacked_history_is_not_taken_from_outside(self):
        if not can_symlink():
            self.skipTest("symlinks unavailable")
        (self.base / "secret.hst").write_text("token=abc\n", encoding="utf-8")
        self.make("n.md", "x\n")
        (self.root / "n.unpacked").mkdir()
        (self.root / "n.unpacked" / "n.hst").symlink_to("../../secret.hst")
        done = self.run_cli("n.md", "--stamp", "--stamp-store", "file", "--to", "html")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("token", (self.root / ".backups" / "n.hst").read_text(encoding="utf-8"))

    def test_a_last_line_without_an_end_is_not_glued(self):
        from pdfmd_history import hst

        name = hst.name_line("copy:zz", "Old name")
        for before in (hst._header_line("n.md"), hst._header_line("n.md") + "\n" + name, "2026-01-01 10:00:00 | note | hi"):
            with self.subTest(before=before):
                self.make("n.md", "x\n")
                path = self.make(".backups/n.hst", before)
                core = self.serve(fake_build=True)
                st, named = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "NEW"})
                self.assertEqual((st, named["version"]["title"]), (200, "NEW"))
                self.assertLessEqual(set(before.split("\n")), set(path.read_text(encoding="utf-8").split("\n")))
                path.write_text(before, encoding="utf-8")
                with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "It failed."}):
                    _, started = core.handle("POST", "/api/build", {"file": "n.md"})
                    _wait_job(core, started["job"])
                lines = path.read_text(encoding="utf-8").split("\n")
                self.assertLessEqual(set(before.split("\n")), set(lines))
                self.assertTrue(any(line.startswith(hst.FAILED_PREFIX) and "It failed." in line for line in lines), lines)
                core.close()

    def test_a_copy_is_not_cleared_while_it_is_being_named(self):
        from pdfmd_history import hst

        self.write_config("options:\n  history-minutes: -1\n  history-keep: 2\n")
        self.make("n.md", "v0\n")
        core = self.serve()
        t0 = datetime(2026, 12, 30, 10, 0, 0)
        for i in range(1, 3):
            with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(seconds=i)):
                self.assertEqual(self.save_text(core, "n.md", f"v{i}\n")[0], 200)
        _, listed = core.handle("GET", "/api/history?path=n.md")
        oldest, real = listed["versions"][-1]["id"], hst.set_version_name

        def slow(*args, **kwargs):                # a save comes in just before the name is written
            for i in range(3, 6):
                with mock.patch("pdfmd_history.keep._now", return_value=t0 + timedelta(seconds=i)):
                    self.assertEqual(self.save_text(core, "n.md", f"v{i}\n")[0], 200)
            return real(*args, **kwargs)

        with mock.patch("pdfmd_history.hst.set_version_name", side_effect=slow):
            st, named = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": oldest, "name": "KEEP"})
        self.assertEqual((st, named.get("version", {}).get("title")), (200, "KEEP"), named)

    def test_a_copy_of_the_persons_own_beside_the_text_hides_nothing(self):
        self.make("a.md", "x\n")
        self.make("a.md.bak", "old\n")
        self.make(".backups/a.md.bak.before-submission", "sent\n")
        _, listed = self.serve().handle("GET", "/api/history?path=a.md")
        self.assertIn("copy:.backups/a.md.bak.before-submission", [v["id"] for v in listed["versions"]])

    def test_a_lock_folder_that_takes_no_file_is_left_for_the_temporary_one(self):
        from pdfmd_history import hst

        if os.name == "nt" or os.geteuid() == 0:
            self.skipTest("needs folder permissions")
        shut = self.base / "shut"
        shut.mkdir()
        shut.chmod(0o500)
        try:
            with mock.patch("pdfmd_history.hst._lock_folders", return_value=[shut, self.base / "other"]), hst.locked(self.root / "n.hst"):
                self.assertTrue(any((self.base / "other").iterdir()))
        finally:
            shut.chmod(0o700)

    def test_11_held_lock_times_out_and_does_not_block_saves(self):
        from pdfmd_history import hst, record
        from pdfmd_setup import inventory, registry

        # Setting registration & user-only enforcement
        self.assertEqual(inventory.OPTIONS.get("history-lock-seconds"), "options.history-lock-seconds")
        self.assertEqual(registry.UNSET.get("options.history-lock-seconds"), "5")
        self.assertIn("options.history-lock-seconds", {row.key for row in registry.settings_for(())})
        self.make("n.md", "---\npdfmd-options:\n  history-lock-seconds: 0\n---\nx\n")
        self.make(".pdfmd/config.yaml", "options:\n  history-lock-seconds: 0\n")
        self.assertEqual(hst.history_lock_seconds(), 5)

        self.write_config("options:\n  history-lock-seconds: 0.4\n")
        core = self.serve(fake_build=True)
        st, _ = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "a"})
        self.assertEqual(st, 200)
        h = self.root / ".backups" / "n.hst"

        holder_code = (
            "import sys, time\n"
            "from pathlib import Path\n"
            "sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / 'lib')]\n"
            "import pdfmd\n"
            "from pdfmd_history import hst\n"
            "with hst.locked(Path(sys.argv[2]), timeout=5):\n"
            "    print('LOCKED', flush=True)\n"
            "    time.sleep(float(sys.argv[3]))\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", holder_code, str(ROOT), str(h), "2.0"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        try:
            ready = proc.stdout.readline().strip()
            self.assertEqual(ready, "LOCKED", proc.stderr.read() if proc.poll() is not None else "")

            name_res: list[tuple[int, dict]] = []
            th = threading.Thread(target=lambda: name_res.append(core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "b"})))
            th.start()
            time.sleep(0.1)

            # Save must NOT be blocked by studio.lock while naming waits for hst.locked()
            t_save = time.monotonic()
            st_save, ans_save = self.save_text(core, "n.md", "zz\n")
            save_elapsed = time.monotonic() - t_save
            self.assertEqual(st_save, 200, ans_save)
            self.assertLess(save_elapsed, 0.35, f"save took {save_elapsed:.2f}s while naming waited on lock")

            th.join(timeout=5)
            self.assertFalse(th.is_alive())
            self.assertEqual(len(name_res), 1)
            self.assertGreaterEqual(name_res[0][0], 400)
            self.assertEqual(name_res[0][1]["code"], "locked")

            # Failed build under held lock also goes on and reports keeps.failed.code == "locked"
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": "Locked fail"}):
                _, started = core.handle("POST", "/api/build", {"file": "n.md"})
                end = _wait_job(core, started["job"])
                self.assertFalse(end["ok"])
                self.assertEqual(end["keeps"]["failed"]["code"], "locked")

            # 0 = do not wait; terminal write_history warns and writes nothing
            self.write_config("options:\n  history-lock-seconds: 0\n")
            t0 = time.monotonic()
            emitted: list[tuple] = []
            with mock.patch("pdfmd_history.record.emit", side_effect=lambda *a, **kw: emitted.append((a, kw))):
                ok = record.write_history(h, hst.Entry("2026-01-02 10:00:00", "compiled", "locked"), self.root / "n.md", [], False)
            self.assertFalse(ok)
            self.assertLess(time.monotonic() - t0, 0.3)
            self.assertTrue(any(a[0] == "warning" and a[1] == "history-write" for a, _ in emitted), emitted)
        finally:
            proc.communicate(timeout=5)

        # Negative = wait as long as it takes (waits for holder to finish and succeeds)
        self.write_config("options:\n  history-lock-seconds: -1\n")
        proc2 = subprocess.Popen(
            [sys.executable, "-c", holder_code, str(ROOT), str(h), "0.4"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        try:
            self.assertEqual(proc2.stdout.readline().strip(), "LOCKED")
            st_ok, ans_ok = core.handle("PUT", "/api/history/name", {"path": "n.md", "id": "now", "name": "waited"})
            self.assertEqual(st_ok, 200, ans_ok)
            self.assertEqual(ans_ok["version"]["title"], "waited")
        finally:
            proc2.communicate(timeout=5)

    def test_12_duplicate_failed_lines_get_unique_ids_and_paging_ends(self):
        self.make("n.md", "x\n")
        self.make(".backups/n.hst", "# pdfmd-failed 2026-01-01 10:00:00 | e | bid=a\n" * 3)
        core = self.serve()

        seen_ids: list[str] = []
        before = ""
        pages = 0
        while pages < 8:
            qs = "/api/history?path=n.md&limit=1" + (f"&before={before}" if before else "")
            st, ans = core.handle("GET", qs)
            self.assertEqual(st, 200, ans)
            pages += 1
            if not ans["versions"]:
                break
            seen_ids.append(ans["versions"][-1]["id"])
            before = ans["versions"][-1]["id"]
            if not ans["more"]:
                break
        self.assertEqual(pages, 3)
        self.assertEqual(len(set(seen_ids)), 3)

    def test_terminal_and_server_writing_same_hst_concurrently(self):
        self.make("report.md", "# T\n\nBody.\n")
        ids = []
        for i in range(6):
            fname = f".backups/report.20261001-1000{i:02d}.md.bak"
            self.make(fname, f"# T\n\nV{i}.\n")
            ids.append(f"copy:{fname}")

        server_code = """
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / "lib")]
import pdfmd
from pdfmd_serve.commands import serve_core
core = serve_core(Path(sys.argv[2]))
for ident, label in json.loads(sys.argv[3]):
    st, ans = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": ident, "name": label})
    assert st == 200, ans
core.close()
"""
        terminal_code = """
import sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / "lib")]
import pdfmd
from pdfmd_history import hst, record
doc = Path(sys.argv[2]) / "report.md"
h = Path(sys.argv[2]) / ".backups" / "report.hst"
for i in range(6):
    entry = hst.Entry(f"2026-10-02 10:00:{i:02d}", "compiled", f"term {i}", (("out", "report.pdf"),))
    assert record.write_history(h, entry, doc, [], False)
"""
        pairs = [[ids[i], f"Srv {i}"] for i in range(6)]
        p_srv = subprocess.Popen(
            [sys.executable, "-c", server_code, str(ROOT), str(self.root), json.dumps(pairs)],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        p_term = subprocess.Popen(
            [sys.executable, "-c", terminal_code, str(ROOT), str(self.root)],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        _, err_s = p_srv.communicate(timeout=30)
        _, err_t = p_term.communicate(timeout=30)
        self.assertEqual(p_srv.returncode, 0, err_s)
        self.assertEqual(p_term.returncode, 0, err_t)

        core = self.serve()
        st, listed = core.handle("GET", "/api/history?path=report.md&limit=50")
        self.assertEqual(st, 200, listed)
        by_id = {v["id"]: v["title"] for v in listed["versions"]}
        for i, ident in enumerate(ids):
            self.assertEqual(by_id.get(ident), f"Srv {i}")
        ok_builds = [v for v in listed["versions"] if v["build"] and v["build"]["ok"]]
        self.assertEqual(len(ok_builds), 6)

    def test_mixed_project_a_md_a_tex_a_b_md_data_csv_md(self):
        self.write_config("options:\n  history-minutes: -1\n")
        self.make("a.md", "# A md\n")
        self.make("a.tex", "\\documentclass{article}\n\\begin{document}A tex\\end{document}\n")
        self.make("a.b.md", "# A.B md\n")
        self.make("data.csv.md", "# Data notes\n")
        self.make("data.csv", "x,y\n1,2\n")
        core = self.serve(fake_build=True)

        files = ("a.md", "a.tex", "a.b.md", "data.csv.md")
        for fname in files:
            st, named = core.handle("PUT", "/api/history/name", {"path": fname, "id": "now", "name": f"Name-{fname}"})
            self.assertEqual(st, 200, named)
            with mock.patch.dict(os.environ, {"FAKE_MODE": "fail", "FAKE_SUMMARY": f"Err-{fname}"}):
                _, started = core.handle("POST", "/api/build", {"file": fname})
                _wait_job(core, started["job"])

        for fname in files:
            st, listed = core.handle("GET", f"/api/history?path={fname}")
            self.assertEqual(st, 200, listed)
            titles = [v["title"] for v in listed["versions"] if v["title"]]
            errs = [v["build"]["error"] for v in listed["versions"] if v["build"] and not v["build"]["ok"]]
            self.assertEqual(titles, [f"Name-{fname}"], f"{fname}: {listed['versions']}")
            self.assertEqual(errs, [f"Err-{fname}"], f"{fname}: {listed['versions']}")

        # data.csv sees NONE of data.csv.md's copies, names, .hst, or failed builds
        st_csv, csv_list = core.handle("GET", "/api/history?path=data.csv")
        self.assertEqual(st_csv, 200, csv_list)
        self.assertEqual(csv_list["versions"], [])


if __name__ == "__main__":
    unittest.main()
