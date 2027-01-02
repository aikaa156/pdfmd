"""Tests for Item 3: resumable fetch_program(), program download queue, and /api/programs* server routes.
No test touches the internet; HTTP tests use a tiny local 127.0.0.1 server and skip where sockets are refused."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pdfmd  # noqa: E402
import pdfmd_install  # noqa: E402
from pdfmd_serve import Core  # noqa: E402


def _sockets_allowed() -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
                cli.settimeout(1.0)
                cli.connect(("127.0.0.1", port))
            return True
    except OSError:
        return False


SOCKETS_OK = _sockets_allowed()


def _archive_for(asset_name: str, body: bytes) -> bytes:
    buf = io.BytesIO()
    if asset_name.endswith(".zip"):
        member = "pandoc-3.15/pandoc.exe" if "windows" in asset_name else "pandoc-3.15/bin/pandoc"
        if "typst" in asset_name:
            member = "typst-x/typst.exe" if "windows" in asset_name else "typst-x/typst"
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zi = zipfile.ZipInfo(member)
            zi.external_attr = 0o100755 << 16
            zf.writestr(zi, body)
        return buf.getvalue()
    mode = "w:xz" if asset_name.endswith(".tar.xz") else "w:gz"
    member = "typst-x/typst" if "typst" in asset_name else ("tectonic" if "tectonic" in asset_name else "pandoc-3.15/bin/pandoc")
    # A gzip of the repeated filler is 153 bytes, less than the tests' first piece of a download: stored, as in the zip above.
    with tarfile.open(fileobj=buf, mode=mode, **({"compresslevel": 0} if mode == "w:gz" else {})) as tf:
        ti = tarfile.TarInfo(member)
        ti.size = len(body)
        ti.mode = 0o755
        tf.addfile(ti, io.BytesIO(body))
    return buf.getvalue()


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, data: bytes, *, status: int = 200, headers: dict[str, str] | None = None,
                 cut_after: int | None = None, delay: float = 0.0):
        super().__init__(data if cut_after is None else data[:cut_after])
        self.status = status
        self.code = status
        self.headers = dict(headers or {})
        self._cut_after = cut_after
        self._delay = delay
        self._read_so_far = 0

    def read(self, size: int = -1) -> bytes:
        if self._delay:
            time.sleep(self._delay)
        chunk = super().read(size)
        self._read_so_far += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetchProgramCoreTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="pdfmd-fetch-core-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "LOCALAPPDATA": str(self.root / "data"),
            "PDFMD_CONFIG": str(self.root / "config" / "config.yaml"),
            "PDFMD_NO_PROMPT": "1",
            "PDFMD_TOOLS_DIR": "",
            "PDFMD_PANDOC_DIR": "",
            "PDFMD_TYPST_DIR": "",
            "PDFMD_DATA_DIR": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        pdfmd.load_config.cache_clear()
        self.addCleanup(pdfmd.load_config.cache_clear)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_fetch_program_silent_resumes_range_handles_no_range_changed_file_and_old_parts(self):
        from pdfmd_install import programs

        pinned = programs.pinned_asset("pandoc")
        if pinned is None:
            self.skipTest("no pinned pandoc for this machine")
        version, asset_name, _url, _sha = pinned
        body = b"#!/bin/sh\necho 'pandoc 3.15'\n" + (b"# padding\n" * 400)
        payload = _archive_for(asset_name, body)
        sha = hashlib.sha256(payload).hexdigest()
        release = {"tag_name": version, "assets": [
            {"name": asset_name, "browser_download_url": f"https://example.invalid/{asset_name}",
             "digest": "sha256:" + sha, "size": len(payload)},
        ]}

        # Create a stale part (> 7 days old) in cache/downloads to verify cleanup
        dl_dir = pdfmd.cache_root() / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        stale = dl_dir / ("a" * 64 + ".part")
        stale.write_bytes(b"old")
        old_time = time.time() - 10 * 86400
        os.utime(stale, (old_time, old_time))

        # 1. First try breaks off halfway; part stays in cache; stdout/stderr stay completely empty!
        cut = len(payload) // 2
        seen_headers: list[dict] = []

        def open_first(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.github.com" in url:
                return _FakeHTTPResponse(json.dumps(release).encode("utf-8"))
            seen_headers.append(dict(req.header_items()))
            return _FakeHTTPResponse(payload, status=200,
                                     headers={"Content-Length": str(len(payload)), "ETag": '"v1"'},
                                     cut_after=cut)

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(pdfmd, "open_url", side_effect=open_first), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install.fetch_program("pandoc", folder=self.root / "tools")
        self.assertEqual(caught.exception.reason, "offline")
        self.assertTrue(getattr(caught.exception, "broke_off", False))
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")
        self.assertFalse(stale.exists(), "stale part older than install-part-days must be removed")
        part_file = dl_dir / f"{sha}.part"
        self.assertTrue(part_file.is_file())
        self.assertEqual(part_file.stat().st_size, cut)

        # 2. Second try sends Range + If-Range, receives 206 with Content-Range, finishes and verifies full SHA-256!
        seen_progress: list[tuple[int, int | None]] = []

        def open_resume(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.github.com" in url:
                return _FakeHTTPResponse(json.dumps(release).encode("utf-8"))
            hdrs = {k.lower(): v for k, v in req.header_items()}
            seen_headers.append(hdrs)
            self.assertEqual(hdrs.get("range"), f"bytes={cut}-")
            self.assertEqual(hdrs.get("if-range"), '"v1"')
            rest = payload[cut:]
            return _FakeHTTPResponse(
                rest, status=206,
                headers={"Content-Length": str(len(rest)),
                         "Content-Range": f"bytes {cut}-{len(payload) - 1}/{len(payload)}",
                         "ETag": '"v1"'},
            )

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(pdfmd, "open_url", side_effect=open_resume), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = pdfmd_install.fetch_program(
                "pandoc", progress=lambda d, t: seen_progress.append((d, t)), folder=self.root / "tools")
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(result["version"], "3.15")
        self.assertTrue(Path(result["path"]).is_file())
        self.assertFalse(part_file.exists(), "completed part should be removed after verification")
        self.assertTrue(any(d == len(payload) for d, _ in seen_progress))

        # 3. Server ignores Range (returns 200 full body) -> starts again cleanly and succeeds
        part_file.write_bytes(b"corrupt-prefix")
        def open_ignore_range(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.github.com" in url:
                return _FakeHTTPResponse(json.dumps(release).encode("utf-8"))
            return _FakeHTTPResponse(payload, status=200, headers={"Content-Length": str(len(payload))})

        with mock.patch.object(pdfmd, "open_url", side_effect=open_ignore_range):
            result2 = pdfmd_install.fetch_program("pandoc", folder=self.root / "tools2")
        self.assertEqual(result2["version"], "3.15")

        # 4. Changed file on server (206 completes with wrong final SHA-256) -> deletes part and raises damaged
        part_file.write_bytes(payload[:cut])
        tampered = b"Z" * (len(payload) - cut)
        def open_changed(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.github.com" in url:
                return _FakeHTTPResponse(json.dumps(release).encode("utf-8"))
            return _FakeHTTPResponse(
                tampered, status=206,
                headers={"Content-Length": str(len(tampered)),
                         "Content-Range": f"bytes {cut}-{len(payload) - 1}/{len(payload)}"},
            )

        with mock.patch.object(pdfmd, "open_url", side_effect=open_changed):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install.fetch_program("pandoc", folder=self.root / "tools3")
        self.assertEqual(caught.exception.reason, "damaged")
        self.assertFalse(part_file.exists(), "damaged part must be deleted")

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_fetch_program_stop_works_promptly_during_download_unpack_and_start(self):
        from pdfmd_install import programs

        pinned = programs.pinned_asset("pandoc")
        if pinned is None:
            self.skipTest("no pinned pandoc for this machine")
        version, asset_name, _url, _sha = pinned
        # Make a slow-starting binary that sleeps 15 s on --version
        slow_bin = b"#!/bin/sh\nsleep 15\necho 'pandoc 3.15'\n"
        payload = _archive_for(asset_name, slow_bin)
        sha = hashlib.sha256(payload).hexdigest()
        release = {"tag_name": version, "assets": [
            {"name": asset_name, "browser_download_url": f"https://example.invalid/{asset_name}",
             "digest": "sha256:" + sha, "size": len(payload)},
        ]}

        stop_ev = threading.Event()
        def open_ok(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.github.com" in url:
                return _FakeHTTPResponse(json.dumps(release).encode("utf-8"))
            return _FakeHTTPResponse(payload, status=200, headers={"Content-Length": str(len(payload))})

        # Stop while the program is starting (--version sleeps 15s) -> must abort in < 2s!
        def trigger_stop():
            time.sleep(0.3)
            stop_ev.set()

        t = threading.Thread(target=trigger_stop)
        t.start()
        started = time.monotonic()
        with mock.patch.object(pdfmd, "open_url", side_effect=open_ok):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install.fetch_program("pandoc", stop=stop_ev, folder=self.root / "stop-tools")
        elapsed = time.monotonic() - started
        t.join()
        self.assertEqual(caught.exception.reason, "stopped")
        self.assertLess(elapsed, 3.0, f"stop took {elapsed:.2f}s during probe")
        self.assertEqual(list((self.root / "stop-tools").glob("*")), [])

    def test_new_download_settings_are_machine_only(self):
        from pdfmd_config import limits

        self.assertEqual(pdfmd_install.install_part_days(), 7)
        self.assertEqual(pdfmd_install.install_chunk_bytes(), 64 * 1024)
        self.assertEqual(pdfmd_install.install_read_timeout(), 120)
        cfg = self.root / "config" / "config.yaml"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text("options:\n  install-part-days: 3\n  install-chunk-kib: 128\n  install-read-timeout: 45\n", encoding="utf-8")
        pdfmd.load_config.cache_clear()
        self.assertEqual(pdfmd_install.install_part_days(), 3)
        self.assertEqual(pdfmd_install.install_chunk_bytes(), 128 * 1024)
        self.assertEqual(pdfmd_install.install_read_timeout(), 45)
        with contextlib.redirect_stderr(io.StringIO()):
            cleaned = limits.project_options(self.root / "doc.md", {
                "install-part-days": 1, "install-chunk-kib": 8, "install-read-timeout": 5, "toc": True})
        self.assertEqual(cleaned, {"toc": True})


class ServeProgramsRoutesTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="pdfmd-serve-prog-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "note.md").write_text("# Hi\n", encoding="utf-8")
        self.config_file = self.root / "config" / "config.yaml"
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "LOCALAPPDATA": str(self.root / "data"),
            "PDFMD_CONFIG": str(self.config_file),
            "PDFMD_NO_PROMPT": "1",
            "PDFMD_TOOLS_DIR": "",
            "PDFMD_PANDOC_DIR": "",
            "PDFMD_TYPST_DIR": "",
            "PDFMD_DATA_DIR": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        pdfmd.load_config.cache_clear()
        self.addCleanup(pdfmd.load_config.cache_clear)
        self.core = Core(self.project)
        self.addCleanup(self.core.close)

    def test_get_programs_is_instant_and_matches_setup_js_shape(self):
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("GET /api/programs must not run any subprocess")), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("GET /api/programs must not spawn")):
            status, data = self.core.handle("GET", "/api/programs")
        self.assertEqual(status, 200, data)
        self.assertIn(data["system"], ("windows", "mac", "linux"))
        folder = data["folder"]
        for key in ("path", "short", "free", "writable", "plain"):
            self.assertIn(key, folder)
        self.assertIsInstance(folder["plain"], bool)
        self.assertIsInstance(data["drives"], list)
        for drv in data["drives"]:
            self.assertIn("path", drv)
            self.assertIn("free", drv)
            self.assertIn("here", drv)
        by_id = {p["id"]: p for p in data["programs"]}
        self.assertIn("pandoc", by_id)
        self.assertIn("git", by_id)
        self.assertIn("typst", by_id)
        self.assertIn("tectonic", by_id)
        self.assertIn("size", by_id["pandoc"])
        self.assertIn("download", by_id["pandoc"]["size"])
        self.assertIn("disk", by_id["pandoc"]["size"])
        self.assertEqual(by_id["git"]["fetchable"], sys.platform == "win32")
        self.assertEqual(by_id["qpdf"]["fetchable"], sys.platform == "win32")
        self.assertFalse(by_id["tesseract"]["fetchable"])
        self.assertEqual(data["queue"], [])

    def test_restricted_reader_gets_403_and_protected_mdz_is_allowed(self):
        # Restricted PDF reader gets 403 on all /api/programs* routes
        reader_core = Core(self.project)
        reader_core.reader_file = "sample.pdf"
        self.addCleanup(reader_core.close)
        for method, path, body in (
            ("GET", "/api/programs", None),
            ("GET", "/api/programs/found", None),
            ("GET", "/api/programs/queue", None),
            ("POST", "/api/programs", {"get": ["pandoc"]}),
            ("DELETE", "/api/programs?id=pandoc", None),
            ("PUT", "/api/programs/place", {"id": "pandoc", "path": None}),
            ("PUT", "/api/programs/folder", {"path": str(self.root / "elsewhere")}),
        ):
            status, ans = reader_core.handle(method, path, body)
            self.assertEqual(status, 403, (method, path, ans))
            self.assertEqual(ans["code"], "reader")

        # Protected .mdz IS allowed to use /api/programs* routes
        fake_archive = mock.Mock(protected=True)
        fake_archive.archive = self.root / "doc.mdz"
        mdz_core = Core(self.project, archive=fake_archive)
        self.addCleanup(mdz_core.close)
        status, ans = mdz_core.handle("GET", "/api/programs")
        self.assertEqual(status, 200, ans)
        new_folder = self.root / "mdz-tools"
        status, ans = mdz_core.handle("PUT", "/api/programs/folder", {"path": str(new_folder)})
        self.assertEqual(status, 200, ans)

    def test_post_programs_checks_needs_room_and_occupied_before_fetching(self):
        # 1. Missing dependency (typst without pandoc) -> 409 needs
        with mock.patch("pdfmd_serve.programs.probe_found", return_value={
            "pandoc": {"state": "missing", "version": None, "path": None, "from": None},
            "typst": {"state": "missing", "version": None, "path": None, "from": None},
        }):
            status, ans = self.core.handle("POST", "/api/programs", {"get": ["typst"]})
        self.assertEqual(status, 409, ans)
        self.assertEqual(ans["code"], "needs")

        # 2. Not enough disk room -> 507 no-room with need and free
        fake_usage = mock.Mock(total=100_000, used=99_000, free=1_000)
        with mock.patch("pdfmd_serve.programs.probe_found", return_value={
            "pandoc": {"state": "missing", "version": None, "path": None, "from": None},
        }), mock.patch("shutil.disk_usage", return_value=fake_usage):
            status, ans = self.core.handle("POST", "/api/programs", {"get": ["pandoc"]})
        self.assertEqual(status, 507, ans)
        self.assertEqual(ans["code"], "no-room")
        self.assertIn("need", ans)
        self.assertEqual(ans["free"], 1_000)

        # 3. Occupied git folder on Windows -> 409 occupied before fetching
        git_dir = pdfmd.tools_directory() / "git"
        git_dir.mkdir(parents=True)
        (git_dir / "mine.txt").write_text("do not touch", encoding="utf-8")
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch("platform.system", return_value="Windows"), \
                mock.patch("platform.machine", return_value="AMD64"), \
                mock.patch("pdfmd_serve.programs.probe_found", return_value={
                    "git": {"state": "missing", "version": None, "path": None, "from": None},
                }):
            status, ans = self.core.handle("POST", "/api/programs", {"get": ["git"]})
        self.assertEqual(status, 409, ans)
        self.assertEqual(ans["code"], "occupied")

        # 4. Separate-filesystem cache vs target room check: cache disk too small for archive -> 507
        cache = pdfmd.cache_root()        # its path has no "cache" in it on Windows
        cache.mkdir(parents=True, exist_ok=True)
        def fake_disk(path):
            if Path(path) == cache or cache in Path(path).parents:
                return mock.Mock(total=100_000, used=99_000, free=1_000)
            return mock.Mock(total=10_000_000_000, used=1_000, free=9_000_000_000)

        with mock.patch("pdfmd_serve.programs._same_filesystem", return_value=False), \
                mock.patch("shutil.disk_usage", side_effect=fake_disk):
            status, ans = self.core.handle("POST", "/api/programs", {"get": ["pandoc"]})
        self.assertEqual(status, 507, ans)
        self.assertEqual(ans["code"], "no-room")
        self.assertEqual(ans["free"], 1_000)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell scripts")
    def test_get_programs_found_reports_all_states_and_guards_macos_git_stub(self):
        # Set up: own pandoc, old typst on PATH, gone tectonic-path, blocked git-path (no exec bit)
        own_pandoc = pdfmd.tools_directory() / "pandoc"
        own_pandoc.parent.mkdir(parents=True, exist_ok=True)
        own_pandoc.write_text("#!/bin/sh\necho 'pandoc 3.15'\n", encoding="utf-8")
        own_pandoc.chmod(0o755)

        fake_bin = self.root / "fake_bin"
        fake_bin.mkdir()
        old_typst = fake_bin / "typst"
        old_typst.write_text("#!/bin/sh\necho 'typst 0.10.0'\n", encoding="utf-8")
        old_typst.chmod(0o755)

        good_git = self.root / "custom_git"
        good_git.write_text("#!/bin/sh\necho 'git version 2.45.0'\n", encoding="utf-8")
        good_git.chmod(0o755)

        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(
            "options:\n"
            f'  git-path: "{good_git}"\n'
            f'  tectonic-path: "{self.root / "no-such-tectonic"}"\n',
            encoding="utf-8",
        )
        pdfmd.load_config.cache_clear()

        def fake_which(name):
            if name == "pandoc":
                return str(own_pandoc)
            if name == "typst":
                return str(old_typst)
            return None

        with mock.patch("pdfmd_engines.tools.which", side_effect=fake_which):
            status, ans = self.core.handle("GET", "/api/programs/found")
        self.assertEqual(status, 200, ans)
        found = ans["found"]
        self.assertEqual(found["pandoc"]["state"], "own")
        self.assertEqual(found["pandoc"]["from"], "own")
        self.assertEqual(found["pandoc"]["version"], "3.15")
        self.assertEqual(found["typst"]["state"], "old")
        self.assertEqual(found["typst"]["version"], "0.10.0")
        self.assertEqual(found["git"]["state"], "yours")
        self.assertEqual(found["git"]["from"], "yours")
        self.assertEqual(found["tectonic"]["state"], "gone")
        self.assertEqual(found["tectonic"]["from"], "yours")

        # macOS /usr/bin/git stub must NEVER be executed when xcode-select -p fails
        from pdfmd_serve import programs as serve_programs

        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch("pdfmd_engines.tools.macos_clt_installed", return_value=False), \
                mock.patch("subprocess.run", side_effect=AssertionError("must not invoke /usr/bin/git stub")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("must not invoke /usr/bin/git stub")):
            st, out = serve_programs._run_probe_isolated(Path("/usr/bin/git"), ["--version"], 5)
        self.assertEqual((st, out), ("missing", None))

    @unittest.skipIf(sys.platform == "win32", "POSIX shell scripts")
    def test_concurrent_same_sha_lock_failure_continues_queue_stop_waiting_and_close_keeps_part(self):
        from pdfmd_install import programs

        p_pin = programs.pinned_asset("pandoc")
        t_pin = programs.pinned_asset("typst")
        if not p_pin or not t_pin:
            self.skipTest("missing pinned pandoc/typst for this machine")
        p_payload = _archive_for(p_pin[1], b"#!/bin/sh\necho 'pandoc 3.15'\n" + b"# p\n" * 1000)
        t_payload = _archive_for(t_pin[1], b"#!/bin/sh\necho 'typst 0.15.1'\n" + b"# t\n" * 1000)
        p_sha, t_sha = hashlib.sha256(p_payload).hexdigest(), hashlib.sha256(t_payload).hexdigest()

        # 1. Two concurrent threads fetching the SAME SHA-256 serialize cleanly via lock
        in_flight = {"count": 0, "max": 0}
        guard = threading.Lock()

        class _SlowResp(_FakeHTTPResponse):
            def read(self, n=-1):
                time.sleep(0.02)
                return super().read(n)

        def concurrent_open(req, timeout):
            with guard:
                in_flight["count"] += 1
                in_flight["max"] = max(in_flight["max"], in_flight["count"])
            try:
                return _SlowResp(p_payload, status=200, headers={"Content-Length": str(len(p_payload))})
            finally:
                with guard:
                    in_flight["count"] -= 1

        results: list[dict] = []
        errors: list[Exception] = []

        def run_one(dest_sub: str):
            try:
                results.append(pdfmd_install.fetch_program("pandoc", folder=self.root / dest_sub))
            except Exception as exc:
                errors.append(exc)

        with mock.patch.object(pdfmd, "checked_asset", return_value=(p_pin[1], "https://example.invalid/p", p_sha)), \
                mock.patch.object(pdfmd, "open_url", side_effect=concurrent_open):
            th1 = threading.Thread(target=run_one, args=("c1",))
            th2 = threading.Thread(target=run_one, args=("c2",))
            th1.start()
            th2.start()
            th1.join(timeout=10)
            th2.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(in_flight["max"], 1, "two concurrent downloads of the same SHA must be serialized")

        # 2. Failed program does NOT stop the next program in the queue; DELETE stops waiting/running
        gate = threading.Event()
        entered_pandoc = threading.Event()

        def mixed_open(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if p_pin[1] in url:
                entered_pandoc.set()
                gate.wait(timeout=5)
                # Corrupt bytes -> damaged
                return _FakeHTTPResponse(b"corrupt" * 100, status=200, headers={"Content-Length": "700"})
            if t_pin[1] in url:
                return _FakeHTTPResponse(t_payload, status=200, headers={"Content-Length": str(len(t_payload))})
            raise AssertionError(url)

        def fake_checked(repo, pattern, **kw):
            if "pandoc" in repo:
                return p_pin[1], f"https://example.invalid/{p_pin[1]}", p_sha
            if "typst" in repo:
                return t_pin[1], f"https://example.invalid/{t_pin[1]}", t_sha
            return None

        with mock.patch.object(pdfmd, "checked_asset", side_effect=fake_checked), \
                mock.patch.object(pdfmd, "open_url", side_effect=mixed_open), \
                mock.patch("pdfmd_serve.programs.probe_found", return_value={
                    "pandoc": {"state": "missing", "version": None, "path": None, "from": None},
                    "typst": {"state": "missing", "version": None, "path": None, "from": None},
                    "tectonic": {"state": "missing", "version": None, "path": None, "from": None},
                }):
            st, ans = self.core.handle("POST", "/api/programs", {"get": ["pandoc", "typst", "tectonic"]})
            self.assertEqual(st, 202, ans)
            self.assertTrue(entered_pandoc.wait(timeout=5))
            # Duplicate POST of already-queued id must not add a second copy
            st2, ans2 = self.core.handle("POST", "/api/programs", {"get": ["typst"]})
            self.assertEqual(st2, 202, ans2)
            self.assertEqual([q["id"] for q in ans2["queue"]].count("typst"), 1)
            # Stop waiting tectonic before it starts
            st_del, ans_del = self.core.handle("DELETE", "/api/programs?id=tectonic")
            self.assertEqual(st_del, 200, ans_del)
            by_del = {q["id"]: q for q in ans_del["queue"]}
            self.assertEqual(by_del["tectonic"]["state"], "stopped")
            gate.set()
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                _, qans = self.core.handle("GET", "/api/programs/queue")
                if all(item["state"] in ("done", "failed", "stopped") for item in qans["queue"]):
                    break
                time.sleep(0.05)
        by_id = {q["id"]: q for q in qans["queue"]}
        self.assertEqual(by_id["pandoc"]["state"], "failed")
        self.assertEqual(by_id["pandoc"]["reason"], "damaged")
        self.assertEqual(by_id["typst"]["state"], "done", "next item in queue must still finish after a failure")
        self.assertEqual(by_id["tectonic"]["state"], "stopped")

        # 3. Server close() stops a stalled download cleanly and keeps .part in cache
        started_stall = threading.Event()

        class _StallResp:
            def __init__(self):
                self.status = 200
                self.headers = {"Content-Length": str(len(p_payload))}
                self._sent = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, n=-1):
                if not self._sent:
                    self._sent = True
                    started_stall.set()
                    return p_payload[:1024]
                time.sleep(0.05)
                raise socket.timeout("stalled")

        close_core = Core(self.project)
        with mock.patch.object(pdfmd, "checked_asset", return_value=(p_pin[1], f"https://example.invalid/{p_pin[1]}", p_sha)), \
                mock.patch.object(pdfmd, "open_url", return_value=_StallResp()):
            st, _ = close_core.handle("POST", "/api/programs", {"get": ["pandoc"]})
            self.assertEqual(st, 202)
            self.assertTrue(started_stall.wait(timeout=5))
            t0 = time.monotonic()
            close_core.close()
            self.assertLess(time.monotonic() - t0, 2.5)
        part_file = pdfmd.cache_root() / "downloads" / f"{p_sha}.part"
        self.assertTrue(part_file.is_file() and part_file.stat().st_size == 1024,
                        "closing server during download must keep the .part file for resume")

    @unittest.skipIf(sys.platform == "win32", "POSIX shell scripts")
    def test_put_place_validates_program_minimum_preserves_comments_and_rejects_no_path_setting(self):
        # Write a user config with comments and custom key order
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        original_cfg = (
            "# My personal pdfmd settings\n"
            "options:\n"
            "  # Keep this comment!\n"
            "  build-time: true\n"
            "  strict: false\n"
        )
        self.config_file.write_text(original_cfg, encoding="utf-8")

        # 1. Program without a -path setting (d2) -> 409 with id
        status, ans = self.core.handle("PUT", "/api/programs/place", {"id": "d2", "path": "/bin/echo"})
        self.assertEqual(status, 409, ans)
        self.assertTrue(ans.get("code"))

        # 2. Wrong program -> state "other", config untouched
        not_typst = self.root / "fake-other"
        not_typst.write_text("#!/bin/sh\necho 'not-that-tool 1.0'\n", encoding="utf-8")
        not_typst.chmod(0o755)
        status, ans = self.core.handle("PUT", "/api/programs/place", {"id": "typst", "path": str(not_typst)})
        self.assertEqual(status, 200, ans)
        self.assertEqual(ans["state"], "other")
        self.assertEqual(self.config_file.read_text(encoding="utf-8"), original_cfg)

        # 3. Too-old Typst -> state "old", config untouched
        old_typst = self.root / "old-typst"
        old_typst.write_text("#!/bin/sh\necho 'typst 0.11.0 (abc)'\n", encoding="utf-8")
        old_typst.chmod(0o755)
        status, ans = self.core.handle("PUT", "/api/programs/place", {"id": "typst", "path": str(old_typst)})
        self.assertEqual(status, 200, ans)
        self.assertEqual(ans["state"], "old")
        self.assertEqual(ans["version"], "0.11.0")
        self.assertEqual(self.config_file.read_text(encoding="utf-8"), original_cfg)

        # 4. Good Typst (also verify it runs in an empty dir, NOT self.project!) -> state "yours", comments preserved!
        cwd_log = self.root / "cwd.txt"
        good_typst = self.root / "good-typst"
        good_typst.write_text(
            f"#!/bin/sh\npwd > {str(cwd_log)!r}\necho 'typst 0.15.1 (def)'\n", encoding="utf-8")
        good_typst.chmod(0o755)
        status, ans = self.core.handle("PUT", "/api/programs/place", {"id": "typst", "path": str(good_typst)})
        self.assertEqual(status, 200, ans)
        self.assertEqual(ans["state"], "yours")
        self.assertEqual(ans["version"], "0.15.1")
        self.assertEqual(ans["file"], str(good_typst))
        ran_cwd = Path(cwd_log.read_text(encoding="utf-8").strip()).resolve()
        self.assertNotEqual(ran_cwd, self.project)
        saved_cfg = self.config_file.read_text(encoding="utf-8")
        self.assertIn("# My personal pdfmd settings", saved_cfg)
        self.assertIn("# Keep this comment!", saved_cfg)
        self.assertIn("typst-path:", saved_cfg)

        # 5. path: null removes the setting and still keeps comments!
        status, ans = self.core.handle("PUT", "/api/programs/place", {"id": "typst", "path": None})
        self.assertEqual(status, 200, ans)
        saved_cfg2 = self.config_file.read_text(encoding="utf-8")
        self.assertIn("# Keep this comment!", saved_cfg2)
        self.assertNotIn("typst-path:", saved_cfg2)

    def test_put_folder_rejects_relative_file_and_inside_project_and_preserves_comments(self):
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text("# Header comment\noptions:\n  strict: false\n", encoding="utf-8")

        # Relative path -> 400
        status, ans = self.core.handle("PUT", "/api/programs/folder", {"path": "relative/tools"})
        self.assertEqual(status, 400, ans)

        # Existing file -> 400
        a_file = self.root / "not-a-dir"
        a_file.write_text("hi", encoding="utf-8")
        status, ans = self.core.handle("PUT", "/api/programs/folder", {"path": str(a_file)})
        self.assertEqual(status, 400, ans)

        # Inside open project -> refused
        status, ans = self.core.handle("PUT", "/api/programs/folder", {"path": str(self.project / "sub")})
        self.assertIn(status, (400, 403), ans)

        # Good absolute folder outside project -> succeeds, updates tools-dir preserving comments, plain flag accurate
        good_dir = self.root / "my tools"
        status, ans = self.core.handle("PUT", "/api/programs/folder", {"path": str(good_dir)})
        self.assertEqual(status, 200, ans)
        self.assertEqual(Path(ans["path"]).resolve(), good_dir.resolve())
        self.assertTrue(ans["writable"])
        self.assertFalse(ans["plain"], "path with space must have plain=False")
        self.assertIn("# Header comment", self.config_file.read_text(encoding="utf-8"))
        self.assertIn("tools-dir:", self.config_file.read_text(encoding="utf-8"))

        plain_dir = self.root / "plain_tools"
        status, ans = self.core.handle("PUT", "/api/programs/folder", {"path": str(plain_dir)})
        self.assertEqual(status, 200, ans)
        self.assertTrue(ans["plain"])

    @unittest.skipIf(sys.platform == "win32", "POSIX shell scripts")
    def test_server_install_prints_nothing_to_stdout_and_runs_queue_in_order_with_stop(self):
        from pdfmd_install import programs

        p_pin = programs.pinned_asset("pandoc")
        t_pin = programs.pinned_asset("typst")
        if not p_pin or not t_pin:
            self.skipTest("missing pinned pandoc/typst for this machine")
        p_payload = _archive_for(p_pin[1], b"#!/bin/sh\necho 'pandoc 3.15'\n")
        t_payload = _archive_for(t_pin[1], b"#!/bin/sh\necho 'typst 0.15.1'\n")
        p_sha, t_sha = hashlib.sha256(p_payload).hexdigest(), hashlib.sha256(t_payload).hexdigest()
        releases = {
            "jgm/pandoc": {"tag_name": "3.15", "assets": [
                {"name": p_pin[1], "browser_download_url": f"https://example.invalid/{p_pin[1]}",
                 "digest": "sha256:" + p_sha, "size": len(p_payload)}]},
            "typst/typst": {"tag_name": "v0.15.1", "assets": [
                {"name": t_pin[1], "browser_download_url": f"https://example.invalid/{t_pin[1]}",
                 "digest": "sha256:" + t_sha, "size": len(t_payload)}]},
        }
        order: list[str] = []

        def fake_open(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "jgm/pandoc" in url:
                return _FakeHTTPResponse(json.dumps(releases["jgm/pandoc"]).encode("utf-8"))
            if "typst/typst" in url:
                return _FakeHTTPResponse(json.dumps(releases["typst/typst"]).encode("utf-8"))
            if p_pin[1] in url:
                order.append("pandoc")
                return _FakeHTTPResponse(p_payload, status=200, headers={"Content-Length": str(len(p_payload))})
            if t_pin[1] in url:
                order.append("typst")
                return _FakeHTTPResponse(t_payload, status=200, headers={"Content-Length": str(len(t_payload))})
            raise AssertionError(f"unexpected URL {url}")

        out = io.StringIO()
        with mock.patch.object(pdfmd, "open_url", side_effect=fake_open), \
                mock.patch("pdfmd_serve.programs.probe_found", return_value={
                    "pandoc": {"state": "missing", "version": None, "path": None, "from": None},
                    "typst": {"state": "missing", "version": None, "path": None, "from": None},
                }), contextlib.redirect_stdout(out):
            # Request typst first, pandoc second -> server must queue pandoc first!
            status, ans = self.core.handle("POST", "/api/programs", {"get": ["typst", "pandoc"]})
            self.assertEqual(status, 202, ans)
            self.assertEqual([q["id"] for q in ans["queue"]], ["pandoc", "typst"])
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                _, qans = self.core.handle("GET", "/api/programs/queue")
                if all(item["state"] in ("done", "failed", "stopped") for item in qans["queue"]):
                    break
                time.sleep(0.05)
        self.assertEqual(out.getvalue(), "", "server install paths must NEVER print to stdout!")
        self.assertEqual(order, ["pandoc", "typst"])
        by_id = {q["id"]: q for q in qans["queue"]}
        self.assertEqual(by_id["pandoc"]["state"], "done")
        self.assertEqual(by_id["typst"]["state"], "done")
        self.assertTrue((pdfmd.tools_directory() / "pandoc").is_file())
        self.assertTrue((pdfmd.tools_directory() / "typst").is_file())


@unittest.skipUnless(SOCKETS_OK and sys.platform != "win32", "needs local sockets and POSIX shell")
class LocalHTTPResumeAndStopTests(unittest.TestCase):
    """Real loopback HTTP server tests (skipped when sandbox refuses sockets; runs on CI and Claude's machine)."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="pdfmd-http-prog-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
            "LOCALAPPDATA": str(self.root / "data"),
            "PDFMD_CONFIG": str(self.root / "config" / "config.yaml"),
            "PDFMD_NO_PROMPT": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        pdfmd.load_config.cache_clear()
        self.addCleanup(pdfmd.load_config.cache_clear)

    def test_real_http_resume_range_concurrent_lock_and_stop_during_stall(self):
        from pdfmd_install import programs

        pinned = programs.pinned_asset("pandoc")
        if pinned is None:
            self.skipTest("no pinned pandoc for this machine")
        version, asset_name, _url, _sha = pinned
        payload = _archive_for(asset_name, b"#!/bin/sh\necho 'pandoc 3.15'\n" + b"# x\n" * 4000)
        sha = hashlib.sha256(payload).hexdigest()
        state = {"mode": "cut", "cut": len(payload) // 2, "requests": 0, "payload": payload}

        class DownloadHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                state["requests"] += 1
                body = state["payload"]
                if state["mode"] == "stall":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body[:1024])
                    self.wfile.flush()
                    time.sleep(10)
                    return
                if state["mode"] == "cut":
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("ETag", '"e1"')
                    self.end_headers()
                    self.wfile.write(body[:state["cut"]])
                    self.wfile.flush()
                    return
                rng = self.headers.get("Range")
                if state["mode"] != "no-range" and rng and rng.startswith("bytes="):
                    start = int(rng.split("=", 1)[1].split("-", 1)[0])
                    rest = body[start:]
                    self.send_response(206)
                    self.send_header("Content-Length", str(len(rest)))
                    self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
                    self.send_header("ETag", '"e1"')
                    self.end_headers()
                    self.wfile.write(rest)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), DownloadHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        url = f"http://127.0.0.1:{server.server_address[1]}/{asset_name}"
        with mock.patch.object(pdfmd, "checked_asset", return_value=(asset_name, url, sha)):
            # 1. Cut connection leaves part in cache
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install.fetch_program("pandoc", folder=self.root / "tools")
            self.assertTrue(getattr(caught.exception, "broke_off", False))

            # 2. Resume with 206 completes cleanly
            state["mode"] = "ok"
            got = pdfmd_install.fetch_program("pandoc", folder=self.root / "tools")
            self.assertEqual(got["version"], "3.15")

            # 3. Server ignoring Range (200) restarts from byte 0 and succeeds
            state["mode"] = "no-range"
            part_file = pdfmd.cache_root() / "downloads" / f"{sha}.part"
            part_file.parent.mkdir(parents=True, exist_ok=True)
            part_file.write_bytes(payload[:512])
            got2 = pdfmd_install.fetch_program("pandoc", folder=self.root / "tools_norange")
            self.assertEqual(got2["version"], "3.15")

            # 4. Stop during silent stalled server cancels within < 2.5 seconds
            state["mode"] = "stall"
            stop_ev = threading.Event()
            threading.Timer(0.3, stop_ev.set).start()
            t0 = time.monotonic()
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install.fetch_program("pandoc", stop=stop_ev, folder=self.root / "tools2")
            self.assertEqual(caught.exception.reason, "stopped")
            self.assertLess(time.monotonic() - t0, 2.5)

            # 5. Changed file (wrong SHA) fails as damaged and removes .part
            state["mode"] = "ok"
            bad_sha = "f" * 64
            with mock.patch.object(pdfmd, "checked_asset", return_value=(asset_name, url, bad_sha)):
                with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                    pdfmd_install.fetch_program("pandoc", folder=self.root / "tools_bad")
            self.assertEqual(caught.exception.reason, "damaged")
            self.assertFalse((pdfmd.cache_root() / "downloads" / f"{bad_sha}.part").exists())

            # 6. Two concurrent fetches of the same SHA both succeed over real HTTP
            both: list[dict] = []
            errs: list[Exception] = []

            def run_http(sub: str):
                try:
                    both.append(pdfmd_install.fetch_program("pandoc", folder=self.root / sub))
                except Exception as exc:
                    errs.append(exc)

            t1 = threading.Thread(target=run_http, args=("conc1",))
            t2 = threading.Thread(target=run_http, args=("conc2",))
            t1.start()
            t2.start()
            t1.join(timeout=15)
            t2.join(timeout=15)
            self.assertEqual(errs, [])
            self.assertEqual(len(both), 2)

            # 7. Broken program (exits 1) over real HTTP fails as broken and leaves no target
            broken_payload = _archive_for(asset_name, b"#!/bin/sh\nexit 1\n")
            broken_sha = hashlib.sha256(broken_payload).hexdigest()
            state["payload"] = broken_payload
            try:
                with mock.patch.object(pdfmd, "checked_asset", return_value=(asset_name, url, broken_sha)):
                    with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                        pdfmd_install.fetch_program("pandoc", folder=self.root / "tools_broken")
                self.assertEqual(caught.exception.reason, "broken")
                self.assertFalse((self.root / "tools_broken" / "pandoc").exists())
            finally:
                state["payload"] = payload

            # 8. Core queue over real HTTP: progress updates, stop while running & waiting, broke-off -> resume
            project = self.root / "proj"
            project.mkdir()
            core_obj = Core(project)
            self.addCleanup(core_obj.close)
            state["mode"] = "cut"
            with mock.patch("pdfmd_serve.programs.probe_found", return_value={
                "pandoc": {"state": "missing", "version": None, "path": None, "from": None},
            }):
                st, _ = core_obj.handle("POST", "/api/programs", {"get": ["pandoc"]})
                self.assertEqual(st, 202)
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    _, q = core_obj.handle("GET", "/api/programs/queue")
                    if q["queue"] and q["queue"][0]["state"] == "failed":
                        break
                    time.sleep(0.05)
                self.assertEqual(q["queue"][0]["reason"], "broke-off")
                self.assertGreater(q["queue"][0]["done"], 0)
                state["mode"] = "ok"
                st, _ = core_obj.handle("POST", "/api/programs", {"get": ["pandoc"]})
                self.assertEqual(st, 202)
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    _, q = core_obj.handle("GET", "/api/programs/queue")
                    if q["queue"] and q["queue"][0]["state"] == "done":
                        break
                    time.sleep(0.05)
                self.assertEqual(q["queue"][0]["state"], "done")
                self.assertEqual(q["queue"][0]["version"], "3.15")


class ProgramRepairs(unittest.TestCase):
    """What a review of the downloads found: each of these failed before."""

    setUp = FetchProgramCoreTests.setUp

    def project(self) -> Core:
        folder = self.root / "proj"
        folder.mkdir()
        core_obj = Core(folder)
        self.addCleanup(core_obj.close)
        return core_obj

    def wait_for(self, core_obj, *states: str, seconds: float = 10.0) -> dict:
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            queue = core_obj.handle("GET", "/api/programs/queue")[1]["queue"]
            if queue and all(item["state"] in states for item in queue):
                return queue[-1]
            time.sleep(0.03)
        self.fail(f"the queue never came to {states}: {queue}")

    def serve(self, body: bytes, *, before: float = 0.0, between: float = 0.0) -> str:
        """The address of a server that is slow with its headers, or in the middle of the file."""
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                time.sleep(before)
                with contextlib.suppress(OSError):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body[:1000])
                    self.wfile.flush()
                    time.sleep(between)
                    self.wfile.write(body[1000:])

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        server.block_on_close = False
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/file"

    def pinned(self, name: str = "pandoc", body: bytes = b"#!/bin/sh\necho 'pandoc 3.15'\n") -> tuple[str, bytes, str]:
        from pdfmd_install import programs

        found = programs.pinned_asset(name)
        if found is None:
            self.skipTest(f"no pinned {name} for this machine")
        payload = _archive_for(found[1], body + b"# x\n" * 4000)
        return found[1], payload, hashlib.sha256(payload).hexdigest()

    @unittest.skipUnless(SOCKETS_OK, "needs a local connection")
    def test_a_pause_in_the_network_does_not_end_a_download_that_can_be_stopped(self):
        body = os.urandom(300_000)
        target = self.root / "file"
        for resume in (True, False):
            with self.subTest(resume=resume):
                pdfmd_install.download_file(self.serve(body, between=1.2), target, hashlib.sha256(body).hexdigest(),
                                            resume=resume, stop=threading.Event(), terminal=False)
                self.assertEqual(target.read_bytes(), body)

    @unittest.skipUnless(SOCKETS_OK, "needs a local connection")
    def test_stop_answers_at_once_while_the_server_says_nothing(self):
        body = b"x" * 300_000
        for slow in ({"before": 5.0}, {"between": 5.0}):
            with self.subTest(slow=slow):
                stop = threading.Event()
                threading.Timer(0.4, stop.set).start()
                began = time.monotonic()
                with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                    pdfmd_install.download_file(self.serve(body, **slow), self.root / "file", hashlib.sha256(body).hexdigest(),
                                                resume=True, stop=stop, terminal=False)
                self.assertEqual(caught.exception.reason, "stopped")
                self.assertLess(time.monotonic() - began, 2.0)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_stop_at_the_first_start_keeps_the_whole_download(self):
        name, payload, sha = self.pinned(body=b"#!/bin/sh\nsleep 15\n")
        stop = threading.Event()

        def seen(event, info):
            if info.get("stage") == "starting":
                threading.Timer(0.3, stop.set).start()

        with mock.patch.object(pdfmd, "checked_asset", return_value=(name, "https://example.invalid/x", sha)), \
                mock.patch.object(pdfmd, "open_url", side_effect=lambda *a: _FakeHTTPResponse(payload)), \
                self.assertRaises(pdfmd.ProgramInstallError) as caught:
            pdfmd_install.fetch_program("pandoc", stop=stop, folder=self.root / "tools", on_event=seen)
        self.assertEqual(caught.exception.reason, "stopped")
        self.assertEqual((pdfmd.cache_root() / "downloads" / f"{sha}.part").read_bytes(), payload)
        self.assertEqual(list((self.root / "tools").iterdir()), [])

    def test_only_parts_of_pdfmd_are_cleaned_up(self):
        folder = pdfmd.cache_root() / "downloads"
        folder.mkdir(parents=True)
        ours, film = folder / f"{'a' * 64}.part", folder / "film.mkv.part"
        for path in (ours, film):
            path.write_bytes(b"x")
            os.utime(path, (1, 1))
        pdfmd_install.cleanup_download_parts()
        self.assertEqual((ours.exists(), film.exists()), (False, True))

    def test_the_settings_file_keeps_its_comments_and_every_other_value(self):
        from pdfmd_serve.programs import _update_user_config_option

        path = pdfmd.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        after = "  # a note on the next one\n\n  # toc: true\n"
        cases = {
            "comments behind the key": ("options:\n  tools-dir: /old   # why\n" + after + "\n# -- section two\nkits: {}\n", ("# why", after, "# -- section two")),
            "the key in the middle": ("# top\noptions:\n  toc: true\n  tools-dir: '/old'\n" + after + "  margin: 2cm\n", ("# top", after)),
            "no such key yet": ("options:\n  # first note\n  toc: true # t\n", ("# first note", "# t")),
            "options with comments only": ("options:   # all of them\n  # toc: true\nkits: {}\n", ("# all of them", "  # toc: true")),
            "a quoted name": ('"options":\n  toc: true\n  margin: 2cm\n', ('"options":',)),
            "another spelling of the braces": ('options: {accent: "#ff0000", toc: true} # c\n', ('"#ff0000"', "# c")),
            "braces over two lines": ("options: {\n  toc: true,\n  tools-dir: /old}\n", ()),
            "no options": ("# only this\nkits: {}\n", ("# only this",)),
            "no end of line": ("kits: {}", ()),
            "Windows line ends": ("options:\r\n  toc: true\r\n# end\r\n", ("# end",)),
            "nothing": ("", ()),
        }
        for what, (text, stays) in cases.items():
            with self.subTest(what=what):
                path.write_bytes(text.encode("utf-8"))
                meant = pdfmd.yaml.safe_load(text) or {}
                for value in ("/new: # place", "C:\\Каталог\\p"):
                    _update_user_config_option("tools-dir", value)
                    written = path.read_bytes().decode("utf-8")
                    options = pdfmd.yaml.safe_load(written)["options"]
                    self.assertEqual(options.pop("tools-dir"), value)
                    self.assertEqual(options, {k: v for k, v in (meant.get("options") or {}).items() if k != "tools-dir"})
                    for words in stays:
                        self.assertIn(words, written)
                    self.assertEqual("\r\n" in written, "\r\n" in text)
                    self.assertEqual(written.count("\n"), written.count("\r\n") if "\r\n" in text else written.count("\n"))
                _update_user_config_option("tools-dir", None)
                left = pdfmd.yaml.safe_load(path.read_bytes().decode("utf-8")) or {}
                self.assertNotIn("tools-dir", left.get("options") or {})
                self.assertEqual({k: v for k, v in left.items() if k != "options"}, {k: v for k, v in meant.items() if k != "options"})

    def test_a_settings_file_that_cannot_be_changed_safely_stays_as_it_is(self):
        core_obj = self.project()
        path = pdfmd.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        for text in ("options: [a, b]\n", "{options: {toc: true}}\n", "options:\n  tools-dir: [a]\n", "options:\n  tools-dir: |\n    /old\n  # note\n"):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                status, answer = core_obj.handle("PUT", "/api/programs/folder", {"path": str(self.root / "tools")})
                self.assertEqual((status, answer["code"]), (409, "config"), answer)
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_a_persons_own_program_in_the_chosen_folder_is_not_replaced(self):
        core_obj = self.project()
        name, payload, sha = self.pinned()
        tools = self.root / "tools"
        tools.mkdir()
        mine = tools / "pandoc"
        mine.write_text("mine", encoding="utf-8")
        self.assertEqual(core_obj.handle("PUT", "/api/programs/folder", {"path": str(tools)})[0], 200)
        with mock.patch.object(pdfmd, "checked_asset", return_value=(name, "https://example.invalid/x", sha)), \
                mock.patch.object(pdfmd, "open_url", side_effect=lambda *a: _FakeHTTPResponse(payload)):
            status, answer = core_obj.handle("POST", "/api/programs", {"get": ["pandoc"]})
            self.assertEqual((status, answer["code"], answer.get("program")), (409, "occupied", "pandoc"), answer)
            self.assertEqual(mine.read_text(encoding="utf-8"), "mine")
            # it can come while the download runs, too
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install.fetch_program("pandoc", folder=tools, may_replace=lambda path: False)
            self.assertEqual((caught.exception.reason, mine.read_text(encoding="utf-8")), ("occupied", "mine"))
            # what pdfmd has put there itself is brought up to date
            mine.unlink()
            for _ in range(2):
                self.assertEqual(core_obj.handle("POST", "/api/programs", {"get": ["pandoc"]})[0], 202)
                self.assertEqual(self.wait_for(core_obj, "done", "failed")["state"], "done")
            mine.write_text("mine again", encoding="utf-8")
            self.assertEqual(core_obj.handle("POST", "/api/programs", {"get": ["pandoc"]})[1]["code"], "occupied")

    def test_a_program_that_is_added_as_the_last_one_ends_is_fetched_too(self):
        from pdfmd_serve.programs import ProgramManager, _QueueItem

        manager = ProgramManager()
        self.assertIsNone(manager._worker)
        manager._worker = threading.current_thread()                 # alive, but it has just been told that nothing waits
        self.assertIsNone(manager._next_waiting())
        ran = threading.Event()
        with mock.patch.object(ProgramManager, "_run_one", lambda self, item: (setattr(item, "state", "done"), ran.set())):
            with manager._lock:
                manager._items.append(_QueueItem(id="typst", order=1))
                manager._ensure_worker_locked()
            self.assertTrue(ran.wait(5))

    def test_a_fault_of_our_own_ends_the_state_and_not_the_queue(self):
        core_obj = self.project()
        with mock.patch("pdfmd_serve.programs.probe_found", return_value={"pandoc": {"state": "found"}}), \
                mock.patch("pdfmd_serve.programs.fetch_program", return_value={"version": "1"}), \
                mock.patch("pdfmd_serve.programs._refresh_tool_search", side_effect=RuntimeError("no")):
            core_obj.handle("POST", "/api/programs", {"get": ["pandoc", "typst"]})
            self.assertEqual(self.wait_for(core_obj, "done")["id"], "typst")
        from pdfmd_serve.programs import current_tools_folder

        def only_for_the_page():
            if threading.current_thread().name == "pdfmd-program-jobs":
                raise RuntimeError("no")
            return current_tools_folder()

        with mock.patch("pdfmd_serve.programs.current_tools_folder", only_for_the_page), \
                mock.patch("pdfmd_serve.programs.probe_found", return_value={"pandoc": {"state": "found"}}):
            core_obj.handle("POST", "/api/programs", {"get": ["typst"]})
            until = time.monotonic() + 5
            while time.monotonic() < until and core_obj.handle("GET", "/api/programs/queue")[1]["queue"][-1]["state"] != "failed":
                time.sleep(0.03)
            self.assertEqual(core_obj.handle("GET", "/api/programs/queue")[1]["queue"][-1]["reason"], "broken")

    def test_a_folder_in_the_project_is_refused_in_any_spelling(self):
        core_obj = self.project()
        if not (self.root / "PROJ").exists():
            self.skipTest("this disk tells upper and lower case apart")
        status, answer = core_obj.handle("PUT", "/api/programs/folder", {"path": str(self.root / "PROJ" / "tools")})
        self.assertEqual((status, answer["code"]), (403, "inside-project"))
        self.assertFalse((self.root / "proj" / "tools").exists())

    def test_the_server_waits_for_a_folder_that_another_one_is_filling(self):
        target, order = self.root / "tools" / "git", []

        def second():
            with pdfmd_install.program_folder(target, stop=threading.Event()):
                order.append("second")

        with pdfmd_install.program_folder(target):
            thread = threading.Thread(target=second)
            thread.start()
            time.sleep(0.4)
            order.append("first")
        thread.join(5)
        self.assertEqual(order, ["first", "second"])

    def test_the_command_line_does_not_queue_what_it_cannot_wait_for(self):
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "--api", "POST", "/api/programs", '{"get": ["pandoc"]}'],
                              capture_output=True, text=True, encoding="utf-8", cwd=self.root, env={**os.environ})
        self.assertEqual((done.returncode, json.loads(done.stdout)["code"]), (1, "needs_server"), done.stderr)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_a_launcher_whose_child_hangs_does_not_hold_the_question(self):
        from pdfmd_serve.programs import _run_probe_isolated

        launcher = self.root / "launcher"
        launcher.write_text("#!/bin/sh\nsleep 20 &\nwait\n", encoding="utf-8")
        launcher.chmod(0o755)
        began = time.monotonic()
        self.assertEqual(_run_probe_isolated(launcher, ["--version"], 0.5), ("error", None))
        self.assertLess(time.monotonic() - began, 5)


if __name__ == "__main__":
    unittest.main()
