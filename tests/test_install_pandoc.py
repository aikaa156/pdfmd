"""Pandoc as a checked GitHub release download, and mandatory checksums for all program downloads.

No test touches the network: archives and HTTP responses are made in memory or in scratch folders.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import io
import json
import os
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pdfmd  # noqa: E402
import pdfmd_install  # noqa: E402
from pdfmd_install.catalogue import table  # noqa: E402

PANDOC_315_ASSETS = [
    "pandoc-3.15-1-amd64.deb",
    "pandoc-3.15-1-arm64.deb",
    "pandoc-3.15-arm64-macOS.pkg",
    "pandoc-3.15-arm64-macOS.zip",
    "pandoc-3.15-x86_64-macOS.pkg",
    "pandoc-3.15-x86_64-macOS.zip",
    "pandoc-3.15-linux-amd64.tar.gz",
    "pandoc-3.15-linux-arm64.tar.gz",
    "pandoc-3.15-windows-x86_64.msi",
    "pandoc-3.15-windows-x86_64.zip",
]


def _make_release(names: list[str], *, digest_map: dict[str, str | None] | None = None,
                  default_digest: str | None = "ab" * 32) -> dict:
    assets = []
    for name in names:
        digest = digest_map.get(name, default_digest) if digest_map is not None else default_digest
        item = {"name": name, "browser_download_url": f"https://example.invalid/{name}"}
        if digest is not None:
            item["digest"] = f"sha256:{digest}" if not digest.startswith("sha256:") else digest
        assets.append(item)
    return {"tag_name": "3.15", "assets": assets}


def _zip_bytes(entries: dict[str, bytes], *, symlinks: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100755 << 16)
            bundle.writestr(info, data)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(info, target.encode("utf-8"))
    return buf.getvalue()


def _tar_gz_bytes(entries: dict[str, bytes], *, symlinks: dict[str, str] | None = None,
                  hardlinks: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as bundle:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            bundle.addfile(info, io.BytesIO(data))
        for name, target in (symlinks or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            bundle.addfile(info)
        for name, target in (hardlinks or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.LNKTYPE
            info.linkname = target
            bundle.addfile(info)
    return buf.getvalue()


class _FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, *, content_length: int | None = None):
        super().__init__(data)
        self.headers = {} if content_length is None else {"Content-Length": str(content_length)}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _ShortOrStalledResponse:
    def __init__(self, chunks: list[bytes], *, content_length: int | None = None, error: BaseException | None = None):
        self._chunks = list(chunks)
        self._error = error
        self.headers = {} if content_length is None else {"Content-Length": str(content_length)}

    def read(self, _size: int = -1) -> bytes:
        if self._chunks:
            return self._chunks.pop(0)
        if self._error is not None:
            err = self._error
            self._error = None
            raise err
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PandocAssets(unittest.TestCase):
    def test_release_asset_pattern_matches_every_supported_platform(self):
        cases = {
            ("Windows", "AMD64"): "pandoc-3.15-windows-x86_64.zip",
            ("Windows", "ARM64"): "pandoc-3.15-windows-x86_64.zip",
            ("Darwin", "arm64"): "pandoc-3.15-arm64-macOS.zip",
            ("Darwin", "x86_64"): "pandoc-3.15-x86_64-macOS.zip",
            ("Linux", "x86_64"): "pandoc-3.15-linux-amd64.tar.gz",
            ("Linux", "aarch64"): "pandoc-3.15-linux-arm64.tar.gz",
        }
        release = _make_release(PANDOC_315_ASSETS)
        for (system, machine), expected in cases.items():
            with self.subTest(system=system, machine=machine):
                pattern = pdfmd.pandoc_asset_pattern(system, machine)
                self.assertIsNotNone(pattern)
                found = pdfmd.checked_asset(pdfmd.PANDOC_REPOSITORY, pattern, release=release)
                self.assertIsNotNone(found)
                self.assertEqual(found[0], expected)
        for unsupported in (("Linux", "riscv64"), ("FreeBSD", "x86_64")):
            self.assertIsNone(pdfmd.pandoc_asset_pattern(*unsupported))


class DownloadAndExtractSafety(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="pdfmd-inst-safe-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()

    def test_download_file_refuses_missing_or_invalid_checksum_without_network(self):
        dest = self.root / "out.bin"
        with mock.patch.object(pdfmd, "open_url", side_effect=AssertionError("must not touch network")):
            for bad in (None, "", "abc123", "z" * 64):
                with self.subTest(sha256=bad):
                    with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                        pdfmd.download_file("https://example.invalid/a.zip", dest, bad)
                    self.assertEqual(caught.exception.reason, "no-checksum")
                    self.assertFalse(dest.exists())

    def test_download_file_progress_callback_and_clean_cancellation(self):
        payload = b"0123456789abcdef" * 8192
        digest = hashlib.sha256(payload).hexdigest()
        dest = self.root / "good.bin"
        seen: list[tuple[int, int | None]] = []
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(payload, content_length=len(payload))):
            pdfmd.download_file("https://example.invalid/good.bin", dest, digest,
                                progress=lambda done, total: seen.append((done, total)))
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.read_bytes(), payload)
        self.assertTrue(seen)
        self.assertEqual(seen[-1], (len(payload), len(payload)))

        class Stopped(Exception):
            pass

        cancelled = self.root / "cancelled.bin"

        def cancel(done, total):
            if done > 0:
                raise Stopped("user clicked stop")

        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(payload, content_length=None)):
            with self.assertRaises(Stopped):
                pdfmd.download_file("https://example.invalid/good.bin", cancelled, digest, progress=cancel)
        self.assertFalse(cancelled.exists())

    def test_download_file_classifies_damaged_offline_no_room_and_cleans_ctrl_c(self):
        payload = b"some archive bytes"
        dest = self.root / "item.bin"
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(payload)):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.download_file("https://example.invalid/item.bin", dest, "0" * 64)
        self.assertEqual(caught.exception.reason, "damaged")
        self.assertFalse(dest.exists())

        with mock.patch.object(pdfmd, "open_url", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.download_file("https://example.invalid/item.bin", dest, "a" * 64)
        self.assertEqual(caught.exception.reason, "offline")
        self.assertFalse(dest.exists())

        def interrupt_cb(done, total):
            raise KeyboardInterrupt()

        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(payload)):
            with self.assertRaises(KeyboardInterrupt):
                pdfmd.download_file("https://example.invalid/item.bin", dest, hashlib.sha256(payload).hexdigest(),
                                    progress=interrupt_cb)
        self.assertFalse(dest.exists())

        # ENOSPC during write
        class FullDiskResponse(_FakeResponse):
            pass

        real_open = Path.open

        def full_open(path_self, mode="r", *a, **kw):
            fh = real_open(path_self, mode, *a, **kw)
            if "w" in mode:
                def fail_write(_b):
                    raise OSError(errno.ENOSPC, "No space left on device")
                fh.write = fail_write
            return fh

        with mock.patch.object(pdfmd, "open_url", return_value=FullDiskResponse(payload)), \
                mock.patch.object(Path, "open", full_open):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.download_file("https://example.invalid/item.bin", dest, hashlib.sha256(payload).hexdigest())
        self.assertEqual(caught.exception.reason, "no-room")
        self.assertFalse(dest.exists())

        # EDQUOT also counts as no-room
        if hasattr(errno, "EDQUOT"):
            err_quota = pdfmd_install._os_install_error(OSError(errno.EDQUOT, "Disk quota exceeded"), "write")
            self.assertEqual(err_quota.reason, "no-room")

    def test_slow_network_progress_truncation_incomplete_read_and_stalled_timeout(self):
        import http.client

        # 1. IncompleteRead is 'offline' with "broke off after N of M MB", never 'damaged'
        dest = self.root / "part.bin"
        chunk = b"x" * 1_000_000
        inc = http.client.IncompleteRead(b"", expected=4_000_000)
        resp_inc = _ShortOrStalledResponse([chunk, chunk], content_length=6_000_000, error=inc)
        with mock.patch.object(pdfmd, "open_url", return_value=resp_inc):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.download_file("https://example.invalid/pandoc.zip", dest, "a" * 64)
        self.assertEqual(caught.exception.reason, "offline")
        self.assertIn("broke off after", str(caught.exception))
        self.assertIn("of 6.0 MB", str(caught.exception))
        self.assertFalse(dest.exists())

        # 2. Fewer bytes than Content-Length (silent EOF) is 'offline' with "broke off after N of M MB"
        resp_short = _ShortOrStalledResponse([chunk, chunk], content_length=12_000_000)
        with mock.patch.object(pdfmd, "open_url", return_value=resp_short):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.download_file("https://example.invalid/pandoc.zip", dest, "a" * 64)
        self.assertEqual(caught.exception.reason, "offline")
        self.assertIn("broke off after", str(caught.exception))
        self.assertIn("12 MB", str(caught.exception))
        self.assertFalse(dest.exists())

        # 3. Stalled read timeout reports how far it came and is 'offline'
        resp_stall = _ShortOrStalledResponse([chunk], content_length=10_000_000, error=TimeoutError("timed out"))
        with mock.patch.object(pdfmd, "open_url", return_value=resp_stall):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.download_file("https://example.invalid/pandoc.zip", dest, "a" * 64)
        self.assertEqual(caught.exception.reason, "offline")
        self.assertIn("1.0 of 10 MB", str(caught.exception))
        self.assertFalse(dest.exists())

        # 4. Terminal progress rewrites one line at most twice a second; silent when non-TTY or quiet
        data = b"p" * (12_000_000)
        digest = hashlib.sha256(data).hexdigest()

        class FakeTTY(io.StringIO):
            def isatty(self):
                return True

        tty = FakeTTY()
        ticks = iter([0.0, 0.1, 0.2, 0.6, 0.7, 1.2, 1.3, 2.0] + [10.0] * 300)
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(data, content_length=len(data))), \
                mock.patch.object(pdfmd_install.time, "monotonic", side_effect=lambda: next(ticks, 10.0)), \
                mock.patch.object(sys, "stdout", tty), \
                mock.patch.object(pdfmd, "CHATTER_CLI", None):
            pdfmd.download_file("https://example.invalid/pandoc.zip", dest, digest)
        self.assertIn("of 12 MB", tty.getvalue())
        self.assertIn("\r", tty.getvalue())
        dest.unlink()

        # Non-TTY prints nothing
        non_tty = io.StringIO()
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(data, content_length=len(data))), \
                mock.patch.object(sys, "stdout", non_tty):
            pdfmd.download_file("https://example.invalid/pandoc.zip", dest, digest)
        self.assertEqual(non_tty.getvalue(), "")
        dest.unlink()

        # Quiet terminal prints nothing
        quiet_tty = FakeTTY()
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(data, content_length=len(data))), \
                mock.patch.object(sys, "stdout", quiet_tty), \
                mock.patch.object(pdfmd, "CHATTER_CLI", "warnings"):
            pdfmd.download_file("https://example.invalid/pandoc.zip", dest, digest)
        self.assertEqual(quiet_tty.getvalue(), "")
        dest.unlink()

    def test_extract_executable_rejects_damaged_truncated_wrong_name_links_and_bombs(self):
        dest = self.root / "bin"
        dest.mkdir()
        # 1. Damaged ZIP
        bad_zip = self.root / "bad.zip"
        bad_zip.write_bytes(b"PK\x03\x04corrupt")
        with self.assertRaises(pdfmd.ProgramInstallError) as c:
            pdfmd.extract_executable(bad_zip, "pandoc", dest)
        self.assertEqual(c.exception.reason, "broken")

        # 2. Cut-off tar.gz
        good_tar = _tar_gz_bytes({"pandoc-3.15/bin/pandoc": b"A" * 4096})
        cut_tar = self.root / "cut.tar.gz"
        cut_tar.write_bytes(good_tar[:len(good_tar) // 2])
        with self.assertRaises(pdfmd.ProgramInstallError) as c:
            pdfmd.extract_executable(cut_tar, "pandoc", dest)
        self.assertEqual(c.exception.reason, "broken")

        # 3. Wrong name (no pandoc inside)
        wrong_zip = self.root / "wrong.zip"
        wrong_zip.write_bytes(_zip_bytes({"pandoc-3.15/bin/other": b"hi"}))
        with self.assertRaises(pdfmd.ProgramInstallError) as c:
            pdfmd.extract_executable(wrong_zip, "pandoc", dest)
        self.assertEqual(c.exception.reason, "broken")

        # 4. Symlink in place of program (ZIP and tar)
        sym_zip = self.root / "sym.zip"
        sym_zip.write_bytes(_zip_bytes({}, symlinks={"pandoc-3.15/bin/pandoc": "/bin/sh"}))
        with self.assertRaises(pdfmd.ProgramInstallError) as c:
            pdfmd.extract_executable(sym_zip, "pandoc", dest)
        self.assertEqual(c.exception.reason, "broken")

        sym_tar = self.root / "sym.tar.gz"
        sym_tar.write_bytes(_tar_gz_bytes({}, symlinks={"pandoc-3.15/bin/pandoc": "/bin/sh"}))
        with self.assertRaises(pdfmd.ProgramInstallError) as c:
            pdfmd.extract_executable(sym_tar, "pandoc", dest)
        self.assertEqual(c.exception.reason, "broken")

        # 5. Hardlink in place of program (tar)
        lnk_tar = self.root / "lnk.tar.gz"
        lnk_tar.write_bytes(_tar_gz_bytes({"other": b"hi"}, hardlinks={"pandoc-3.15/bin/pandoc": "other"}))
        with self.assertRaises(pdfmd.ProgramInstallError) as c:
            pdfmd.extract_executable(lnk_tar, "pandoc", dest)
        self.assertEqual(c.exception.reason, "broken")

        # 6. Oversized file (zip bomb that ALSO lies about its uncompressed size in header!)
        big = b"\x00" * (2 * 1024 * 1024)
        bomb_bytes = bytearray(_zip_bytes({"pandoc-3.15/bin/pandoc": big}))
        # Patch declared uncompressed size (2 MiB -> 16 bytes) in local header and central directory
        packed_big = struct.pack("<I", len(big))
        packed_small = struct.pack("<I", 16)
        self.assertGreaterEqual(bomb_bytes.count(packed_big), 2)
        bomb_bytes = bomb_bytes.replace(packed_big, packed_small)
        bomb_zip = self.root / "bomb.zip"
        bomb_zip.write_bytes(bytes(bomb_bytes))
        with self.assertRaises(pdfmd.ProgramInstallError) as c:
            pdfmd.extract_executable(bomb_zip, "pandoc", dest, max_bytes=256 * 1024)
        self.assertEqual(c.exception.reason, "broken")

        # No leftover files in dest after any failure
        self.assertEqual(list(dest.iterdir()), [])


class PandocInstallAndChecks(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="pdfmd-pandoc-inst-")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": str(self.root / "data"),
            "LOCALAPPDATA": str(self.root / "data"),
            "PDFMD_CONFIG": "",
            "PDFMD_NO_PROMPT": "1",
            "PDFMD_PANDOC_DIR": "",
            "PDFMD_TOOLS_DIR": "",
            "PDFMD_DATA_DIR": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.saved_path = os.environ.get("PATH", "")
        self.addCleanup(os.environ.__setitem__, "PATH", self.saved_path)

    def _archive_for(self, asset_name: str, body: bytes) -> bytes:
        if asset_name.endswith(".zip"):
            member = "pandoc-3.15/pandoc.exe" if "windows" in asset_name else "pandoc-3.15-arm64/bin/pandoc"
            return _zip_bytes({member: body})
        return _tar_gz_bytes({"pandoc-3.15/bin/pandoc": body})

    def _forbid_pip(self, real_run):
        def guard(cmd, *args, **kwargs):
            if any("pip" in str(part).lower() for part in cmd):
                raise AssertionError(f"pip must not be called: {cmd}")
            return real_run(cmd, *args, **kwargs)
        return guard

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_install_pandoc_without_pip_replaces_atomically_and_keeps_old_on_failure(self):
        pattern = pdfmd.pandoc_asset_pattern()
        if pattern is None:
            self.skipTest("no Pandoc asset for this platform")
        asset_name = next(name for name in PANDOC_315_ASSETS if pdfmd.checked_asset(
            pdfmd.PANDOC_REPOSITORY, pattern, release=_make_release([name])))
        v1 = b"#!/bin/sh\necho 'pandoc 3.14'\n"
        v2 = b"#!/bin/sh\necho 'pandoc 3.15'\n"
        broken = b"#!/bin/sh\necho 'broken' >&2\nexit 2\n"

        real_run = subprocess.run

        def run_install(body: bytes, *, digest_override: str | None = None):
            payload = self._archive_for(asset_name, body)
            digest = hashlib.sha256(payload).hexdigest() if digest_override is None else digest_override
            release = _make_release([asset_name], digest_map={asset_name: digest})
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(pdfmd, "open_url", side_effect=[
                _FakeResponse(json.dumps(release).encode("utf-8")),
                _FakeResponse(payload, content_length=len(payload)),
            ]), mock.patch.object(subprocess, "run", side_effect=self._forbid_pip(real_run)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                ok = pdfmd.install_extra("pandoc")
            return ok, out.getvalue(), err.getvalue()

        # 1. Fresh install
        ok, out, err = run_install(v1)
        self.assertTrue(ok, out + err)
        installed = pdfmd.tools_directory() / "pandoc"
        self.assertEqual(installed.read_bytes(), v1)
        self.assertIn("pandoc 3.14", out)
        self.assertIn("SHA-256 verified", out)
        self.assertEqual(list(pdfmd.tools_directory().glob("*.part*")), [])

        # 2. Failed download (bad checksum) leaves v1 untouched
        ok_bad, out_bad, err_bad = run_install(v2, digest_override="0" * 64)
        self.assertFalse(ok_bad)
        self.assertEqual(installed.read_bytes(), v1)
        self.assertEqual(list(pdfmd.tools_directory().glob("*.part*")), [])

        # 3. Binary that fails --version leaves v1 untouched
        ok_brk, out_brk, err_brk = run_install(broken)
        self.assertFalse(ok_brk)
        self.assertEqual(installed.read_bytes(), v1)
        self.assertEqual(list(pdfmd.tools_directory().glob("*.part*")), [])

        # 4. Working v2 atomically replaces v1
        ok_v2, out_v2, err_v2 = run_install(v2)
        self.assertTrue(ok_v2, out_v2 + err_v2)
        self.assertEqual(installed.read_bytes(), v2)
        self.assertIn("pandoc 3.15", out_v2)

    def test_blocked_probe_and_running_windows_exe_produce_clean_messages_without_disable_advice(self):
        # Test PermissionError and Windows error codes 5, 225, 1260, 4551
        for winerror in (None, 5, 225, 1260, 4551):
            with self.subTest(winerror=winerror):
                err_obj = PermissionError(13, "Access is denied") if winerror is None else OSError(13, "Blocked")
                if winerror is not None:
                    err_obj.winerror = winerror
                with mock.patch.object(subprocess, "run", side_effect=err_obj):
                    with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                        pdfmd_install.probe_executable(self.root / "pandoc.exe")
                self.assertEqual(caught.exception.reason, "blocked")
                text = pdfmd_install.format_install_error("Pandoc", caught.exception, "brew install pandoc").lower()
                self.assertNotIn("disable", text)
                self.assertNotIn("turn off", text)
                self.assertNotIn("switch off", text)

        # Windows running pandoc.exe cannot be replaced: clean message, old file untouched, staged file removed
        dest = self.root / "bin"
        dest.mkdir()
        old_exe = dest / "pandoc.exe"
        old_exe.write_bytes(b"OLD-EXE")
        staged = dest / ".pandoc.tmp.part.exe"
        staged.write_bytes(b"NEW-EXE")
        sharing_err = PermissionError(13, "The process cannot access the file because it is being used")
        sharing_err.winerror = 32
        with mock.patch.object(os, "replace", side_effect=sharing_err):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install._replace_executable(staged, old_exe)
        self.assertEqual(caught.exception.reason, "blocked")
        self.assertIn("running", str(caught.exception).lower())
        self.assertEqual(old_exe.read_bytes(), b"OLD-EXE")
        self.assertFalse(staged.exists())

    def test_no_checksum_stops_every_program_installer_and_has_explain_entry(self):
        from pdfmd_result.explain import catalogue

        self.assertIn("install-no-checksum", catalogue())
        http_403 = urllib.error.HTTPError("https://api.github.com/repos/x/y/releases/latest", 403, "rate limit", {}, io.BytesIO(b""))
        self.addCleanup(http_403.close)

        # Typst without checksum (HTTP 403 and no pin)
        from pdfmd_install import programs
        with mock.patch.object(programs, "pinned_asset", return_value=None), \
                mock.patch.object(pdfmd, "typst_asset_name", return_value="typst-x86_64-unknown-linux-musl.tar.xz"), \
                mock.patch.object(pdfmd, "open_url", side_effect=http_403), \
                mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                mock.patch("pdfmd_log.result_event") as event, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertFalse(pdfmd.install_typst())
        self.assertIn("install-no-checksum", [c.args[2] for c in event.call_args_list])
        self.assertIn("GITHUB_TOKEN", err.getvalue())

        # Pandoc without checksum in release and no pin
        with mock.patch.object(programs, "pinned_asset", return_value=None), \
                mock.patch.object(pdfmd, "pandoc_asset_pattern", return_value=r"pandoc-[\d.]+-arm64-macOS\.zip"), \
                mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(
                    json.dumps(_make_release(["pandoc-3.15-arm64-macOS.zip"], default_digest=None)).encode("utf-8"))), \
                mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                mock.patch("pdfmd_log.result_event") as event, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertFalse(pdfmd.install_pandoc())
        self.assertIn("install-no-checksum", [c.args[2] for c in event.call_args_list])
        self.assertIn("SHA-256", err.getvalue())

        # D2 without checksum in release
        d2_rel = {"tag_name": "v0.9.0", "assets": [
            {"name": "d2-v0.9.0-macos-arm64.tar.gz", "browser_download_url": "https://example.invalid/d2.tar.gz"}]}
        with mock.patch.object(pdfmd_install, "d2_asset_pattern", return_value=r"d2-[^/]+-macos-arm64\.tar\.gz"), \
                mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(json.dumps(d2_rel).encode("utf-8"))), \
                mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                mock.patch("pdfmd_log.result_event") as event, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertFalse(pdfmd.install_d2())
        self.assertIn("install-no-checksum", [c.args[2] for c in event.call_args_list])

        # Node without checksum in SHASUMS256.txt
        node_index = json.dumps([{"version": "v24.0.0", "lts": "Krypton"}]).encode("utf-8")
        with mock.patch.object(pdfmd, "node_asset_name", return_value="node-v24.0.0-darwin-arm64.tar.xz"), \
                mock.patch.object(pdfmd, "open_url", side_effect=[
                    _FakeResponse(node_index), _FakeResponse(b"deadbeef  other-file.tar.xz\n")]), \
                mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                mock.patch("pdfmd_log.result_event") as event, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertFalse(pdfmd_install.install_node())
        self.assertIn("install-no-checksum", [c.args[2] for c in event.call_args_list])

    def test_pandoc_dir_override_legacy_pypandoc_fallback_and_path_precedence(self):
        from pdfmd_config.destinations import destination, use_python_folders
        from pdfmd_doctor.tools import source_for

        custom = self.root / "my-pandoc"
        custom.mkdir()
        exe_name = "pandoc.exe" if sys.platform == "win32" else "pandoc"
        # 1. pandoc-dir is the folder for the downloaded executable (not versioned)
        with mock.patch.object(pdfmd, "INSTALL_DIRS_CLI", {"pandoc-dir": custom}):
            self.assertEqual(destination("pandoc"), custom)
            self.assertIn(custom, pdfmd.managed_tool_directories())
            own_exe = custom / exe_name
            own_exe.write_bytes(b"#!/bin/sh\necho own\n")
            own_exe.chmod(0o755)
            self.assertEqual(source_for("pandoc", str(own_exe)), "managed")

            # PATH always wins over pdfmd's own Pandoc
            user_bin = self.root / "user-bin"
            user_bin.mkdir()
            user_exe = user_bin / exe_name
            user_exe.write_bytes(b"#!/bin/sh\necho user\n")
            user_exe.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": str(user_bin)}):
                pdfmd.use_managed_tools()
                self.assertEqual(Path(pdfmd.which("pandoc")).resolve(), user_exe.resolve())

            # Without user PATH Pandoc, pdfmd's own is found
            with mock.patch.dict(os.environ, {"PATH": ""}):
                pdfmd.use_managed_tools()
                self.assertEqual(Path(pdfmd.which("pandoc")).resolve(), own_exe.resolve())

            # 2. Legacy pypandoc_binary under pandoc-dir/<major.minor>/ is still found
            own_exe.unlink()
            ver = f"{sys.version_info.major}.{sys.version_info.minor}"
            legacy = custom / ver / "pypandoc" / "files"
            legacy.mkdir(parents=True)
            (custom / ver / "pypandoc" / "__init__.py").write_text("", encoding="utf-8")
            (legacy / exe_name).write_bytes(b"#!/bin/sh\necho legacy\n")
            (legacy / exe_name).chmod(0o755)
            with contextlib.ExitStack() as stack:
                use_python_folders(stack)
                __import__("importlib").invalidate_caches()
                sys.modules.pop("pypandoc", None)
                try:
                    self.assertEqual(pdfmd.bundled_pandoc_directory(), legacy)
                finally:
                    sys.modules.pop("pypandoc", None)

    def test_catalogue_dry_run_and_json_match_typst(self):
        row_pandoc = next(line for line in table("pandoc").splitlines() if line.startswith("pandoc | "))
        cols_pandoc = [c.strip() for c in row_pandoc.split(" | ")]
        self.assertIn("jgm/pandoc", cols_pandoc[2])
        self.assertNotIn("pypandoc_binary", cols_pandoc[2])
        self.assertIn("delete pandoc in tools folder", cols_pandoc[4])
        self.assertIn("pip uninstall pypandoc_binary", cols_pandoc[4])
        for group in ("core", "core:typst", "full", "core:tex", "cortex"):
            row = next(line for line in table(group).splitlines() if line.startswith(group + " | "))
            cols = [c.strip() for c in row.split(" | ")]
            self.assertIn("jgm/pandoc", cols[2], group)
            self.assertNotIn("pypandoc_binary", cols[2], group)
            self.assertIn("pip uninstall pypandoc_binary", cols[4], group)

        # --dry-run never fetches and creates no folders
        dry_pandoc = subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"),
                                     "--install", "pandoc", "--dry-run", "--pandoc-dir", str(self.root / "pdir")],
                                    cwd=self.root, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(dry_pandoc.returncode, 0, dry_pandoc.stderr)
        self.assertIn(str(self.root / "pdir"), dry_pandoc.stdout)
        self.assertFalse((self.root / "pdir").exists())

        # --json behaves the same as for typst
        j_pandoc = subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"), "--install", "pandoc", "--json"],
                                  cwd=self.root, capture_output=True, encoding="utf-8", timeout=30)
        j_typst = subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"), "--install", "typst", "--json"],
                                 cwd=self.root, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(j_pandoc.returncode, j_typst.returncode)

    def test_search_order_is_pin_then_path_then_own_then_usual_folder_for_pandoc_and_typst(self):
        from pdfmd_engines import tools as engine_tools

        for tool in ("pandoc", "typst"):
            with self.subTest(tool=tool):
                exe_name = f"{tool}.exe" if sys.platform == "win32" else tool
                sub = self.root / f"order-{tool}"
                usual = sub / "usual"
                own = sub / "own"
                user_path = sub / "user"
                pinned = sub / "pinned"
                for d in (usual, own, user_path, pinned):
                    d.mkdir(parents=True)
                    exe = d / exe_name
                    exe.write_bytes(b"#!/bin/sh\necho ok\n")
                    exe.chmod(0o755)

                # Simulate Windows-style usual-folder probe returning `usual / exe_name` when not already on PATH
                def fake_locate(name):
                    if name == tool:
                        if found := pdfmd.which(tool):
                            return found, "path"
                        return str(usual / exe_name), "probe"
                    return None, ""

                key_dir = f"{tool}-dir"
                key_path = f"{tool}-path"
                with mock.patch.object(pdfmd, "INSTALL_DIRS_CLI", {key_dir: own}), \
                        mock.patch.object(engine_tools, "locate_tool", side_effect=fake_locate), \
                        mock.patch.object(engine_tools, "TOOLS_FOUND", {}):
                    # 1. Own copy beats usual install folder when PATH is empty
                    with mock.patch.dict(os.environ, {"PATH": ""}):
                        pdfmd.use_managed_tools()
                        self.assertEqual(Path(pdfmd.which(tool)).resolve(), (own / exe_name).resolve())
                    # 2. User PATH beats own copy (and usual folder)
                    with mock.patch.dict(os.environ, {"PATH": str(user_path)}):
                        pdfmd.use_managed_tools()
                        self.assertEqual(Path(pdfmd.which(tool)).resolve(), (user_path / exe_name).resolve())
                    # 3. Tool -path setting beats user PATH, own copy, and usual folder
                    with mock.patch.dict(os.environ, {"PATH": str(user_path)}), \
                            mock.patch.object(pdfmd, "TOOL_PATHS_CLI", {key_path: str(pinned / exe_name)}), \
                            engine_tools.tool_paths():
                        self.assertEqual(Path(pdfmd.which(tool)).resolve(), (pinned / exe_name).resolve())

    def test_every_pin_is_complete(self):
        from pdfmd_install import programs

        pinned = {row["id"]: row["pin"] for row in programs.load() if "pin" in row}
        self.assertEqual(set(pinned), {"pandoc", "git", "typst", "tectonic", "qpdf"})
        for program in ("pandoc", "typst", "tectonic"):
            entry = pinned[program]
            for platform_key in entry["assets"]:
                system, machine = platform_key.split("/", 1)
                with self.subTest(program=program, system=system, machine=machine):
                    version, name, url, sha256 = programs.pinned_asset(program, system, machine)
                    self.assertRegex(version, r"^[0-9][0-9.]*$")
                    self.assertRegex(sha256, r"^[0-9a-f]{64}$")
                    self.assertEqual(url, f"https://github.com/{entry['repository']}/releases/download/{entry['tag']}/{name}")
            self.assertGreaterEqual(len(entry["assets"]), 5, program)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_pinned_release_fallback_on_api_403_and_pin_script(self):
        from pdfmd_install import programs
        from pdfmd_result.explain import catalogue

        self.assertIn("install-pinned-release", catalogue())
        pinned = programs.pinned_asset("pandoc")
        if pinned is None:
            self.skipTest("no pinned Pandoc entry for this machine")
        version, name, expected_url, expected_sha = pinned
        self.assertIn(version, name)

        body = b"#!/bin/sh\necho 'pandoc 3.15'\n"
        payload = self._archive_for(name, body)
        actual_sha = hashlib.sha256(payload).hexdigest()
        http_403 = urllib.error.HTTPError("https://api.github.com/repos/jgm/pandoc/releases/latest", 403, "rate limit", {}, io.BytesIO(b""))
        self.addCleanup(http_403.close)
        seen_urls: list[str] = []

        def fake_open(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            seen_urls.append(url)
            if "api.github.com" in url:
                raise http_403
            return _FakeResponse(payload, content_length=len(payload))

        # Patch the pinned digest to match our tiny synthetic archive so download_file verifies it!
        fake_pin = (version, name, expected_url, actual_sha)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(programs, "pinned_asset", return_value=fake_pin), \
                mock.patch.object(pdfmd, "open_url", side_effect=fake_open), \
                mock.patch("pdfmd_log.result_event") as event, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ok = pdfmd.install_pandoc()
        self.assertTrue(ok, out.getvalue() + err.getvalue())
        self.assertIn(expected_url, seen_urls)
        self.assertIn("install-pinned-release", [c.args[2] for c in event.call_args_list])
        self.assertIn("3.15", out.getvalue() + err.getvalue())

        # Missing digest in API response also falls back to pinned release (when no own copy exists yet)
        (pdfmd.tools_directory() / "pandoc").unlink(missing_ok=True)
        seen_urls.clear()
        no_digest_release = _make_release([name], default_digest=None)
        def fake_open_no_digest(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            seen_urls.append(url)
            if "api.github.com" in url:
                return _FakeResponse(json.dumps(no_digest_release).encode("utf-8"))
            return _FakeResponse(payload, content_length=len(payload))
        with mock.patch.object(programs, "pinned_asset", return_value=fake_pin), \
                mock.patch.object(pdfmd, "open_url", side_effect=fake_open_no_digest), \
                mock.patch("pdfmd_log.result_event") as event, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(pdfmd.install_pandoc())
        self.assertIn(expected_url, seen_urls)
        self.assertIn("install-pinned-release", [c.args[2] for c in event.call_args_list])

        # Readable API list with digest takes the latest release, not the pin
        latest_url = f"https://example.invalid/latest/{name}"
        latest_release = {"tag_name": "3.16", "assets": [
            {"name": name, "browser_download_url": latest_url, "digest": "sha256:" + actual_sha}]}
        seen_urls.clear()
        def fake_open_latest(req, timeout):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            seen_urls.append(url)
            if "api.github.com" in url:
                return _FakeResponse(json.dumps(latest_release).encode("utf-8"))
            return _FakeResponse(payload, content_length=len(payload))
        with mock.patch.object(programs, "pinned_asset", return_value=fake_pin), \
                mock.patch.object(pdfmd, "open_url", side_effect=fake_open_latest), \
                mock.patch("pdfmd_log.result_event") as event, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(pdfmd.install_pandoc())
        self.assertIn(latest_url, seen_urls)
        self.assertNotIn(expected_url, seen_urls)
        self.assertNotIn("install-pinned-release", [c.args[2] for c in event.call_args_list])

        # Test scripts/pin_programs.py --check and --write using synthetic releases (no network)
        import importlib.util
        spec = importlib.util.spec_from_file_location("pin_programs", ROOT / "scripts" / "pin_programs.py")
        self.assertIsNotNone(spec)
        pin_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pin_mod)
        fake_releases = {
            "jgm/pandoc": {"tag_name": "3.15", "assets": [
                {"name": n, "browser_download_url": f"https://example.invalid/{n}",
                 "digest": "sha256:" + "11" * 32, "size": 35_000_000}
                for n in PANDOC_315_ASSETS
            ]},
            "git-for-windows/git": {"tag_name": "v2.52.0.windows.1", "assets": [
                {"name": "MinGit-2.52.0-64-bit.zip", "browser_download_url": "https://example.invalid/m64",
                 "digest": "sha256:" + "44" * 32, "size": 41_000_000},
                {"name": "MinGit-2.52.0-arm64.zip", "browser_download_url": "https://example.invalid/marm",
                 "digest": "sha256:" + "55" * 32, "size": 42_000_000},
            ]},
            "typst/typst": {"tag_name": "v0.14.0", "assets": [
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
        current_doc = json.loads(programs.PROGRAMS_FILE.read_text(encoding="utf-8"))
        table_data = pin_mod.collect_pins(fetch_release=lambda repo: fake_releases[repo])
        self.assertEqual(table_data["pandoc"]["tag"], "3.15")
        self.assertEqual(table_data["git"]["tag"], "v2.52.0.windows.1")
        self.assertEqual(table_data["typst"]["tag"], "v0.14.0")
        self.assertEqual(table_data["tectonic"]["tag"], "tectonic@0.17.0")
        rendered = pin_mod.render_programs_json(current_doc, table_data)
        self.assertIn("11" * 32, rendered)
        self.assertIn("v0.14.0", rendered)
        # Check diff detects newer tag
        diffs = pin_mod.compare_pins(current_doc, table_data)
        self.assertTrue(any("typst" in line for line in diffs))

    def test_missing_lzma_does_not_block_import_or_non_xz_install(self):
        tar_gz = self.root / "sample.tar.gz"
        tar_gz.write_bytes(_tar_gz_bytes({"pandoc-3.15/bin/pandoc": b"hello"}))
        tar_xz = self.root / "typst.tar.xz"
        tar_xz.write_bytes(b"\xfd7zXZ\x00dummy")
        out_dir = self.root / "out"
        code = (
            "import sys; from pathlib import Path\n"
            "sys.modules['_lzma'] = None\n"
            "sys.modules['lzma'] = None\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import pdfmd\n"
            "out = Path(sys.argv[4])\n"
            "got = pdfmd.extract_executable(Path(sys.argv[2]), 'pandoc', out)\n"
            "assert got.read_bytes() == b'hello'\n"
            "try:\n"
            "    pdfmd.extract_executable(Path(sys.argv[3]), 'typst', out)\n"
            "except pdfmd.ProgramInstallError as err:\n"
            "    assert err.reason == 'broken', err.reason\n"
            "    assert '.tar.xz' in str(err), str(err)\n"
            "else:\n"
            "    raise SystemExit('expected ProgramInstallError for .tar.xz')\n"
        )
        ran = subprocess.run([sys.executable, "-c", code, str(ROOT), str(tar_gz), str(tar_xz), str(out_dir)],
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_failed_cleanup_unlink_neither_fails_good_install_nor_hides_error(self):
        payload = _tar_gz_bytes({"pandoc-3.15/bin/pandoc": b"#!/bin/sh\necho 'pandoc 3.15'\n"})
        digest = hashlib.sha256(payload).hexdigest()
        dest_dir = self.root / "bin"
        locked = PermissionError(13, "locked by antivirus")

        # 1. Good install succeeds even when archive cleanup raises PermissionError
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(payload, content_length=len(payload))), \
                mock.patch.object(Path, "unlink", side_effect=locked):
            target, ver = pdfmd_install._install_checked_binary(
                "Pandoc", "https://example.invalid/p.tar.gz", digest, ".tar.gz", "pandoc", dest_dir)
        self.assertTrue(target.is_file())
        self.assertIn("3.15", ver)

        # 2. Checksum failure is not masked by locked cleanup
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(payload, content_length=len(payload))), \
                mock.patch.object(Path, "unlink", side_effect=locked):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.download_file("https://example.invalid/p.tar.gz", self.root / "x.bin", "0" * 64)
        self.assertEqual(caught.exception.reason, "damaged")

        # 3. Probe failure is not masked by locked cleanup
        broken_payload = _tar_gz_bytes({"pandoc-3.15/bin/pandoc": b"#!/bin/sh\nexit 1\n"})
        with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(broken_payload, content_length=len(broken_payload))), \
                mock.patch.object(Path, "unlink", side_effect=locked):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd_install._install_checked_binary(
                    "Pandoc", "https://example.invalid/b.tar.gz", hashlib.sha256(broken_payload).hexdigest(),
                    ".tar.gz", "pandoc", self.root / "bin2")
        self.assertEqual(caught.exception.reason, "broken")

        # 4. If _temp_archive exit raises, staged file is still removed
        bin3 = self.root / "bin3"
        @contextlib.contextmanager
        def failing_exit_archive(suffix):
            p = self.root / f"temp{suffix}"
            p.write_bytes(payload)
            try:
                yield p
            finally:
                raise RuntimeError("exit boom")

        with mock.patch.object(pdfmd_install, "_temp_archive", failing_exit_archive), \
                mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(payload, content_length=len(payload))):
            with self.assertRaises(RuntimeError):
                pdfmd_install._install_checked_binary(
                    "Pandoc", "https://example.invalid/p.tar.gz", digest, ".tar.gz", "pandoc", bin3)
        self.assertEqual(list(bin3.glob("*.part*")), [])

    def test_probe_executable_uses_install_probe_timeout_and_reports_wait(self):
        seen_timeouts: list[int | None] = []

        def fake_run(cmd, **kwargs):
            seen_timeouts.append(kwargs.get("timeout"))
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout") or 1)

        with mock.patch.object(pdfmd, "config_options", return_value={}), \
                mock.patch.object(subprocess, "run", side_effect=fake_run):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.probe_executable(self.root / "pandoc")
        self.assertEqual(seen_timeouts[-1], 60)
        self.assertEqual(caught.exception.reason, "broken")
        self.assertIn("60 s", str(caught.exception))

        with mock.patch.object(pdfmd, "config_options", return_value={"install-probe-timeout": 90}), \
                mock.patch.object(subprocess, "run", side_effect=fake_run):
            with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                pdfmd.probe_executable(self.root / "pandoc")
        self.assertEqual(seen_timeouts[-1], 90)
        self.assertIn("90 s", str(caught.exception))

        with mock.patch.object(pdfmd, "config_options", return_value={"install-probe-timeout": 0}), \
                mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "pandoc 3.15\n", "")) as ran:
            self.assertEqual(pdfmd.probe_executable(self.root / "pandoc"), "pandoc 3.15")
        self.assertIsNone(ran.call_args.kwargs.get("timeout"))

    @unittest.skipIf(sys.platform == "win32", "POSIX shell script stand-in")
    def test_pinned_fallback_keeps_same_or_newer_own_copy_and_replaces_older_or_broken(self):
        from pdfmd_install import programs

        pinned = programs.pinned_asset("pandoc")
        if pinned is None:
            self.skipTest("no pinned Pandoc entry for this machine")
        version, name, expected_url, _sha = pinned
        payload = self._archive_for(name, f"#!/bin/sh\necho 'pandoc {version}'\n".encode("utf-8"))
        actual_sha = hashlib.sha256(payload).hexdigest()
        fake_pin = (version, name, expected_url, actual_sha)
        own = pdfmd.tools_directory() / "pandoc"
        own.parent.mkdir(parents=True, exist_ok=True)
        http_403 = urllib.error.HTTPError("https://api.github.com/repos/jgm/pandoc/releases/latest", 403, "rate limit", {}, io.BytesIO(b""))
        self.addCleanup(http_403.close)

        # Same version (3.15) and newer version (3.16) are kept without downloading
        for existing_ver in (version, "3.16", "3.15.1"):
            with self.subTest(kept=existing_ver):
                script = f"#!/bin/sh\necho 'pandoc {existing_ver}'\n".encode("utf-8")
                own.write_bytes(script)
                own.chmod(0o755)
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(programs, "pinned_asset", return_value=fake_pin), \
                        mock.patch.object(pdfmd, "open_url", side_effect=http_403), \
                        mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertTrue(pdfmd.install_pandoc())
                self.assertEqual(own.read_bytes(), script)
                self.assertIn(existing_ver, out.getvalue() + err.getvalue())

        # Numeric comparison: 3.10 is newer than 3.9 (not lexicographic!)
        pin_39 = ("3.9", name, expected_url, actual_sha)
        script_310 = b"#!/bin/sh\necho 'pandoc 3.10'\n"
        own.write_bytes(script_310)
        own.chmod(0o755)
        with mock.patch.object(programs, "pinned_asset", return_value=pin_39), \
                mock.patch.object(pdfmd, "open_url", side_effect=http_403), \
                mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(pdfmd.install_pandoc())
        self.assertEqual(own.read_bytes(), script_310)

        # Older (3.14) and broken existing copies ARE replaced by pinned 3.15
        for old_script in (b"#!/bin/sh\necho 'pandoc 3.14'\n", b"#!/bin/sh\nexit 2\n"):
            with self.subTest(replaced=old_script):
                own.write_bytes(old_script)
                own.chmod(0o755)
                def fake_open(req, timeout):
                    url = req.full_url if hasattr(req, "full_url") else str(req)
                    if "api.github.com" in url:
                        raise http_403
                    return _FakeResponse(payload, content_length=len(payload))
                with mock.patch.object(programs, "pinned_asset", return_value=fake_pin), \
                        mock.patch.object(pdfmd, "open_url", side_effect=fake_open), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    self.assertTrue(pdfmd.install_pandoc())
                self.assertIn(f"pandoc {version}".encode("utf-8"), own.read_bytes())

    def test_unusable_github_answers_fall_back_to_pin_or_report_clearly_and_node_handles_bad_list(self):
        import http.client
        from pdfmd_install import programs

        bad_answers = [
            [],
            {"assets": None},
            {"assets": []},
            {"message": "Not Found"},
            {"tag_name": "99.0", "assets": [{"name": "other-platform.zip",
                                             "browser_download_url": "https://example.invalid/other.zip",
                                             "digest": "sha256:" + "aa" * 32}]},
        ]
        # Unpinned program (D2): clear message, no traceback
        for body in bad_answers:
            with self.subTest(d2=body):
                err = io.StringIO()
                with mock.patch.object(pdfmd_install, "d2_asset_pattern", return_value=r"d2-[^/]+-macos-arm64\.tar\.gz"), \
                        mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(json.dumps(body).encode("utf-8"))), \
                        mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                        contextlib.redirect_stderr(err):
                    self.assertFalse(pdfmd.install_d2())
                self.assertTrue(err.getvalue().strip(), f"expected clear message for {body!r}")

        # Pinned program (Pandoc): every unusable answer falls back to pin (verify pin URL is requested)
        pinned = programs.pinned_asset("pandoc")
        if pinned is not None:
            _ver, _name, expected_url, _sha = pinned
            for body in bad_answers:
                with self.subTest(pandoc_pin=body):
                    seen: list[str] = []
                    def fake_fetch(url, dest, sha, **_kw):
                        seen.append(url)
                        raise pdfmd.ProgramInstallError("offline", "stop after pin selected")
                    with mock.patch.object(pdfmd, "open_url", return_value=_FakeResponse(json.dumps(body).encode("utf-8"))), \
                            mock.patch.object(pdfmd, "download_file", side_effect=fake_fetch), \
                            contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                        self.assertFalse(pdfmd.install_pandoc())
                    self.assertEqual(seen, [expected_url])

        # node: IncompleteRead, AttributeError, TypeError while reading list give clear message, no traceback
        node_failures = [
            http.client.IncompleteRead(b"partial"),
            _FakeResponse(b"{}"),
            _FakeResponse(b"[null]"),
            _FakeResponse(b'"not-a-list"'),
        ]
        for failure in node_failures:
            with self.subTest(node=failure):
                err = io.StringIO()
                side = failure if isinstance(failure, Exception) else None
                ret = None if isinstance(failure, Exception) else failure
                with mock.patch.object(pdfmd, "open_url", side_effect=side, return_value=ret), \
                        mock.patch.object(pdfmd, "download_file", side_effect=AssertionError("must not download")), \
                        contextlib.redirect_stderr(err):
                    self.assertFalse(pdfmd_install.install_node())
                self.assertIn("node", err.getvalue().lower())

    def test_github_token_advice_only_on_rate_limit(self):
        # 403 and 429 carry GITHUB_TOKEN advice
        for code in (403, 429):
            err_http = urllib.error.HTTPError("https://api.github.com/repos/a/b/releases/latest", code, "limit", {}, io.BytesIO(b""))
            self.addCleanup(err_http.close)
            with mock.patch.object(pdfmd, "open_url", side_effect=err_http):
                with self.assertRaises(pdfmd.ProgramInstallError) as caught:
                    pdfmd.checked_asset("a/b", "x.zip", exact=True)
            text = pdfmd_install.format_install_error("Pandoc", caught.exception, "brew install pandoc")
            self.assertIn("GITHUB_TOKEN", text)

        # Missing digest (not rate-limited) does NOT suggest GITHUB_TOKEN
        no_digest = pdfmd.ProgramInstallError("no-checksum", "the release lists no SHA-256 checksum for x.zip")
        self.assertNotIn("GITHUB_TOKEN", pdfmd_install.format_install_error("Pandoc", no_digest, "brew install pandoc"))

        # Offline / broken file download does NOT suggest GITHUB_TOKEN
        offline = pdfmd.ProgramInstallError("offline", "download broke off after 1.0 of 12 MB")
        self.assertNotIn("GITHUB_TOKEN", pdfmd_install.format_install_error("Pandoc", offline, "brew install pandoc"))


if __name__ == "__main__":
    unittest.main()
