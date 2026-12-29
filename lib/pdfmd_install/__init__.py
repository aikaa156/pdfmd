"""`pdfmd --install KIND`: the pip packages of a kind (`INSTALL_SPECS`, `install_extra`), and the tools pdfmd fetches itself, each
checked against a SHA-256: Pandoc's, Typst's, Tectonic's, D2's and resvg's release binaries (`install_pandoc`, `install_typst`,
`install_tectonic`, `install_d2`, `install_resvg`, from GitHub's release list via `checked_asset`, with pinned-release fallback in
`programs.json` via `programs.py` for Pandoc, Git, Typst and Tectonic), node (`install_node`), KaTeX and MathJax for the math of WeasyPrint's PDFs
(`install_katex`, `install_mathjax`), Graphviz as WebAssembly (`install_diagram`), Calibre (`install_calibre`), the kits of a
repository (`install_kits`) and the fonts (`install_fonts`); with the argparse types of `--install` and `--uninstall` (`install_kind`,
`uninstall_kind`).

Moved out of `pdfmd.py` unchanged (v3.33.35), with `INSTALL_SPECS`, the `TYPST_*`, `TECTONIC_*`, `D2_*`, `GRAPHVIZ_*` and
`NODE_*` tables, `KATEX_SHA256`, `KATEX_KEPT`, `MATHJAX_REGISTRY`, `MATHJAX_SOURCE_SHA256`, `MATHJAX_FONT_SIZES`, the
`MATHJAX_BUNDLE_*` lists, `DIAGRAM_INSTALLS`, `CALIBRE_REPOSITORY` and `KIT_SOURCES_DEFAULT`. `core` is the `pdfmd` module, bound by
`pdfmd.py` when it loads (the first binding wins); the pdfmd names the code uses (`INSTALL_KINDS`, `INSTALL_SIZES`, `KATEX_VERSION`,
`KATEX_PACKAGE`, `MATHJAX_DEFAULT_FONT`, `MATHJAX_FONT_SHA256`, `MATHJAX_VERSION`, `PDFMD_VERSION`, `CHATTER_CLI`, `batchocr_spec`,
`batchocr_version`, `config_options`, `data_root`, `display_path`, `find_batchocr`, `fonts_directory`, `install_ocr_languages`,
`install_ocr_tools`, `kits_install_directory`, `mathjax_font_package`, `open_url`, `own_python_folder`, `reset_font_caches`,
`resolve_calibre`, `system_install_hint`, `tools_directory`, `typst_version`, `unicode_module`, `use_managed_tools` and `which`) are
read as `core.X` when it runs. `TYPST_MIN` and `typst_too_old` (v3.33.62) are new here: the oldest Typst pdfmd builds with, and the line that says the one found is older. `KATEX_PACKAGE` and `KATEX_VERSION`
now live in `pdfmd_html` (v3.33.257); the version precedes the URL built from it. Tests patch `checked_asset`, `download_archive`,
`download_file`, `install_extra`, `install_pandoc`, `install_tectonic`, `install_typst`, `pandoc_asset_pattern`, `probe_executable`,
`typst_asset_name` and `d2_asset_name` of this package as `pdfmd.X` (and `config_options`, `data_root`, `resolve_calibre` and
`which`): every use of them here is `core.X`, so a patch reaches it. `urllib.request` is imported inside the functions that fetch
(start-up time, v3.32.55); `tarfile` and `zipfile` are imported here at the top and load through this package, not through imports in
`pdfmd.py` (wave 5, step 5b).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import importlib
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, mkdtemp

from pdfmd_config.destinations import destination, font_targets
from pdfmd_base import core
from pdfmd_log import emit, visible


# `pdfmd --install KIND` / `pdfmd-cli[KIND]`; the version ranges match the
# vendored inkmd and the md2pdf this code was written against.
INSTALL_SPECS = {
    "translit": ["pypinyin", "anyascii"],
    "emoji": ["inkmd>=0.5,<0.6"],
    "math": ["pymd2pdf>=0.6,<0.7", "matplotlib"],
    "pikepdf": ["pikepdf"],
    "tui": ["prompt_toolkit>=3"],
}


PROGRAM_INSTALL_REASONS = ("damaged", "broken", "no-room", "blocked", "offline", "no-checksum", "occupied")
INSTALL_MAX_MB = 512                     # default unpacked executable cap (`options.install-max-mb`; 0 = no limit)
INSTALL_TREE_MAX_MB = 512                # default unpacked multi-file folder cap (`options.install-tree-max-mb`; 0 = no limit)
INSTALL_TREE_MAX_FILES = 10000           # default unpacked multi-file count cap (`options.install-tree-max-files`; 0 = no limit)
INSTALL_PROBE_TIMEOUT = 60               # default first-start probe timeout in seconds (`options.install-probe-timeout`; 0 = no limit)
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_BLOCKED_WINERRORS = frozenset({5, 225, 1260, 4551})
_IN_USE_WINERRORS = frozenset({5, 32, 33})
_NO_ROOM_WINERRORS = frozenset({39, 112})
_NO_ROOM_ERRNOS = frozenset(filter(None, (errno.ENOSPC, getattr(errno, "EDQUOT", None))))
_WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
)
DOWNLOAD_PROGRESS_INTERVAL = 0.5         # rewrite terminal download progress at most twice a second


class ProgramInstallError(OSError):
    """Structured failure of a checked program install, with a machine-readable ``reason``."""

    def __init__(self, reason: str, message: str, *, cause: BaseException | None = None, rate_limited: bool = False):
        if reason not in PROGRAM_INSTALL_REASONS:
            raise ValueError(f"unknown install failure reason: {reason!r}")
        self.reason = reason
        self.detail = message
        self.cause = cause
        self.rate_limited = rate_limited
        super().__init__(message)


def _unlink_quiet(path: Path | None) -> None:
    """Remove a temporary file without failing a good install or masking an earlier error (e.g. Windows AV lock)."""
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _rmtree_quiet(path: Path | None) -> None:
    """Remove a temporary directory without failing a good install or masking an earlier error."""
    if path is None:
        return
    try:
        if path.exists() or path.is_symlink():
            shutil.rmtree(path)
    except OSError:
        pass


TREE_MARK = ".pdfmd-program"             # stands in a program folder that pdfmd has unpacked: only such a folder is ever replaced


@contextlib.contextmanager
def program_folder(target: Path):
    """Holds ``target``, a folder with a whole program (git), for one install: a second pdfmd is refused meanwhile. A folder that pdfmd did
    not make is refused too. What an earlier run left is put in order: an old copy without a new one goes back to its place first, and
    only then are the leftovers removed."""
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        # The file stays where it is: whoever waits has to hold the same one.
        lock = (target.parent / f".{target.name}.pdfmd-lock").open("a+b")
    except OSError as error:
        raise _os_install_error(error, f"could not write in {target.parent}") from None
    with lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ProgramInstallError("occupied", f"another pdfmd is installing into {target} right now") from None
        old = f".{target.name}.pdfmd-old-"
        left = [entry for entry in target.parent.iterdir() if entry.name.startswith((old, f".{target.name}.pdfmd-tmp-"))]
        if not os.path.lexists(target):
            kept = [entry for entry in left if entry.name.startswith(old) and (entry / TREE_MARK).is_file()]
            if kept:
                newest = max(kept, key=lambda entry: entry.stat().st_mtime)
                try:
                    newest.rename(target)
                except OSError as error:
                    raise _os_install_error(error, f"could not put {newest} back to {target}") from None
        elif target.is_symlink() or not target.is_dir() or (any(target.iterdir()) and not (target / TREE_MARK).is_file()):
            raise ProgramInstallError("occupied", f"{target} is there already and pdfmd did not make it, so it stays as it is; "
                                                  "choose another folder with --tools-dir")
        for entry in left:
            _rmtree_quiet(entry)
        yield


def _install_nonneg_int(key: str, default: int) -> int:
    value = core.config_options().get(key, default)
    if isinstance(value, bool):
        emit("warning", "install-number-invalid",
             f"WARN  config: {key} must be a whole number (got {value!r}); using {default}",
             file=sys.stderr)
        return default
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        emit("warning", "install-number-invalid",
             f"WARN  config: {key} must be a whole number (got {value!r}); using {default}",
             file=sys.stderr)
        return default
    return max(number, 0)


def install_max_bytes() -> int:
    """Maximum unpacked size of one downloaded executable in bytes (`options.install-max-mb`, default 512; 0 = no limit)."""
    return _install_nonneg_int("install-max-mb", INSTALL_MAX_MB) * 1048576


def install_tree_max_bytes() -> int:
    """Maximum total unpacked size of a downloaded program folder in bytes (`options.install-tree-max-mb`, default 512; 0 = no limit)."""
    return _install_nonneg_int("install-tree-max-mb", INSTALL_TREE_MAX_MB) * 1048576


def install_tree_max_files() -> int:
    """Maximum number of files in a downloaded program folder (`options.install-tree-max-files`, default 10000; 0 = no limit)."""
    return _install_nonneg_int("install-tree-max-files", INSTALL_TREE_MAX_FILES)


def install_probe_timeout() -> int | None:
    """Timeout in seconds for starting a downloaded executable (`options.install-probe-timeout`, default 60; 0 = no limit)."""
    seconds = _install_nonneg_int("install-probe-timeout", INSTALL_PROBE_TIMEOUT)
    return None if seconds == 0 else seconds


def _os_install_error(error: BaseException, context: str, *, executing: bool = False) -> ProgramInstallError:
    if isinstance(error, ProgramInstallError):
        return error
    winerror = getattr(error, "winerror", None)
    errnum = getattr(error, "errno", None)
    if errnum in _NO_ROOM_ERRNOS or winerror in _NO_ROOM_WINERRORS:
        return ProgramInstallError("no-room", f"{context}: {error}", cause=error)
    if isinstance(error, PermissionError) or errnum in (errno.EACCES, errno.EPERM) or winerror in _BLOCKED_WINERRORS:
        return ProgramInstallError("blocked", f"{context}: {error}", cause=error)
    if not executing and isinstance(error, (TimeoutError, ConnectionError)):
        return ProgramInstallError("offline", f"{context}: {error}", cause=error)
    return ProgramInstallError("broken", f"{context}: {error}", cause=error)


def format_install_error(program: str, error: ProgramInstallError, hint: str) -> str:
    """Turn a ProgramInstallError into plain terminal words (never advising to switch a protection off)."""
    if error.reason == "no-checksum":
        token = ", set GITHUB_TOKEN," if error.rate_limited else ""
        return (f"Could not verify {program}: {error.detail}. No download was made without a SHA-256 checksum. "
                f"Try again later{token} or install it yourself: {hint}")
    if error.reason == "offline":
        return (f"Could not reach the download for {program} ({error.detail}). "
                f"Check your connection and try again later, or install it yourself: {hint}")
    if error.reason == "damaged":
        return (f"The downloaded {program} archive is damaged ({error.detail}). "
                f"Nothing was replaced; try again later, or install it yourself: {hint}")
    if error.reason == "no-room":
        return (f"Not enough free space to install {program} ({error.detail}). "
                f"Free some disk space or choose another folder with --tools-dir, then try again.")
    if error.reason == "blocked":
        return (f"The system refused to place or start {program} ({error.detail}). "
                f"Install it yourself or choose a copy you already have: {hint}")
    if error.reason == "occupied":
        return f"{program} was not installed: {error.detail}."
    return (f"The downloaded {program} archive or program is broken ({error.detail}). "
            f"Nothing was replaced; try again later, or install it yourself: {hint}")


def _report_install_error(program: str, error: ProgramInstallError, hint: str, *, missing_checksum: bool = False) -> None:
    text = format_install_error(program, error, hint)
    if error.reason == "no-checksum" or missing_checksum:
        emit("error", "install-no-checksum", f"ERROR  {text}", file=sys.stderr)
    else:
        print(text, file=sys.stderr)


@contextlib.contextmanager
def _temp_archive(suffix: str):
    fd, raw = tempfile.mkstemp(prefix="pdfmd-download-", suffix=suffix)
    os.close(fd)
    archive = Path(raw)
    try:
        yield archive
    finally:
        _unlink_quiet(archive)


PANDOC_REPOSITORY = "jgm/pandoc"
PANDOC_TARGETS = {
    ("windows", "x86_64"): "windows-x86_64.zip",
    ("windows", "aarch64"): "windows-x86_64.zip",     # Windows on ARM runs the x86_64 release
    ("darwin", "aarch64"): "arm64-macOS.zip",
    ("darwin", "x86_64"): "x86_64-macOS.zip",
    ("linux", "x86_64"): "linux-amd64.tar.gz",
    ("linux", "aarch64"): "linux-arm64.tar.gz",
}


def pandoc_install_hint() -> str:
    if sys.platform == "darwin":
        return "brew install pandoc"
    if sys.platform == "win32":
        return "winget install JohnMacFarlane.Pandoc"
    return "sudo apt install pandoc (or https://pandoc.org/installing.html)"


def pandoc_asset_pattern(system: str | None = None, machine: str | None = None) -> str | None:
    """The regular expression of Pandoc's release archive for this machine (e.g. `pandoc-3.15-arm64-macOS.zip`), or None."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    target = PANDOC_TARGETS.get((system, machine))
    if target is None:
        return None
    return r"pandoc-[\d.]+-" + re.escape(target)


GIT_REPOSITORY = "git-for-windows/git"


def git_install_hint() -> str:
    if sys.platform == "darwin":
        return "xcode-select --install (or brew install git)"
    if sys.platform == "win32":
        return "winget install Git.Git (or https://git-scm.com/download/win)"
    if core.which("apt-get") or core.which("apt"):
        return "sudo apt install git"
    if core.which("dnf"):
        return "sudo dnf install git"
    if core.which("pacman"):
        return "sudo pacman -S git"
    return "install git with your system package manager (e.g. sudo apt install git)"


def git_asset_pattern(system: str | None = None, machine: str | None = None) -> str | None:
    """MinGit release archive regex for Windows (rejecting busybox and 32-bit variants), None elsewhere."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    if system != "windows":
        return None
    if machine == "x86_64":
        return r"MinGit-\d+(?:\.\d+)+-64-bit\.zip"
    if machine == "aarch64":
        return r"MinGit-\d+(?:\.\d+)+-arm64\.zip"
    return None


TYPST_REPOSITORY = "typst/typst"
TYPST_TARGETS = {
    ("linux", "x86_64"): "x86_64-unknown-linux-musl", ("linux", "aarch64"): "aarch64-unknown-linux-musl",
    ("darwin", "x86_64"): "x86_64-apple-darwin", ("darwin", "aarch64"): "aarch64-apple-darwin",
    ("windows", "x86_64"): "x86_64-pc-windows-msvc", ("windows", "aarch64"): "aarch64-pc-windows-msvc",
}


# The oldest Typst pdfmd builds with (v3.33.62), a version fact: `par.spacing` (the space between paragraphs, `indent: true`,
# paragraph-spacing) and a `set document` in the body (a title or authors kept for the PDF's properties) are Typst 0.12's.
TYPST_MIN = (0, 12)


def typst_too_old() -> str | None:
    """The line that says the `typst` found is older than TYPST_MIN, and where a newer one comes from; None for a current one,
    for none found and for one that says no version. `typst_version()` is cached, so asking again (the build record asks too)
    starts no second process. An engine too old is treated as one that is missing: `-e typst` stops with this line, a list
    (`-e typst,lualatex`) goes on to the next with it as a NOTE, and the automatic chain passes Typst over (SKIP) when it
    gets there."""
    version = core.typst_version()
    if version == (0,) or version >= TYPST_MIN:
        return None
    found = core.which("typst")
    own = found is not None and Path(found).resolve().parent == destination('typst').resolve()
    advice = ("`pdfmd --install typst` puts a current one in its place" if own else
              f"update it ({core.display_path(Path(found)) if found else 'typst'}; github.com/{TYPST_REPOSITORY}/releases), "
              "or take it off PATH and run `pdfmd --install typst`")
    return (f"Typst {'.'.join(map(str, version))} is older than {'.'.join(map(str, TYPST_MIN))}, which pdfmd needs: "
            + advice)


def typst_asset_name(system: str | None = None, machine: str | None = None) -> str | None:
    """The file name of Typst's release archive for this machine, or None."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    target = TYPST_TARGETS.get((system, machine))
    if target is None:
        return None
    return f"typst-{target}.zip" if system == "windows" else f"typst-{target}.tar.xz"


def checked_asset(repository: str, pattern: str, *, exact: bool = False,
                  release: dict | None = None) -> tuple[str, str, str] | None:
    """Return ``(name, url, sha256)`` from GitHub's latest release, or None when no asset matches this platform.
    Raises ``ProgramInstallError`` with ``no-checksum`` (rate limit or missing SHA-256) or ``offline`` (network failure)."""
    import urllib.error
    import urllib.request  # here, not at the top: only this needs it (start-up time, v3.32.55)
    from http.client import HTTPException

    if release is None:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": f"pdfmd/{core.PDFMD_VERSION}"}
        if os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
        request = urllib.request.Request(f"https://api.github.com/repos/{repository}/releases/latest", headers=headers)
        try:
            with core.open_url(request, 30) as response:
                release = json.load(response)
        except urllib.error.HTTPError as error:
            code = getattr(error, "code", None)
            error.close()
            if code in (403, 429):
                raise ProgramInstallError(
                    "no-checksum",
                    f"GitHub's release list could not be read (HTTP {code}, hourly rate limit)",
                    cause=error,
                    rate_limited=True,
                ) from None
            raise ProgramInstallError("offline", f"GitHub's release list returned HTTP {code}", cause=error) from None
        except (urllib.error.URLError, HTTPException, OSError, ValueError) as error:
            raise ProgramInstallError("offline", f"GitHub's release list could not be read ({error})", cause=error) from None

    if not isinstance(release, dict):
        raise ProgramInstallError("offline", "GitHub's release list was not a release object")
    assets = release.get("assets")
    if not isinstance(assets, list):
        message = release.get("message")
        detail = f"GitHub's release list answered: {message}" if isinstance(message, str) and message else "GitHub's release list had no asset list"
        raise ProgramInstallError("offline", detail)
    if not assets:
        raise ProgramInstallError("offline", "GitHub's latest release lists no files yet")
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        asset_name = str(asset.get("name", ""))
        matched = (asset_name == pattern) if exact else bool(re.fullmatch(pattern, asset_name))
        if not matched:
            continue
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:"):
            hex_digest = digest.split(":", 1)[1]
            if SHA256_RE.fullmatch(hex_digest):
                url = asset.get("browser_download_url")
                if not isinstance(url, str) or not url.startswith("https://"):
                    raise ProgramInstallError("offline", f"GitHub's release list has no address for {asset_name}")
                return asset_name, url, hex_digest
        raise ProgramInstallError("no-checksum", f"the release lists no SHA-256 checksum for {asset_name}")
    return None


def _mb_text(size: int) -> str:
    mb = size / 1_000_000
    return f"{mb:.0f}" if mb >= 10 else f"{mb:.1f}"


def _progress_span(received: int, total: int | None) -> str:
    if total is not None and total > 0:
        return f"{_mb_text(received)} of {_mb_text(total)} MB"
    return f"{_mb_text(received)} MB"


@contextlib.contextmanager
def _terminal_progress():
    """Single rewritten progress line on an interactive terminal, at most twice a second; silent otherwise."""
    active = sys.stdout.isatty() and visible("normal") and core.CHATTER_CLI not in ("warnings", "result", "off")
    if not active:
        yield None
        return
    state = {"last": -DOWNLOAD_PROGRESS_INTERVAL, "width": 0}

    def show(received: int, total: int | None) -> None:
        now = time.monotonic()
        if now - state["last"] < DOWNLOAD_PROGRESS_INTERVAL and (total is None or received < total):
            return
        state["last"] = now
        line = f"  {_progress_span(received, total)}"
        pad = max(0, state["width"] - len(line))
        state["width"] = max(state["width"], len(line))
        sys.stdout.write("\r" + line + (" " * pad))
        sys.stdout.flush()

    try:
        yield show
    finally:
        if state["width"]:
            sys.stdout.write("\r" + (" " * state["width"]) + "\r")
            sys.stdout.flush()


def download_archive(url: str, destination: Path, sha256: str | None = None, *, progress=None) -> None:
    """Download ``url`` to ``destination``; used directly for non-program archives (kits) and by ``download_file()``."""
    import socket
    import urllib.error
    import urllib.request
    from http.client import HTTPException, IncompleteRead

    request = urllib.request.Request(url, headers={"User-Agent": f"pdfmd/{core.PDFMD_VERSION}"})
    digest = hashlib.sha256()
    received = 0
    total: int | None = None
    try:
        with _terminal_progress() as tty_progress:
            reporter = progress if progress is not None else tty_progress
            with core.open_url(request, 120) as response, destination.open("wb") as handle:
                headers = getattr(response, "headers", None)
                raw_total = headers.get("Content-Length") if headers is not None else None
                try:
                    total = int(raw_total) if raw_total is not None and int(raw_total) >= 0 else None
                except (TypeError, ValueError):
                    total = None
                while True:
                    try:
                        chunk = response.read(64 * 1024)
                    except IncompleteRead as error:
                        received += len(error.partial or b"")
                        raise ProgramInstallError(
                            "offline",
                            f"download broke off after {_progress_span(received, total)}",
                            cause=error,
                        ) from None
                    except (TimeoutError, socket.timeout) as error:
                        raise ProgramInstallError(
                            "offline",
                            f"download stalled after {_progress_span(received, total)} (timed out)",
                            cause=error,
                        ) from None
                    if not chunk:
                        break
                    digest.update(chunk)
                    try:
                        handle.write(chunk)
                    except OSError as error:
                        raise _os_install_error(error, f"could not write {destination}") from None
                    received += len(chunk)
                    if reporter is not None:
                        reporter(received, total)
    except ProgramInstallError:
        _unlink_quiet(destination)
        raise
    except (urllib.error.URLError, HTTPException, TimeoutError, socket.timeout, ConnectionError) as error:
        _unlink_quiet(destination)
        if received:
            raise ProgramInstallError(
                "offline",
                f"download broke off after {_progress_span(received, total)} ({error})",
                cause=error,
            ) from None
        raise ProgramInstallError("offline", f"download failed for {url}: {error}", cause=error) from None
    except OSError as error:
        _unlink_quiet(destination)
        raise _os_install_error(error, f"could not download {url}") from None
    except BaseException:
        _unlink_quiet(destination)
        raise
    if total is not None and received < total:
        _unlink_quiet(destination)
        raise ProgramInstallError("offline", f"download broke off after {_progress_span(received, total)}")
    if sha256 and digest.hexdigest() != sha256.lower():
        _unlink_quiet(destination)
        raise ProgramInstallError("damaged", f"SHA-256 mismatch for {url}: expected {sha256}, got {digest.hexdigest()}")


def download_file(url: str, destination: Path, sha256: str | None, *, progress=None) -> None:
    """Download ``url`` to ``destination``, requiring a valid 64-hex SHA-256 before contacting the network.
    Optional ``progress(bytes_so_far, total_or_none)`` is called per chunk; any exception it raises stops cleanly."""
    if not isinstance(sha256, str) or not SHA256_RE.fullmatch(sha256):
        raise ProgramInstallError("no-checksum", f"no valid SHA-256 checksum was provided for {url}")
    download_archive(url, destination, sha256, progress=progress)


def _replace_executable(staged: Path, target: Path) -> Path:
    """Atomically move ``staged`` over ``target``; on failure clean ``staged`` and leave ``target`` untouched."""
    try:
        os.replace(staged, target)
    except OSError as error:
        _unlink_quiet(staged)
        winerror = getattr(error, "winerror", None)
        if target.exists() and (isinstance(error, PermissionError) or winerror in _IN_USE_WINERRORS):
            raise ProgramInstallError(
                "blocked",
                f"cannot replace {target} while it is running (close any program using {target.name} and try again)",
                cause=error,
            ) from None
        raise _os_install_error(error, f"could not install {target}") from None
    except BaseException:
        _unlink_quiet(staged)
        raise
    return target


def probe_executable(path: Path) -> str:
    """Run ``path --version`` once to verify it starts; return the first output line or raise ProgramInstallError."""
    timeout = install_probe_timeout()
    try:
        ran = subprocess.run([str(path), "--version"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as error:
        waited = f" after {timeout} s" if timeout is not None else ""
        raise ProgramInstallError("broken", f"{path.name} did not answer --version{waited}", cause=error) from None
    except OSError as error:
        raise _os_install_error(error, f"could not start {path.name}", executing=True) from None
    if ran.returncode != 0:
        detail = (ran.stderr or ran.stdout or "").strip()
        raise ProgramInstallError("broken", f"{path.name} exited with status {ran.returncode}"
                                  + (f": {detail}" if detail else ""))
    lines = [line.strip() for line in (ran.stdout or "").splitlines() if line.strip()]
    return lines[0] if lines else path.stem


def _copy_bounded(src, dst, limit: int, label: str, *, expected_size: int | None = None) -> int:
    written = 0
    while True:
        chunk = src.read(64 * 1024)
        if not chunk:
            break
        written += len(chunk)
        if limit and written > limit:
            raise ProgramInstallError(
                "broken",
                f"{label} exceeds the unpacked size limit ({limit // 1048576 or 1} MB, install-max-mb)",
            )
        try:
            dst.write(chunk)
        except OSError as error:
            raise _os_install_error(error, f"could not unpack {label}") from None
    if expected_size is not None and written != expected_size:
        raise ProgramInstallError("broken", f"{label} is truncated ({written} of {expected_size} bytes)")
    return written


def extract_executable(archive: Path, wanted: str, destination: Path, inside: str = "", *,
                       max_bytes: int | None = None, stage_only: bool = False) -> Path:
    """Extract only the single regular executable ``wanted`` from a .zip / .tar.* into ``destination``; with ``inside``
    (`bin`), only inside a folder of that name. Refuses links, damaged/truncated archives and oversized bombs.
    When ``stage_only`` is true, returns the staged executable beside ``target`` so the caller can probe it first."""
    limit = install_max_bytes() if max_bytes is None else max_bytes

    def chosen(name: str) -> bool:
        path = PurePosixPath(name.replace("\\", "/"))
        return path.name == wanted and (not inside or path.parent.name == inside)

    destination.mkdir(parents=True, exist_ok=True)
    suffix = f".part{Path(wanted).suffix}" if os.name == "nt" else ".part"
    try:
        fd, raw_stage = tempfile.mkstemp(prefix=f".{Path(wanted).stem}.", suffix=suffix, dir=destination)
    except OSError as error:
        raise _os_install_error(error, f"could not create a temporary file in {destination}") from None
    staged = Path(raw_stage)
    try:
        try:
            out = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with out:
            if archive.suffix.lower() == ".zip":
                try:
                    with zipfile.ZipFile(archive) as bundle:
                        candidates = []
                        for info in bundle.infolist():
                            if info.is_dir() or not chosen(info.filename):
                                continue
                            mode = info.external_attr >> 16
                            ftype = stat.S_IFMT(mode)
                            if ftype and ftype != stat.S_IFREG:
                                raise ProgramInstallError("broken", f"{archive.name}: {info.filename} is a link, not a program")
                            candidates.append(info)
                        if not candidates:
                            raise ProgramInstallError("broken", f"{wanted} is not in {archive.name}")
                        info = next((c for c in candidates if PurePosixPath(c.filename.replace("\\", "/")).parent.name == "bin"),
                                    candidates[0])
                        if limit and info.file_size > limit:
                            raise ProgramInstallError(
                                "broken",
                                f"{archive.name}: {info.filename} exceeds the unpacked size limit ({limit // 1048576 or 1} MB, install-max-mb)",
                            )
                        with bundle.open(info) as member_stream:
                            _copy_bounded(member_stream, out, limit, f"{archive.name}: {info.filename}")
                except ProgramInstallError:
                    raise
                except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError) as error:
                    raise ProgramInstallError("broken", f"damaged ZIP archive {archive.name}: {error}", cause=error) from None
            else:
                try:
                    import lzma
                    tar_errors: tuple[type[BaseException], ...] = (tarfile.TarError, EOFError, zlib.error, lzma.LZMAError)
                except ImportError:
                    if archive.name.lower().endswith((".tar.xz", ".txz", ".xz")):
                        raise ProgramInstallError(
                            "broken",
                            f"this Python cannot unpack .tar.xz archives ({archive.name}: lzma module is not available)",
                        ) from None
                    tar_errors = (tarfile.TarError, EOFError, zlib.error)
                try:
                    with tarfile.open(archive, mode="r:*") as bundle:
                        candidates = []
                        for member in bundle.getmembers():
                            if not chosen(member.name):
                                continue
                            if member.issym() or member.islnk():
                                raise ProgramInstallError("broken", f"{archive.name}: {member.name} is a link, not a program")
                            if member.isreg():
                                candidates.append(member)
                        if not candidates:
                            raise ProgramInstallError("broken", f"{wanted} is not in {archive.name}")
                        found = next((c for c in candidates if PurePosixPath(c.name.replace("\\", "/")).parent.name == "bin"),
                                     candidates[0])
                        if limit and found.size > limit:
                            raise ProgramInstallError(
                                "broken",
                                f"{archive.name}: {found.name} exceeds the unpacked size limit ({limit // 1048576 or 1} MB, install-max-mb)",
                            )
                        member_stream = bundle.extractfile(found)
                        if member_stream is None:
                            raise ProgramInstallError("broken", f"{wanted} could not be read from {archive.name}")
                        with member_stream:
                            _copy_bounded(member_stream, out, limit, f"{archive.name}: {found.name}", expected_size=found.size)
                except ProgramInstallError:
                    raise
                except tar_errors as error:
                    raise ProgramInstallError("broken", f"damaged tar archive {archive.name}: {error}", cause=error) from None
            out.flush()
            os.fsync(out.fileno())
        if os.name != "nt":
            staged.chmod(0o755)
    except BaseException:
        _unlink_quiet(staged)
        raise
    if stage_only:
        return staged
    return _replace_executable(staged, destination / wanted)


def _validate_tree_member_path(raw_name: str, archive_name: str, seen_lower: set[str], *, is_dir: bool) -> PurePosixPath | None:
    """Validate one archive member path before writing anything. Returns normalized relative path or None for root dir."""
    if "\x00" in raw_name:
        raise ProgramInstallError("broken", f"{archive_name}: invalid NUL byte in member name")
    normalised = raw_name.replace("\\", "/")
    if normalised.startswith("/"):
        raise ProgramInstallError("broken", f"{archive_name}: absolute path refused: {raw_name}")
    if ":" in normalised:
        raise ProgramInstallError("broken", f"{archive_name}: drive letter or colon refused: {raw_name}")
    trimmed = normalised.rstrip("/")
    if not trimmed:
        if is_dir:
            return None
        raise ProgramInstallError("broken", f"{archive_name}: empty file path refused")
    parts = trimmed.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise ProgramInstallError("broken", f"{archive_name}: unsafe path segment refused: {raw_name}")
        if part[-1] in (" ", "."):
            raise ProgramInstallError("broken", f"{archive_name}: trailing space or dot refused: {raw_name}")
        stem = part.split(".", 1)[0].casefold()
        if stem in _WINDOWS_RESERVED_NAMES:
            raise ProgramInstallError("broken", f"{archive_name}: reserved Windows name refused: {raw_name}")
    rel = PurePosixPath(*parts)
    if not is_dir:
        folded = rel.as_posix().casefold()
        if folded in seen_lower:
            raise ProgramInstallError("broken", f"{archive_name}: paths differ only in case: {raw_name}")
        seen_lower.add(folded)
    return rel


def _replace_tree(staged: Path, target: Path) -> Path:
    """Swap ``staged`` into ``target``, keeping the old folder until the new one is in place and restoring it on failure."""
    if not target.exists():
        try:
            staged.rename(target)
        except OSError as error:
            _rmtree_quiet(staged)
            raise _os_install_error(error, f"could not install {target}") from None
        except BaseException:
            _rmtree_quiet(staged)
            raise
        return target
    backup = target.parent / f".{target.name}.pdfmd-old-{os.getpid()}-{int(time.monotonic() * 1000)}"
    counter = 0
    while backup.exists():
        counter += 1
        backup = target.parent / f".{target.name}.pdfmd-old-{os.getpid()}-{counter}"
    try:
        target.rename(backup)
    except OSError as error:
        _rmtree_quiet(staged)
        winerror = getattr(error, "winerror", None)
        if isinstance(error, PermissionError) or winerror in _IN_USE_WINERRORS:
            raise ProgramInstallError(
                "blocked",
                f"cannot replace {target} while a program inside it is running (close any program using it and try again)",
                cause=error,
            ) from None
        raise _os_install_error(error, f"could not replace {target}") from None
    try:
        staged.rename(target)
    except BaseException as error:
        kept = ""
        try:
            backup.rename(target)
        except OSError:
            kept = f"; the former folder is {backup}, and the next `--install` puts it back"
        _rmtree_quiet(staged)
        if isinstance(error, OSError):
            raise _os_install_error(error, f"could not move new folder into {target}{kept}") from None
        raise
    _rmtree_quiet(backup)
    return target


def extract_tree(archive: Path, target: Path, *, max_bytes: int | None = None,
                 max_files: int | None = None, stage_only: bool = False) -> Path:
    """Safely unpack a multi-file program archive (.zip / .tar.*) into a staged folder beside ``target`` (inside ``program_folder(target)``).
    Checks total size, file count, links and every member name BEFORE creating the staging folder or writing any file."""
    limit_bytes = install_tree_max_bytes() if max_bytes is None else max_bytes
    limit_files = install_tree_max_files() if max_files is None else max_files
    is_zip = archive.suffix.lower() == ".zip"

    # Pass 1: validate every member name, type, file count and declared byte size BEFORE touching target.parent.
    seen_lower: set[str] = set()
    file_count = 0
    declared_bytes = 0
    zip_plan: list[tuple[zipfile.ZipInfo, PurePosixPath | None, bool]] = []
    tar_plan: list[tuple[tarfile.TarInfo, PurePosixPath | None, bool]] = []

    if is_zip:
        try:
            with zipfile.ZipFile(archive) as bundle:
                for info in bundle.infolist():
                    mode = info.external_attr >> 16
                    ftype = stat.S_IFMT(mode)
                    is_dir = info.is_dir() or ftype == stat.S_IFDIR
                    if ftype and ftype not in (stat.S_IFREG, stat.S_IFDIR):
                        raise ProgramInstallError("broken", f"{archive.name}: link or special file refused: {info.filename}")
                    rel = _validate_tree_member_path(info.filename, archive.name, seen_lower, is_dir=is_dir)
                    if not is_dir:
                        file_count += 1
                        declared_bytes += max(info.file_size, 0)
                        if limit_files and file_count > limit_files:
                            raise ProgramInstallError(
                                "broken",
                                f"{archive.name}: exceeds file count limit ({limit_files}, install-tree-max-files)",
                            )
                        if limit_bytes and declared_bytes > limit_bytes:
                            raise ProgramInstallError(
                                "broken",
                                f"{archive.name}: exceeds unpacked size limit ({limit_bytes // 1048576 or 1} MB, install-tree-max-mb)",
                            )
                    zip_plan.append((info, rel, is_dir))
        except ProgramInstallError:
            raise
        except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError) as error:
            raise ProgramInstallError("broken", f"damaged ZIP archive {archive.name}: {error}", cause=error) from None
    else:
        try:
            import lzma
            tar_errors: tuple[type[BaseException], ...] = (tarfile.TarError, EOFError, zlib.error, lzma.LZMAError)
        except ImportError:
            if archive.name.lower().endswith((".tar.xz", ".txz", ".xz")):
                raise ProgramInstallError(
                    "broken",
                    f"this Python cannot unpack .tar.xz archives ({archive.name}: lzma module is not available)",
                ) from None
            tar_errors = (tarfile.TarError, EOFError, zlib.error)
        try:
            with tarfile.open(archive, mode="r:*") as bundle:
                for member in bundle.getmembers():
                    if member.issym() or member.islnk() or not (member.isreg() or member.isdir()):
                        raise ProgramInstallError("broken", f"{archive.name}: link or special file refused: {member.name}")
                    is_dir = member.isdir()
                    rel = _validate_tree_member_path(member.name, archive.name, seen_lower, is_dir=is_dir)
                    if not is_dir:
                        file_count += 1
                        declared_bytes += max(member.size, 0)
                        if limit_files and file_count > limit_files:
                            raise ProgramInstallError(
                                "broken",
                                f"{archive.name}: exceeds file count limit ({limit_files}, install-tree-max-files)",
                            )
                        if limit_bytes and declared_bytes > limit_bytes:
                            raise ProgramInstallError(
                                "broken",
                                f"{archive.name}: exceeds unpacked size limit ({limit_bytes // 1048576 or 1} MB, install-tree-max-mb)",
                            )
                    tar_plan.append((member, rel, is_dir))
        except ProgramInstallError:
            raise
        except tar_errors as error:
            raise ProgramInstallError("broken", f"damaged tar archive {archive.name}: {error}", cause=error) from None

    # Pass 2: stage beside target, extract with cumulative byte cap.
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        staged = Path(tempfile.mkdtemp(prefix=f".{target.name}.pdfmd-tmp-", dir=target.parent))
    except OSError as error:
        raise _os_install_error(error, f"could not create staging folder in {target.parent}") from None
    staged_root = staged.resolve()
    written_total = 0
    try:
        if is_zip:
            try:
                with zipfile.ZipFile(archive) as bundle:
                    for info, rel, is_dir in zip_plan:
                        if rel is None:
                            continue
                        dest = staged.joinpath(*rel.parts)
                        resolved = dest.resolve()
                        if resolved != staged_root and staged_root not in resolved.parents:
                            raise ProgramInstallError("broken", f"{archive.name}: {info.filename} escapes target folder")
                        if is_dir:
                            dest.mkdir(parents=True, exist_ok=True)
                            continue
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        remaining = (limit_bytes - written_total) if limit_bytes else 0
                        with bundle.open(info) as member_stream, dest.open("wb") as out:
                            written_total += _copy_bounded(member_stream, out, remaining, f"{archive.name}: {info.filename}")
                        if os.name != "nt" and ((info.external_attr >> 16) & 0o111):
                            dest.chmod(0o755)
            except ProgramInstallError:
                raise
            except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, RuntimeError) as error:
                raise ProgramInstallError("broken", f"damaged ZIP archive {archive.name}: {error}", cause=error) from None
        else:
            try:
                with tarfile.open(archive, mode="r:*") as bundle:
                    for member, rel, is_dir in tar_plan:
                        if rel is None:
                            continue
                        dest = staged.joinpath(*rel.parts)
                        resolved = dest.resolve()
                        if resolved != staged_root and staged_root not in resolved.parents:
                            raise ProgramInstallError("broken", f"{archive.name}: {member.name} escapes target folder")
                        if is_dir:
                            dest.mkdir(parents=True, exist_ok=True)
                            continue
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        member_stream = bundle.extractfile(member)
                        if member_stream is None:
                            raise ProgramInstallError("broken", f"{member.name} could not be read from {archive.name}")
                        remaining = (limit_bytes - written_total) if limit_bytes else 0
                        with member_stream, dest.open("wb") as out:
                            written_total += _copy_bounded(member_stream, out, remaining,
                                                           f"{archive.name}: {member.name}", expected_size=member.size)
                        if os.name != "nt" and (member.mode & 0o111):
                            dest.chmod(0o755)
            except ProgramInstallError:
                raise
            except tar_errors as error:
                raise ProgramInstallError("broken", f"damaged tar archive {archive.name}: {error}", cause=error) from None
        (staged / TREE_MARK).write_text("pdfmd unpacked this folder and replaces it with the next version.\n", encoding="utf-8")
    except BaseException:
        _rmtree_quiet(staged)
        raise
    if stage_only:
        return staged
    return _replace_tree(staged, target)


def _install_checked_binary(program: str, url: str, sha256: str, suffix: str, executable: str, folder: Path, *,
                            inside: str = "", on_verified=None, checksum_source: str = "GitHub",
                            fetch=None, progress=None) -> tuple[Path, str]:
    """Download, verify, extract to a staged path, probe ``--version``, then atomically replace ``folder / executable``."""
    staged: Path | None = None
    try:
        with _temp_archive(suffix) as archive:
            if fetch is not None:
                fetch(url, archive, sha256)
            elif progress is not None:
                core.download_file(url, archive, sha256, progress=progress)
            else:
                core.download_file(url, archive, sha256)
            if on_verified is not None:
                on_verified(sha256)
            else:
                print(f"SHA-256 verified ({sha256[:12]}..., as listed by {checksum_source} for this release)")
            staged = extract_executable(archive, executable, folder, inside=inside, stage_only=True)
        version_line = core.probe_executable(staged)
        target = _replace_executable(staged, folder / executable)
    except BaseException:
        _unlink_quiet(staged)
        raise
    return target, version_line


def _version_numbers(text: str) -> tuple[int, ...] | None:
    match = re.search(r"\b(\d+(?:\.\d+)+)\b", text or "")
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _version_at_least(installed: tuple[int, ...], target: tuple[int, ...]) -> bool:
    width = max(len(installed), len(target))
    return installed + (0,) * (width - len(installed)) >= target + (0,) * (width - len(target))


def _archive_suffix(name: str) -> str:
    lower = name.lower()
    for ending in (".tar.xz", ".tar.gz", ".zip"):
        if lower.endswith(ending):
            return ending
    return Path(name).suffix or ".bin"


def _install_github_program(
    program: str, repository: str, pattern: str | None, executable: str, folder: Path, hint: str, *,
    exact: bool = False, inside: str = "", label: str = "", size: str = "", pin_key: str | None = None,
    on_verified=None, installed_note: str = "", fetch=None, release: dict | None = None, progress=None,
) -> bool:
    """Shared checked-download installer for single-binary GitHub releases (Pandoc, Typst, Tectonic, D2, resvg)."""
    if pattern is None:
        print(f"No {program} release is listed for {platform.system()} {platform.machine()}; "
              f"see https://github.com/{repository}/releases", file=sys.stderr)
        return False
    checksum_source = "GitHub"
    fallback_detail: str | None = None
    try:
        asset = core.checked_asset(repository, pattern, exact=exact, release=release)
    except ProgramInstallError as error:
        if error.reason in ("no-checksum", "offline"):
            fallback_detail = error.detail
            asset = None
        else:
            _report_install_error(program, error, hint, missing_checksum=True)
            return False
        saved_error: ProgramInstallError | None = error
    else:
        saved_error = None
        if asset is None:
            fallback_detail = f"latest release does not list a file for {platform.system()} {platform.machine()} yet"
    if asset is None:
        from . import programs

        pinned = programs.pinned_asset(pin_key) if pin_key else None
        if pinned is None:
            if saved_error is not None:
                _report_install_error(program, saved_error, hint, missing_checksum=True)
            else:
                print(f"No {program} release is listed for {platform.system()} {platform.machine()}; "
                      f"see https://github.com/{repository}/releases", file=sys.stderr)
            return False
        pin_version, name, url, sha256 = pinned
        existing = folder / executable
        if existing.is_file():
            try:
                existing_line = core.probe_executable(existing)
            except ProgramInstallError:
                existing_line = ""
            installed_ver = _version_numbers(existing_line)
            pinned_ver = _version_numbers(pin_version)
            if installed_ver is not None and pinned_ver is not None and _version_at_least(installed_ver, pinned_ver):
                core.use_managed_tools()
                emit("note", "install-pinned-release",
                     f"NOTE  {program}: keeping {existing_line} in {folder} "
                     f"(pinned release is {pin_version}; {fallback_detail})")
                return True
        emit("note", "install-pinned-release",
             f"NOTE  {program}: using pinned release {pin_version} ({fallback_detail})", file=sys.stderr)
        checksum_source = f"pinned release {pin_version}"
    else:
        name, url, sha256 = asset
    if size:
        print(f"INSTALL  {label or program.lower()} ({size}): {url}")
    try:
        _, version_line = _install_checked_binary(
            program, url, sha256, _archive_suffix(name), executable, folder,
            inside=inside, on_verified=on_verified, checksum_source=checksum_source,
            fetch=fetch, progress=progress,
        )
    except ProgramInstallError as error:
        _report_install_error(program, error, hint)
        return False
    except (OSError, tarfile.TarError, zipfile.BadZipFile, ImportError) as error:
        _report_install_error(program, _os_install_error(error, str(error)), hint)
        return False
    core.use_managed_tools()
    base_name = Path(executable).stem
    shown_version = version_line if version_line.casefold().startswith(program.casefold()) else f"{program} {version_line}"
    tail = f" {installed_note}" if installed_note else ""
    print(f"Installed {shown_version} in {folder} (used when no other {base_name} is on PATH; "
          f"delete the file to remove it).{tail}")
    return True


def install_pandoc(fetch=None, release: dict | None = None, *, progress=None) -> bool:
    """Download Pandoc's release binary from jgm/pandoc into destination('pandoc'), verified by SHA-256."""
    pattern = core.pandoc_asset_pattern()
    executable = "pandoc.exe" if platform.system().lower() == "windows" else "pandoc"
    return _install_github_program(
        "Pandoc", PANDOC_REPOSITORY, pattern, executable, destination("pandoc"), pandoc_install_hint(),
        size=core.INSTALL_SIZES["pandoc"], pin_key="pandoc",
        on_verified=lambda s: emit("note", "install-pandoc-checksum",
                                   f"NOTE  SHA-256 verified ({s[:12]}..., as listed for this release)"),
        fetch=fetch, release=release, progress=progress,
    )


def install_typst(*, progress=None) -> bool:
    """Download Typst's release binary for this machine into destination('typst'), verified by SHA-256."""
    name = core.typst_asset_name()
    executable = "typst.exe" if (name or "").endswith(".zip") else "typst"
    return _install_github_program(
        "Typst", TYPST_REPOSITORY, name, executable, destination("typst"), core.system_install_hint(),
        exact=True, size=core.INSTALL_SIZES["typst"], pin_key="typst",
        on_verified=lambda s: emit("note", "install-typst-checksum",
                                   f"NOTE  SHA-256 verified ({s[:12]}..., as listed for this release)"),
        progress=progress,
    )


def install_git(assume_yes: bool = False, *, interactive: bool | None = None,
                fetch=None, release: dict | None = None, progress=None) -> bool:
    """`pdfmd --install git`: MinGit on Windows (SHA-256 verified), Apple Command Line Tools on macOS (after
    confirmation or --yes, never if already installed), package-manager command on Linux."""
    if sys.platform == "darwin":
        from pdfmd_engines.tools import macos_clt_installed
        from pdfmd_setup.userpath import confirm

        existing = core.which("git")
        if existing or macos_clt_installed():
            emit("result", None, f"OK    Git is already installed: {existing or 'Apple Command Line Tools'}")
            return True

        def declined(message: str) -> None:
            emit("note", "git-install-confirm", f"NOTE  --install git: {message}", file=sys.stderr)

        if interactive is None:
            interactive = sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("PDFMD_NO_PROMPT")
        print("INSTALL  git: Apple Command Line Tools (`xcode-select --install`)")
        if not confirm("Start Apple's Command Line Tools installer (`xcode-select --install`)? [y/N] ",
                       assume_yes, declined, input, interactive):
            return False
        try:
            done = subprocess.run(["xcode-select", "--install"])
        except OSError as error:
            print(f"Could not start xcode-select ({error}). Install git yourself: {git_install_hint()}", file=sys.stderr)
            return False
        if done.returncode == 0:
            print("Apple's installer has started in a window of its own. git is there when that has finished.")
        return done.returncode == 0

    if sys.platform != "win32":
        existing = core.which("git")
        if existing:
            emit("result", None, f"OK    Git is already installed: {existing}")
            return True
        print(f"Install Git with your system package manager: {git_install_hint()}", file=sys.stderr)
        return False

    pattern = git_asset_pattern()
    hint = git_install_hint()
    if pattern is None:
        print(f"No MinGit release is listed for {platform.system()} {platform.machine()}; {hint}", file=sys.stderr)
        return False
    target = core.tools_directory() / "git"
    try:
        with program_folder(target):
            return _install_mingit(target, pattern, hint, fetch, release, progress)
    except ProgramInstallError as error:
        _report_install_error("Git", error, hint)
        return False


def _install_mingit(target: Path, pattern: str, hint: str, fetch, release: dict | None, progress) -> bool:
    checksum_source = "GitHub"
    fallback_detail: str | None = None
    try:
        asset = core.checked_asset(GIT_REPOSITORY, pattern, release=release)
    except ProgramInstallError as error:
        if error.reason in ("no-checksum", "offline"):
            fallback_detail = error.detail
            asset = None
        else:
            _report_install_error("Git", error, hint, missing_checksum=True)
            return False
        saved_error: ProgramInstallError | None = error
    else:
        saved_error = None
        if asset is None:
            fallback_detail = f"latest release does not list a file for {platform.system()} {platform.machine()} yet"
    if asset is None:
        from . import programs

        pinned = programs.pinned_asset("git")
        if pinned is None:
            if saved_error is not None:
                _report_install_error("Git", saved_error, hint, missing_checksum=True)
            else:
                print(f"No MinGit release is listed for {platform.system()} {platform.machine()}; {hint}", file=sys.stderr)
            return False
        pin_version, name, url, sha256 = pinned
        existing_exe = target / "cmd" / "git.exe"
        if existing_exe.is_file():
            try:
                existing_line = core.probe_executable(existing_exe)
            except ProgramInstallError:
                existing_line = ""
            installed_ver = _version_numbers(existing_line.replace(".windows.", "."))      # 2.56.1.windows.2 is the release 2.56.1.2
            pinned_ver = _version_numbers(pin_version)
            if installed_ver is not None and pinned_ver is not None and _version_at_least(installed_ver, pinned_ver):
                core.use_managed_tools()
                emit("note", "install-pinned-release",
                     f"NOTE  Git: keeping {existing_line} in {target} "
                     f"(pinned release is {pin_version}; {fallback_detail})")
                return True
        emit("note", "install-pinned-release",
             f"NOTE  Git: using pinned release {pin_version} ({fallback_detail})", file=sys.stderr)
        checksum_source = f"pinned release {pin_version}"
    else:
        name, url, sha256 = asset
    print(f"INSTALL  git ({core.INSTALL_SIZES['git']}): {url}")
    staged: Path | None = None
    try:
        with _temp_archive(_archive_suffix(name)) as archive:
            if fetch is not None:
                fetch(url, archive, sha256)
            elif progress is not None:
                core.download_file(url, archive, sha256, progress=progress)
            else:
                core.download_file(url, archive, sha256)
            emit("note", "install-git-checksum",
                 f"NOTE  SHA-256 verified ({sha256[:12]}..., as listed by {checksum_source} for this release)")
            staged = extract_tree(archive, target, stage_only=True)
        staged_git = staged / "cmd" / "git.exe"
        if not staged_git.is_file():
            raise ProgramInstallError("broken", f"{name} does not contain cmd/git.exe")
        version_line = core.probe_executable(staged_git)
        _replace_tree(staged, target)
    except ProgramInstallError as error:
        _rmtree_quiet(staged)
        _report_install_error("Git", error, hint)
        return False
    except (OSError, tarfile.TarError, zipfile.BadZipFile, ImportError) as error:
        _rmtree_quiet(staged)
        _report_install_error("Git", _os_install_error(error, str(error)), hint)
        return False
    except BaseException:
        _rmtree_quiet(staged)
        raise
    core.use_managed_tools()
    print(f"Installed {version_line} in {target} (used when no other git is on PATH; "
          f"delete {target} to remove it).")
    return True


KATEX_SHA256 = "78174318fa53363e4321ac3c10b39d3598aaa73a92dc75362eb08b16f6705782"
KATEX_KEPT = ("katex.min.js", "katex.min.css", "contrib/mhchem.min.js")
NODE_DIST = "https://nodejs.org/dist"
NODE_TARGETS = {
    ("linux", "x86_64"): "linux-x64", ("linux", "aarch64"): "linux-arm64",
    ("darwin", "x86_64"): "darwin-x64", ("darwin", "aarch64"): "darwin-arm64",
    ("windows", "x86_64"): "win-x64", ("windows", "aarch64"): "win-arm64",
}


def node_install_hint() -> str:
    if sys.platform == "darwin":
        return "brew install node"
    if sys.platform == "win32":
        return "winget install OpenJS.NodeJS.LTS"
    return "sudo apt install nodejs (or your package manager)"


def node_asset_name(version: str, system: str | None = None, machine: str | None = None) -> str | None:
    """The file name of node's release archive for this machine (`node-v24.21.0-darwin-arm64.tar.xz`), or None."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    target = NODE_TARGETS.get((system, machine))
    if target is None:
        return None
    return f"node-{version}-{target}.zip" if system == "windows" else f"node-{version}-{target}.tar.xz"


def install_node() -> bool:
    """node's newest long-term-support release for this machine into tools_directory(), checked against the SHA-256
    nodejs.org lists for it."""
    import urllib.request  # here, not at the top: only this needs it (start-up time, v3.32.55)
    from http.client import HTTPException
    headers = {"User-Agent": f"pdfmd/{core.PDFMD_VERSION}"}
    try:
        with core.open_url(urllib.request.Request(f"{NODE_DIST}/index.json", headers=headers), 30) as response:
            index = json.load(response)
            if not isinstance(index, list):
                raise ValueError("node's release list was not a JSON array")
            version = next(str(item["version"]) for item in index if isinstance(item, dict) and item.get("lts"))
        name = node_asset_name(version)
        if name is None:
            print(f"No node release is listed for {platform.system()} {platform.machine()}. Install node yourself: "
                  f"{node_install_hint()}", file=sys.stderr)
            return False
        with core.open_url(urllib.request.Request(f"{NODE_DIST}/{version}/SHASUMS256.txt", headers=headers), 30) as response:
            sums = response.read().decode("utf-8", "replace")
        sha256 = next((line.split()[0] for line in sums.splitlines() if line.split()[1:] == [name]), None)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, StopIteration) as error:
        _report_install_error(
            "node",
            ProgramInstallError("offline", f"could not read node's release list ({error})", cause=error),
            node_install_hint(),
            missing_checksum=True,
        )
        return False
    if not isinstance(sha256, str) or not SHA256_RE.fullmatch(sha256):
        _report_install_error(
            "node",
            ProgramInstallError("no-checksum", f"nodejs.org's SHASUMS256.txt lists no SHA-256 for {name}"),
            node_install_hint(),
            missing_checksum=True,
        )
        return False
    url = f"{NODE_DIST}/{version}/{name}"
    print(f"INSTALL  node {version} (about 30 MB download, 120 MB on disk): {url}")
    executable = "node.exe" if name.endswith(".zip") else "node"
    suffix = ".zip" if name.endswith(".zip") else ".tar.xz"
    try:
        _, version_line = _install_checked_binary(
            "node", url, sha256, suffix, executable, core.tools_directory(),
            inside="" if executable == "node.exe" else "bin",
            on_verified=lambda s: emit("note", "node-checksum",
                                       f"NOTE  SHA-256 verified ({s[:12]}..., as listed by nodejs.org for this release)"),
            checksum_source="nodejs.org",
        )
    except ProgramInstallError as error:
        _report_install_error("node", error, node_install_hint())
        return False
    except (OSError, tarfile.TarError, zipfile.BadZipFile, ImportError) as error:
        _report_install_error("node", _os_install_error(error, str(error)), node_install_hint())
        return False
    core.use_managed_tools()
    print(f"Installed node {version_line} in {core.tools_directory()} (used when no other node is on PATH; delete "
          "the file to remove it).")
    return True


def unpack_katex(archive: Path, target: Path) -> None:
    """KaTeX's npm package into ``target``: KATEX_KEPT, the fonts and the licence, nothing else."""
    staging = target.with_name(target.name + ".part")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            parts = PurePosixPath(member.name).parts
            if not member.isfile() or ".." in parts or len(parts) < 2 or parts[0] != "package":
                continue
            if parts[1:] == ("LICENSE",):
                relative = parts[1:]
            elif parts[1] == "dist" and ("/".join(parts[2:]) in KATEX_KEPT
                                         or (len(parts) == 4 and parts[2] == "fonts")):
                relative = parts[2:]
            else:
                continue
            handle = bundle.extractfile(member)
            if handle is None:
                continue
            destination = staging.joinpath(*relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(handle.read())
    if not all((staging / name).is_file() for name in KATEX_KEPT[:2]) or not list((staging / "fonts").glob("*.woff2")):
        shutil.rmtree(staging, ignore_errors=True)
        raise OSError(f"{archive.name} does not have KaTeX's script, stylesheet and fonts")
    if target.exists():
        shutil.rmtree(target)
    staging.replace(target)


def katex_works(node: str, folder: Path) -> str | None:
    """None when node typesets a formula with the KaTeX in ``folder`` through pdfmd_lua/katex.cjs, else why not."""
    try:
        import pdfmd_lua
    except ImportError:
        return "pdfmd_lua, the folder of pdfmd's filters, is not installed beside pdfmd.py"
    script = pdfmd_lua.FILTERS / "katex.cjs"
    request = json.dumps({"dir": str(folder), "items": [{"tex": "x^2", "display": False}]})
    try:
        ran = subprocess.run([node, str(script)], input=request, capture_output=True, text=True, encoding="utf-8",
                             timeout=60)
        answer = json.loads(ran.stdout)[0] if ran.returncode == 0 else {"error": ran.stderr.strip()[-300:]}
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as error:
        return str(error)
    return None if "katex" in str(answer.get("html", "")) else str(answer.get("error") or answer)


def install_katex() -> bool:
    """`pdfmd --install math:katex`: KaTeX's files, and node when there is none, so that WeasyPrint typesets math."""
    target = destination("katex") / core.KATEX_VERSION
    print(f"INSTALL  KaTeX {core.KATEX_VERSION} (about 1.5 MB): {core.KATEX_PACKAGE}")
    try:
        with NamedTemporaryFile(suffix=".tgz", delete=False) as temporary:
            archive = Path(temporary.name)
        try:
            core.download_file(core.KATEX_PACKAGE, archive, KATEX_SHA256)
            unpack_katex(archive, target)
        finally:
            archive.unlink(missing_ok=True)
    except (OSError, tarfile.TarError) as error:
        print(f"Could not install KaTeX ({error}).", file=sys.stderr)
        return False
    print(f"SHA-256 verified ({KATEX_SHA256[:12]}..., pinned in pdfmd for KaTeX {core.KATEX_VERSION})")
    node = core.which("node")
    if node is None:
        emit("note", "katex-node", f"NOTE  KaTeX runs with node, which is not on PATH: pdfmd fetches node's own release (a package manager "
              f"would do too: {node_install_hint()})")
        if not install_node():
            return False
        node = core.which("node")
        if node is None:
            return False
    problem = katex_works(node, target)
    if problem:
        print(f"KaTeX was installed in {target} but node ({node}) could not typeset with it: {problem}",
              file=sys.stderr)
        return False
    print(f"Installed KaTeX {core.KATEX_VERSION} in {target} (delete the folder to remove it): a PDF made by WeasyPrint "
          f"now typesets its math, with node {node}.")
    return True


MATHJAX_REGISTRY = "https://registry.npmjs.org/@mathjax"
MATHJAX_SOURCE_SHA256 = "4611bed26b338dfc4b5757b8ed2d7ba82a85bcbd05d2729fb3465fba17b8896c"
MATHJAX_FONT_SIZES = {"stix2": "4.8 MB"}
MATHJAX_BUNDLE_KEPT = ("node-main.cjs", "node-main.js", "node-main.mjs", "node-main-setup.cjs", "package.json", "core.js",
                       "loader.js", "startup.js", "require.mjs", "output/chtml.js")
MATHJAX_BUNDLE_FOLDERS = ("input/tex", "adaptors")
MATHJAX_BUNDLE_INPUT = ("input/tex.js", "input/tex-base.js")


def mathjax_package_url(package: str) -> str:
    return f"{MATHJAX_REGISTRY}/{package}/-/{package}-{core.MATHJAX_VERSION}.tgz"


def unpack_npm(archive: Path, target: Path, keep) -> int:
    """The files of an npm package (``package/...`` in the archive) that ``keep(parts)`` accepts, into ``target``; how many."""
    count = 0
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            parts = PurePosixPath(member.name).parts
            if not member.isfile() or ".." in parts or len(parts) < 2 or parts[0] != "package" or not keep(parts[1:]):
                continue
            handle = bundle.extractfile(member)
            if handle is None:
                continue
            destination = target.joinpath(*parts[1:])
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(handle.read())
            count += 1
    return count


def mathjax_keeps_source(parts: tuple[str, ...]) -> bool:
    """MathJax's own package: the TeX input, the CHTML output and what loads them (the bundle), not the sources, the
    other outputs, the accessibility and speech code (5 MB), nor the other input languages."""
    relative = "/".join(parts)
    if relative in ("package.json", "LICENSE"):
        return True
    if parts[0] != "bundle":
        return False
    inside = "/".join(parts[1:])
    return (inside in MATHJAX_BUNDLE_KEPT or inside in MATHJAX_BUNDLE_INPUT
            or any(inside.startswith(folder + "/") for folder in MATHJAX_BUNDLE_FOLDERS))


def mathjax_keeps_font(parts: tuple[str, ...]) -> bool:
    """A math font package: its CHTML script and fonts (woff2 and the ranges loaded on demand), its licence."""
    return parts[0] in ("package.json", "chtml.js") or parts[0].startswith("LICENSE") or (parts[0] == "chtml" and len(parts) > 1)


def install_mathjax_files(target: Path, fonts: tuple[str, ...], fetch=None) -> None:
    """MathJax's package and each font's into ``target``/node_modules/@mathjax, each archive checked against its pinned
    SHA-256 (``fetch(url, path, sha256)`` is download_file unless a test gives another)."""
    fetch = fetch or core.download_file
    modules = target / "node_modules" / "@mathjax"
    staging = target.with_name(target.name + ".part")
    shutil.rmtree(staging, ignore_errors=True)
    wanted = [("src", mathjax_package_url("src"), MATHJAX_SOURCE_SHA256, mathjax_keeps_source)]
    wanted += [(core.mathjax_font_package(font), mathjax_package_url(core.mathjax_font_package(font)), core.MATHJAX_FONT_SHA256[font],
                mathjax_keeps_font) for font in fonts]
    for name, url, sha256, keep in wanted:
        if name != "src" and (modules / name / "chtml.js").is_file():
            continue                                  # a font an earlier install put here
        with NamedTemporaryFile(suffix=".tgz", delete=False) as temporary:
            archive = Path(temporary.name)
        try:
            fetch(url, archive, sha256)
            if unpack_npm(archive, staging / "node_modules" / "@mathjax" / name, keep) == 0:
                raise OSError(f"{name} has none of the files pdfmd needs")
        finally:
            archive.unlink(missing_ok=True)
    # an earlier install's other fonts stay: move the new ones in
    for folder in (staging / "node_modules" / "@mathjax").iterdir():
        destination = modules / folder.name
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        folder.replace(destination)
    shutil.rmtree(staging, ignore_errors=True)


def mathjax_works(node: str, folder: Path, font: str) -> str | None:
    """None when node typesets a formula with the MathJax in ``folder`` through pdfmd_lua/mathjax.cjs, else why not."""
    try:
        import pdfmd_lua
    except ImportError:
        return "pdfmd_lua, the folder of pdfmd's filters, is not installed beside pdfmd.py"
    request = json.dumps({"dir": str(folder), "font": font, "items": [{"tex": "\\hat{x}^2", "display": False}]})
    try:
        ran = subprocess.run([node, str(pdfmd_lua.FILTERS / "mathjax.cjs")], input=request, capture_output=True, text=True,
                             encoding="utf-8", timeout=120)
        answer = json.loads(ran.stdout)["answers"][0] if ran.returncode == 0 else {"error": ran.stderr.strip()[-300:]}
    except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired) as error:
        return str(error)
    return None if "mjx-container" in str(answer.get("html", "")) else str(answer.get("error") or answer)


def ensure_node(what: str) -> str | None:
    """node's path: the one on PATH, else pdfmd fetches node's own release (as for Typst); None when neither works."""
    node = core.which("node")
    if node is None:
        emit("note", "mathjax-node", f"NOTE  {what} runs with node, which is not on PATH: pdfmd fetches node's own release (a package manager "
              f"would do too: {node_install_hint()})")
        if not install_node():
            return None
        node = core.which("node")
    return node


def install_mathjax() -> bool:
    """`pdfmd --install math:mathjax`: MathJax's files and the STIX Two math font, and node when there is none, so that
    WeasyPrint's PDFs have their math typeset by MathJax."""
    fonts = (core.MATHJAX_DEFAULT_FONT,)
    target = destination("mathjax") / core.MATHJAX_VERSION
    size = ", ".join(f"{name} {MATHJAX_FONT_SIZES[name]}" for name in fonts)
    print(f"INSTALL  MathJax {core.MATHJAX_VERSION} and the math fonts {', '.join(fonts)} (downloads: 7.5 MB and {size}; "
          f"about 1 MB on disk for MathJax and 1 MB per font): {MATHJAX_REGISTRY}")
    try:
        install_mathjax_files(target, fonts)
    except (OSError, tarfile.TarError) as error:
        print(f"Could not install MathJax ({error}).", file=sys.stderr)
        return False
    print("SHA-256 verified (pinned in pdfmd for MathJax " + core.MATHJAX_VERSION + ")")
    node = ensure_node("MathJax")
    if node is None:
        return False
    problem = mathjax_works(node, target, fonts[0])
    if problem:
        print(f"MathJax was installed in {target} but node ({node}) could not typeset with it: {problem}", file=sys.stderr)
        return False
    print(f"Installed MathJax {core.MATHJAX_VERSION} in {target} (delete the folder to remove it): a PDF made by WeasyPrint "
          f"now has its math typeset by MathJax (KaTeX, when installed, takes what MathJax cannot read), with node {node}.")
    return True


# -- Diagram tools: D2 and Graphviz (v3.28.32) --------------------------------------------------------------------------
# A ```d2 or ```dot block is drawn by the tool that reads it (pdfmd_lua/diagram.lua). `pdfmd --install diagram:d2` puts
# D2's own release binary in pdfmd's tools folder, as for Typst (GitHub lists a SHA-256 for every asset). Graphviz has no
# download of its own for macOS or Linux, so `pdfmd --install diagram:dot` fetches @hpcc-js/wasm-graphviz (Graphviz built
# to WebAssembly, one 2 MB script, the SHA-256 below) and writes `dot`, `neato`, ... launchers that run it with node
# (pdfmd_lua/graphviz.cjs); node comes the way it does for KaTeX. It writes SVG only: for a PDF or a PNG diagram.lua
# converts that SVG, as for D2, using the shared SVG converter chain. The tools folder is last on PATH, so a Graphviz or D2
# you installed yourself is the one that runs.
D2_REPOSITORY = "terrastruct/d2"
D2_TARGETS = {
    ("linux", "x86_64"): "linux-amd64", ("linux", "aarch64"): "linux-arm64",
    ("darwin", "x86_64"): "macos-amd64", ("darwin", "aarch64"): "macos-arm64",
    ("windows", "x86_64"): "windows-amd64", ("windows", "aarch64"): "windows-arm64",
}
GRAPHVIZ_VERSION = "1.29.2"
GRAPHVIZ_SHA256 = "fbabf5f7a085f37009477d3585b2da1e4960f99dda54004e69c20553c8d172df"
GRAPHVIZ_PACKAGE = f"https://registry.npmjs.org/@hpcc-js/wasm-graphviz/-/wasm-graphviz-{GRAPHVIZ_VERSION}.tgz"
GRAPHVIZ_COMMANDS = ("dot", "neato", "fdp", "sfdp", "circo", "twopi", "osage", "patchwork")
DIAGRAM_INSTALLS = ("d2", "dot", "resvg")


def d2_asset_name(tag: str, system: str | None = None, machine: str | None = None) -> str | None:
    """The file name of D2's release archive for this machine at release ``tag`` (v0.9.0), or None."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    target = D2_TARGETS.get((system, machine))
    return f"d2-{tag}-{target}.tar.gz" if target else None


def d2_asset_pattern(system: str | None = None, machine: str | None = None) -> str | None:
    """The regular expression of D2's release archive for this machine, or None."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    target = D2_TARGETS.get((system, machine))
    return r"d2-[^/]+-" + re.escape(target) + r"\.tar\.gz" if target else None


def install_d2() -> bool:
    """`pdfmd --install diagram:d2`: D2's release binary for this machine into destination('diagram'), verified by SHA-256."""
    executable = "d2.exe" if platform.system().lower() == "windows" else "d2"
    return _install_github_program(
        "D2", D2_REPOSITORY, d2_asset_pattern(), executable, destination("diagram"), "https://d2lang.com/tour/install",
        inside="bin", label="D2", size="about 17 MB download",
        on_verified=lambda s: emit("note", "install-d2-checksum",
                                   f"NOTE  SHA-256 verified ({s[:12]}..., as listed by GitHub for this release)"),
        installed_note="A PDF or Word diagram is converted from D2's SVG by the shared SVG chain (including Typst and resvg).",
    )


def unpack_graphviz(archive: Path, target: Path) -> None:
    """wasm-graphviz's npm package into ``target``: dist/index.js, package.json and the licence, nothing else."""
    staging = target.with_name(target.name + ".part")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            parts = PurePosixPath(member.name).parts
            if not member.isfile() or ".." in parts or len(parts) < 2 or parts[0] != "package":
                continue
            if parts[1:] not in (("LICENSE",), ("package.json",), ("dist", "index.js")):
                continue
            handle = bundle.extractfile(member)
            if handle is None:
                continue
            destination = staging.joinpath(*parts[1:])
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(handle.read())
    if not (staging / "dist" / "index.js").is_file():
        shutil.rmtree(staging, ignore_errors=True)
        raise OSError(f"{archive.name} does not have wasm-graphviz's script")
    if target.exists():
        shutil.rmtree(target)
    staging.replace(target)


def write_graphviz_launchers(folder: Path, script: Path, destination: Path) -> list[Path]:
    """`dot`, `neato`, ... in ``destination``, each running pdfmd_lua/graphviz.cjs (copied to ``folder``) with node:
    the node beside the launcher (pdfmd's own), else the one on PATH."""
    made = []
    destination.mkdir(parents=True, exist_ok=True)
    runner = folder / "graphviz.cjs"
    shutil.copyfile(script, runner)
    for name in GRAPHVIZ_COMMANDS:
        if sys.platform == "win32":
            path = destination / f"{name}.cmd"
            path.write_text(f'@echo off\r\nset "NODE=node"\r\nif exist "%~dp0node.exe" set "NODE=%~dp0node.exe"\r\n'
                            f'"%NODE%" "{runner}" --lib "{folder}" --engine {name} %*\r\n', encoding="utf-8")
        else:
            path = destination / name
            path.write_text('#!/bin/sh\n# written by pdfmd --install diagram:dot (Graphviz as WebAssembly, run by node)\n'
                            'here=$(cd "$(dirname "$0")" && pwd)\nnode="$here/node"\n[ -x "$node" ] || node=node\n'
                            f'exec "$node" "{runner}" --lib "{folder}" --engine {name} "$@"\n', encoding="utf-8")
            path.chmod(0o755)
        made.append(path)
    return made


def install_graphviz() -> bool:
    """`pdfmd --install diagram:dot`: Graphviz as WebAssembly, run by node (fetched when there is none)."""
    try:
        import pdfmd_lua
    except ImportError:
        emit("error", "graphviz-package", "ERROR  --install diagram:dot needs the pdfmd_lua package (a full install of pdfmd-cli).", file=sys.stderr)
        return False
    target = destination("graphviz") / GRAPHVIZ_VERSION
    print(f"INSTALL  Graphviz {GRAPHVIZ_VERSION} as WebAssembly (about 2 MB): {GRAPHVIZ_PACKAGE}")
    try:
        with NamedTemporaryFile(suffix=".tgz", delete=False) as temporary:
            archive = Path(temporary.name)
        try:
            core.download_file(GRAPHVIZ_PACKAGE, archive, GRAPHVIZ_SHA256)
            unpack_graphviz(archive, target)
        finally:
            archive.unlink(missing_ok=True)
        launchers = write_graphviz_launchers(target, pdfmd_lua.FILTERS / "graphviz.cjs", destination('diagram'))
    except (OSError, tarfile.TarError) as error:
        print(f"Could not install Graphviz ({error}). Install it yourself: brew install graphviz | apt install graphviz",
              file=sys.stderr)
        return False
    print(f"SHA-256 verified ({GRAPHVIZ_SHA256[:12]}..., pinned in pdfmd for wasm-graphviz {GRAPHVIZ_VERSION})")
    if core.which("node") is None:
        emit("note", "graphviz-node", f"NOTE  Graphviz runs with node, which is not on PATH: pdfmd fetches node's own release (a package manager "
              f"would do too: {node_install_hint()})")
        if not install_node():
            return False
    core.use_managed_tools()
    try:
        ran = subprocess.run([str(launchers[0]), "-Tsvg"], input="digraph { a -> b }", capture_output=True, encoding="utf-8", errors="replace",
                             timeout=60, env={**os.environ, "PATH": os.pathsep.join(
                                 [str(destination('diagram')), os.environ.get("PATH", "")])})
    except (OSError, subprocess.TimeoutExpired) as error:
        ran = None
        problem = str(error)
    else:
        problem = ran.stderr.strip()[-300:]
    if ran is None or ran.returncode != 0 or "<svg" not in ran.stdout:
        print(f"Graphviz was installed in {target} but did not draw a graph here: {problem}", file=sys.stderr)
        return False
    print(f"Installed Graphviz {GRAPHVIZ_VERSION} in {target}: `dot`, `neato` and the other layout commands are in "
          f"{destination('diagram')} (used when no other is on PATH; delete them and the folder to remove). They write SVG; a "
          "PDF or Word diagram is converted from it by the shared SVG chain (including Typst and resvg).")
    return True


RESVG_REPOSITORY = "linebender/resvg"


def resvg_asset_pattern(system: str | None = None, machine: str | None = None) -> str | None:
    """Match the resvg release archive for this OS and architecture (never a source archive)."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    # resvg's own release names (v0.50.0, 2026-11): resvg-macos-aarch64.zip, resvg-linux-x86_64.tar.gz,
    # resvg-win-x86_64.zip; the source archive (resvg-0.50.0.tar.xz) and usvg's archives never match.
    names = {"darwin": "macos", "linux": "linux", "windows": "win"}
    if system not in names or machine not in ("aarch64", "x86_64"):
        return None
    return "resvg-" + names[system] + "-" + machine + (r"\.tar\.gz" if system == "linux" else r"\.zip")


def install_resvg() -> bool:
    """Fetch only GitHub's SHA-256 checked resvg executable into destination('diagram')."""
    executable = "resvg.exe" if platform.system().lower() == "windows" else "resvg"
    return _install_github_program(
        "resvg", RESVG_REPOSITORY, resvg_asset_pattern(), executable, destination("diagram"),
        f"https://github.com/{RESVG_REPOSITORY}/releases",
        installed_note="Converts SVG to PNG without Homebrew.",
    )


def install_diagram(which_one: str = "") -> bool:
    """`--install diagram` (D2, Graphviz, resvg), or one named tool."""
    if not which_one:
        from .catalogue import table
        lines = table().splitlines()
        print("Diagram tools (nothing installed):")
        print("\n".join(line for line in lines if line.startswith("Kind |") or line.startswith("diagram:")))
        print("Install all: pdfmd --install diagram:all")
        return True
    wanted = list(DIAGRAM_INSTALLS) if which_one == "all" else [which_one]
    done = True
    for name in wanted:
        done = {"d2": install_d2, "dot": install_graphviz, "resvg": install_resvg}[name]() and done
    return done


# -- Calibre (v3.29.3): `pdfmd --install calibre` ------------------------------------------------------------------------
# Calibre (GPLv3) is a program pdfmd runs, never one it contains; it is fetched on request only. Nothing is installed
# without being asked, and a download is refused unless GitHub lists its SHA-256. macOS: the release's disk image is
# mounted read-only and calibre.app copied into ~/Applications (where resolve_calibre looks). Linux: the release's .txz is
# unpacked into data_root()/calibre/<version> (no root, no desktop files). Windows: winget (the installer wants admin
# rights, which pdfmd does not take). The package manager is offered first (brew, winget) in a terminal.
CALIBRE_REPOSITORY = "kovidgoyal/calibre"


def calibre_asset_pattern(system: str | None = None, machine: str | None = None) -> str | None:
    """The regular expression of Calibre's release file for this machine (`calibre-9.16.0.dmg`), or None."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    if system == "darwin":
        return r"calibre-[\d.]+\.dmg"
    if system == "linux" and machine in ("x86_64", "aarch64"):
        return r"calibre-[\d.]+-" + ("arm64" if machine == "aarch64" else "x86_64") + r"\.txz"
    return None


def calibre_package_manager() -> list[str] | None:
    """The command of the system's package manager that installs Calibre and needs no administrator password, or None."""
    if sys.platform == "darwin" and core.which("brew"):
        return ["brew", "install", "--cask", "calibre"]
    if sys.platform == "win32" and core.which("winget"):
        return ["winget", "install", "--id", "calibre.calibre", "-e"]
    return None


def calibre_install_hint() -> str:
    if sys.platform == "darwin":
        return "brew install --cask calibre"
    if sys.platform == "win32":
        return "winget install --id calibre.calibre -e"
    return "sudo apt install calibre (or your package manager), or calibre-ebook.com/download_linux"


def safe_unpack_tar(archive: Path, target: Path) -> None:
    """Unpack a .tar.xz into `target`, refusing a member that would land outside it (absolute, `..`, a link out)."""
    root = target.resolve()
    with tarfile.open(archive) as bundle:
        for member in bundle.getmembers():
            destination = (root / member.name).resolve()
            if destination != root and root not in destination.parents:
                raise OSError(f"{archive.name}: {member.name} would be written outside the folder")
            if member.issym() or member.islnk():
                link = (destination.parent / member.linkname).resolve() if member.issym() else (root / member.linkname).resolve()
                if link != root and root not in link.parents:
                    raise OSError(f"{archive.name}: {member.name} links outside the folder")
        target.mkdir(parents=True, exist_ok=True)
        bundle.extractall(target)


def detach_disk_image(mount: str | Path, attempts: int = 4, pause: float = 1.0) -> bool:
    """`hdiutil detach` by device or mount point, tried `attempts` times with a pause between (macOS answers "resource busy" for a
    moment after a copy, e.g. while Spotlight looks at the volume), then once with -force. True when it is detached."""
    for attempt in range(attempts):
        if attempt:
            time.sleep(pause)
        if subprocess.run(["hdiutil", "detach", str(mount)], capture_output=True).returncode == 0:
            return True
    return subprocess.run(["hdiutil", "detach", "-force", str(mount)], capture_output=True).returncode == 0


def _disk_image_device(output: bytes) -> str | None:
    """Read the first whole-disk device from hdiutil's attach plist."""
    import plistlib
    from xml.parsers.expat import ExpatError

    try:
        info = plistlib.loads(output)
    except (plistlib.InvalidFileException, ValueError, ExpatError):
        return None
    entities = info.get("system-entities") if isinstance(info, dict) else None
    if isinstance(entities, list):
        for entity in entities:
            device = entity.get("dev-entry") if isinstance(entity, dict) else None
            if isinstance(device, str) and re.fullmatch(r"/dev/disk[0-9]+", device):
                return device
    return None


def install_calibre_dmg(image: Path, applications: Path) -> Path:
    """Mount Calibre's disk image read-only and copy calibre.app into `applications` (replacing a copy there);
    returns the app's ebook-convert."""
    mount = Path(mkdtemp(prefix="pdfmd-calibre-dmg-"))
    attached_to: str | Path | None = None
    try:
        done = subprocess.run(["hdiutil", "attach", "-plist", "-nobrowse", "-readonly", "-noverify",
                               "-mountpoint", str(mount), str(image)], capture_output=True)
        if done.returncode != 0:
            reason = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
            raise OSError("hdiutil could not open the disk image: " + (reason or ["?"])[-1])
        # Keep the mount-point cleanup if attach succeeded without a usable device entry.
        attached_to = _disk_image_device(done.stdout) or mount
        app = mount / "calibre.app"
        if not app.is_dir():
            raise OSError("calibre.app is not in the disk image")
        applications.mkdir(parents=True, exist_ok=True)
        destination = applications / "calibre.app"
        if destination.exists():
            shutil.rmtree(destination)
        copied = subprocess.run(["ditto", str(app), str(destination)], capture_output=True, encoding="utf-8", errors="replace")
        if copied.returncode != 0:
            raise OSError("ditto could not copy calibre.app: " + (copied.stderr.strip().splitlines() or ["?"])[-1])
    finally:
        if attached_to is not None:
            detached = False
            with contextlib.suppress(OSError):
                detached = detach_disk_image(attached_to)
            if not detached:
                emit("warning", "calibre-detach", f"WARN  Calibre: could not detach {attached_to}. Run hdiutil detach -force "
                      f"{shlex.quote(str(attached_to))}", file=sys.stderr)
        # If the volume is still mounted, leave its contents alone.
        with contextlib.suppress(OSError):
            mount.rmdir()
    return destination / "Contents" / "MacOS" / "ebook-convert"


def install_calibre(fetch=None, release: dict | None = None, applications: Path | None = None,
                    interactive: bool | None = None, find=None) -> bool:
    """`pdfmd --install calibre`. `fetch(url, destination, sha256)`, `release` (GitHub's JSON), `applications` (macOS),
    `interactive` and `find` (what says Calibre is there) are for the tests."""
    present = (find or core.resolve_calibre)()
    if present:
        emit("result", None, f"OK    Calibre is already installed: {present}")
        return True
    if interactive is None:
        interactive = sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("PDFMD_NO_PROMPT")
    manager = core.calibre_package_manager()
    if manager:
        command_text = " ".join(manager)
        answer = "y"
        if interactive:
            try:
                answer = input(f"Install Calibre with `{command_text}`? [Y/n/d = download it myself] ").strip().casefold()
            except (EOFError, KeyboardInterrupt):
                print()
                return False
        if answer in ("", "y", "yes"):
            print(f"INSTALL  Calibre: package manager: {command_text}")
            try:
                ran = subprocess.run(manager).returncode == 0
            except OSError as error:
                print(f"Could not run {manager[0]} ({error}).", file=sys.stderr)
                ran = False
            if ran:
                found = core.resolve_calibre()
                if found:
                    print(f"Installed Calibre: {found}")
                    return True
            print(f"{command_text} did not give a Calibre pdfmd can find.", file=sys.stderr)
            return False
        if answer not in ("d", "download"):
            return False
    if sys.platform == "win32" or calibre_asset_pattern() is None:
        print(f"pdfmd does not unpack Calibre on this system ({platform.system()} {platform.machine()}): "
              f"{calibre_install_hint()}", file=sys.stderr)
        return False
    from .destinations import prepare
    if not prepare("calibre"):
        return False
    print("INSTALL  Calibre: GitHub download (SHA-256 checked)")
    pattern = calibre_asset_pattern()
    try:
        asset = core.checked_asset(CALIBRE_REPOSITORY, pattern, release=release)
    except ProgramInstallError as error:
        _report_install_error("Calibre", error, calibre_install_hint(), missing_checksum=True)
        return False
    if asset is None:
        _report_install_error(
            "Calibre",
            ProgramInstallError("no-checksum", "GitHub lists no Calibre download for this machine with a SHA-256"),
            calibre_install_hint(),
            missing_checksum=True,
        )
        return False
    name, url, sha256 = asset
    version = re.search(r"calibre-([\d.]+?)(?:-|\.dmg|\.txz)", name)
    version_text = version.group(1) if version else "latest"
    print(f"INSTALL  Calibre {version_text} ({core.INSTALL_SIZES['calibre']}): {url}")
    fetch = fetch or core.download_file
    with NamedTemporaryFile(suffix=Path(name).suffix, delete=False) as temporary:
        archive = Path(temporary.name)
    try:
        fetch(url, archive, sha256)
        print(f"SHA-256 verified ({sha256[:12]}..., as listed by GitHub for this release)")
        if sys.platform == "darwin":
            target = install_calibre_dmg(archive, applications or destination("calibre-app"))
        else:
            folder = destination("calibre") / version_text
            if folder.exists():
                shutil.rmtree(folder)
            safe_unpack_tar(archive, folder)
            target = folder / "ebook-convert"
    except (OSError, tarfile.TarError) as error:
        print(f"Could not install Calibre ({error}). Install it yourself: {calibre_install_hint()}", file=sys.stderr)
        return False
    finally:
        archive.unlink(missing_ok=True)
    environment = dict(os.environ)
    if sys.platform != "win32":
        environment.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        ran = subprocess.run([str(target), "--version"], capture_output=True, encoding="utf-8", errors="replace", timeout=120, env=environment)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"Calibre was unpacked to {target} but does not run here: {error}", file=sys.stderr)
        return False
    if ran.returncode != 0:
        print(f"Calibre was unpacked to {target} but does not run here: {ran.stderr.strip()[-300:]}", file=sys.stderr)
        return False
    print(f"Installed {ran.stdout.strip().splitlines()[0] if ran.stdout.strip() else 'Calibre'} at {target} "
          f"(pdfmd finds it there; delete {'calibre.app' if sys.platform == 'darwin' else 'the folder'} to remove it).")
    return True


# -- Tectonic: the other core (v3.29.7) -----------------------------------------------------------------------------------
# `pdfmd --install full` is Pandoc and Typst. `pdfmd --install core:tex` (also `cortex`) is Pandoc and Tectonic, the
# self-contained LaTeX engine (one binary; it fetches the TeX files a document needs, once, from the network): the release
# file for the machine, checked against the SHA-256 GitHub lists, its `tectonic` placed in pdfmd's tools folder.
TECTONIC_REPOSITORY = "tectonic-typesetting/tectonic"
TECTONIC_TARGETS = {
    ("linux", "x86_64"): "x86_64-unknown-linux-musl", ("linux", "aarch64"): "aarch64-unknown-linux-musl",
    ("darwin", "x86_64"): "x86_64-apple-darwin", ("darwin", "aarch64"): "aarch64-apple-darwin",
    ("windows", "x86_64"): "x86_64-pc-windows-msvc",
}


def tectonic_asset_pattern(system: str | None = None, machine: str | None = None) -> str | None:
    """The regular expression of Tectonic's release file for this machine (`tectonic-0.17.0-aarch64-apple-darwin.tar.gz`)."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    target = TECTONIC_TARGETS.get((system, machine))
    if target is None:
        return None
    return r"tectonic-[\d.]+-" + re.escape(target) + (r"\.zip" if system == "windows" else r"\.tar\.gz")


def install_tectonic(fetch=None, release: dict | None = None, *, progress=None) -> bool:
    """Download Tectonic's release binary for this machine into tools_directory(), verified by SHA-256."""
    executable = "tectonic.exe" if platform.system().lower() == "windows" else "tectonic"
    return _install_github_program(
        "Tectonic", TECTONIC_REPOSITORY, tectonic_asset_pattern(), executable, core.tools_directory(),
        "brew install tectonic | https://tectonic-typesetting.github.io",
        size="10 to 22 MB download", pin_key="tectonic",
        installed_note="It fetches the TeX files a document needs from the network the first time (about 100 MB over time), then works from its cache.",
        fetch=fetch, release=release, progress=progress,
    )


def install_kind(value: str) -> str:
    """argparse type of --install: a kind, or `fonts:NAME[,NAME...]` / `ocr:LANG[,LANG...]` / `math:katex` / `diagram:d2|dot`."""
    if value == "":
        return value
    kind = value.partition(":")[0]
    if (kind not in core.INSTALL_KINDS or (":" in value and kind not in ("fonts", "ocr", "math", "diagram", "core", "kit", "template", "csl"))
            or (kind == "core" and ":" in value and value not in ("core:tex", "core:typst"))
            or (kind == "math" and ":" in value and value not in ("math:katex", "math:mathjax"))
            or (kind == "diagram" and ":" in value and value.partition(":")[2] not in (*DIAGRAM_INSTALLS, "all"))):
        raise argparse.ArgumentTypeError(f"invalid choice: {value!r} (choose from {', '.join(core.INSTALL_KINDS)}; "
                                         "fonts takes names: fonts:arabic,cjk-sc; ocr takes languages: ocr:rus,kaz; "
                                         "math:mathjax is MathJax and math:katex is KaTeX, for math in WeasyPrint's PDFs; diagram:d2 and "
                                         "diagram:dot draw ```d2 and ```dot blocks; diagram:resvg converts SVG to PNG; core:tex (also cortex) is Pandoc, Tectonic and fonts:core, "
                                         "core (also core:typst and full) is Pandoc, Typst and fonts:core; "
                                         "kit:SOURCE installs the kits of a repository: kit:owner/repo, kit:owner/repo@v1#name, kit:apa7)")
    return value


def uninstall_kind(value: str) -> str:
    if value.partition(":")[0] not in ("fonts", "ocr", "kit") or (value.startswith("kit") and not value.partition(":")[2]):
        raise argparse.ArgumentTypeError("only fonts, OCR languages and kits that pdfmd installed can be uninstalled: "
                                         "--uninstall fonts:NAME[,NAME...], ocr:LANG[,LANG...] or kit:NAME")
    return value


KIT_SOURCES_DEFAULT = ["aliperdehan/pdfmd-kits"]       # where a bare name (`--install kit:apa7`) is looked for: `kit-sources` of the config


def kit_install_settings() -> dict:
    """The install-time settings, from `options:` of the config file (they are not per document): `kit-search-depth` (levels below
    a repository's root that are searched for kits, 3), `kit-install-max-mb` (200), `kit-install-max-files` (5000) and
    `kit-sources` (the repositories a bare kit name is looked for in, a list of `owner/repo` or URLs)."""
    options = core.config_options()

    def number(key: str, default: int) -> int:
        value = options.get(key, default)
        try:
            return max(int(value), 0)
        except (TypeError, ValueError):
            emit("warning", "install-number-invalid", f"WARN  config: {key} must be a whole number (got {value!r}); using {default}", file=sys.stderr)
            return default

    sources = options.get("kit-sources", KIT_SOURCES_DEFAULT)
    sources = [str(item) for item in sources] if isinstance(sources, (list, tuple)) else [str(sources)]
    return {"depth": number("kit-search-depth", 3), "max_bytes": number("kit-install-max-mb", 200) * 1048576,
            "max_files": number("kit-install-max-files", 5000), "sources": sources}


def install_kits(value: str, assume_yes: bool = False) -> bool:
    """`pdfmd --install kit[:SOURCE]`: the kits of a repository (see pdfmd_kits/install.py), or the list of the installed ones."""
    from pdfmd_kits import install as kit_installer
    target = core.kits_install_directory()
    if target is None:
        emit("error", "kit-config-disabled", "ERROR  PDFMD_CONFIG switches off the user config: there is no config folder to install kits beside", file=sys.stderr)
        return False
    if not value.strip():
        print(f"Kit install folder: {target.absolute()}")
        from pdfmd_config.destinations import fallback, search
        installed = kit_installer.installed_kits(target)
        for previous in search("kits", target)[1:]:
            names = {folder.name.casefold() for folder, _ in installed}
            extra = [(folder, record) for folder, record in kit_installer.installed_kits(previous)
                     if folder.name.casefold() not in names]
            if extra:
                fallback(previous)
                installed.extend(extra)
        if not installed:
            print("No kit installed by pdfmd. Install the kits of a repository: pdfmd --install kit:owner/repo "
                  "(or kit:apa7 for a kit of the repositories in `kit-sources`)")
        for folder, record in installed:
            where = record.get("source", "?") + (f"@{record['ref']}" if record.get("ref") else "")
            commit = f" {record['commit'][:10]}" if record.get("commit") else ""
            print(f"{record.get('kit', folder.name)} {record.get('version', '')}".rstrip().ljust(24) + f"  {where}{commit}  {folder.absolute()}")
        return True
    settings = kit_install_settings()
    try:
        source = kit_installer.parse_source(value)
        attempts = [source]
        if source.kind == "name":
            import dataclasses
            attempts = [dataclasses.replace(kit_installer.parse_source(item), name=source.location) for item in settings["sources"]]
            if not attempts:
                raise kit_installer.InstallError(f"{value!r} is a kit's name, and `kit-sources` in the config names no repository: "
                                                 "pdfmd --install kit:owner/repo")
        problems: list[str] = []
        for attempt in attempts:
            try:
                done = kit_installer.install(attempt, target, depth=settings["depth"], max_bytes=settings["max_bytes"],
                                             max_files=settings["max_files"], download=core.download_archive, assume_yes=assume_yes,
                                             say=lambda text: print(text), run=subprocess.run)
            except kit_installer.InstallError as error:
                if len(attempts) == 1:
                    raise
                problems.append(f"{attempt.location}: {error}")
                continue
            for item in done:
                modes = ", ".join(item.modes)
                print(f"INSTALLED  {item.name} {item.version}".rstrip() + f"  {item.folder.absolute()}"
                      + ("  (replaced the one installed before)" if item.replaced else "") + (f"\n           modes: {modes}" if modes else ""))
                for warning in item.warnings:
                    emit("warning", "kit-install-warning", f"WARN  {warning}", file=sys.stderr)
            code = [item for item in done if item.lua]
            if code:
                emit("note", "kit-code", "NOTE  " + ", ".join(f"{item.name} ({', '.join(item.lua)})" for item in code) + " ships a Lua filter: pdfmd "
                      "runs it, and a Lua filter can run any command, so read it (pdfmd --kits NAME shows where it is) before you "
                      "use a kit from a source you do not know. Choose a kit with --kit NAME[:MODE].")
            for item in done:
                if item.runs:
                    emit("note", "kit-code", f"NOTE  {item.name} is an engine card: when you or a document name it as an engine, "
                         f"pdfmd runs this command on this machine:  {item.runs}"
                         + (f"  and `pdfmd --doctor` asks for its version with: {item.probe}" if item.probe else "")
                         + f"  Read it before you use a card from a source you do not know (pdfmd --kits {item.name} shows it again).")
            return True
        raise kit_installer.InstallError(f"no kit {value!r} in the repositories of `kit-sources`: " + "; ".join(problems))
    except kit_installer.InstallError as error:
        emit("error", "kit-install-error", f"ERROR  {error}", file=sys.stderr)
        return False


def install_fonts(names: str) -> bool:
    """`pdfmd --install fonts[:NAME,NAME...]`: list the catalog, or fetch fonts into
    pdfmd's own folder (see pdfmd_unicode/install.py)."""
    module = core.unicode_module()
    if module is None:
        print("The fonts installer is part of the pdfmd_unicode package, which is not installed beside "
              "this file (pip install pdfmd-cli).", file=sys.stderr)
        return False
    from pdfmd_unicode import install as installer
    if not names.strip():
        from pdfmd_config.destinations import installed_names
        folder = core.fonts_directory()
        if destination("emoji") != folder:
            print(f"Emoji install folder: {destination('emoji').absolute()}")
        print(installer.table(folder, have=installed_names("fonts", folder, installer.installed)))
        return True
    try:
        keys = installer.resolve(names.split(","))
    except installer.UnknownPackage as error:
        print(f"No font package or group called {error.args[0]!r}. `pdfmd --install fonts` lists them.",
              file=sys.stderr)
        return False
    from pdfmd_unicode.download import retries_setting, tls_fallback_setting
    ok = True
    for folder, packages in font_targets(keys):
        failed = installer.install(packages, folder, retries=retries_setting(core), tls_fallback=tls_fallback_setting(core))
        ok = ok and not failed
        done = [key for key in packages if key not in failed]
        if done:
            print(f"Installed {', '.join(done)} in {folder}; pdfmd uses them from now on "
                  "(delete the folder, or `pdfmd --uninstall fonts:NAME`, to remove).")
    core.reset_font_caches()
    return ok



@contextlib.contextmanager
def preserve_md2pdf_launcher():
    """pymd2pdf owns the same console-script name: keep pdfmd's installed bytes
    and mode, including Windows' exe launcher, across pip (even a failed pip).
    RECORD supplies the actual paths for venv, user and other install schemes;
    a source checkout with no installed distribution has no launcher to restore.
    """
    from importlib.metadata import PackageNotFoundError, distribution

    saved = []
    try:
        installed = distribution("pdfmd-cli")
    except PackageNotFoundError:
        installed = None
    for entry in (installed.files or []) if installed is not None else []:
        if Path(str(entry)).name in ("md2pdf", "md2pdf.exe", "md2pdf-script.py"):
            path = Path(installed.locate_file(entry))
            if path.is_file():
                saved.append((path, path.read_bytes(), path.stat().st_mode))
    try:
        yield
    finally:
        for path, content, mode in saved:
            path.write_bytes(content)
            path.chmod(mode)


def pip_command(specs, folder=None):
    target = ["--upgrade", "--target", str(folder)] if folder else []
    return [sys.executable, "-m", "pip", "install", *target, *specs]


def command_text(command):
    return subprocess.list2cmdline(command) if sys.platform == "win32" else shlex.join(command)


def install_extra(kind: str, assume_yes: bool = False) -> bool:
    """Install an optional piece: pip packages into the Python environment pdfmd runs
    from (math, emoji, pandoc), or Typst's own binary into pdfmd's tools folder."""
    if kind == "":
        from .catalogue import table
        print(table())
        return True
    from . import pdf_tools
    if kind in pdf_tools.PACKAGES:
        return pdf_tools.install(kind, assume_yes)
    from .destinations import prepare
    if kind != "calibre" and not prepare(kind):
        return False
    group, _, source = kind.partition(":")
    if kind == "eisvogel":
        from .styles import install_eisvogel
        return install_eisvogel()
    if group in ("template", "csl"):
        from .styles import install_style

        return install_style(group, source, assume_yes)
    if kind == "kit" or kind.startswith("kit:"):
        return install_kits(kind.partition(":")[2], assume_yes)
    if kind in ("full", "core", "core:typst"):
        return core.install_extra("pandoc") and core.install_extra("typst") and core.install_extra("fonts:core")
    if kind == "pandoc":
        return core.install_pandoc()
    if kind == "git":
        return core.install_git(assume_yes=assume_yes)
    if kind == "typst":
        return core.install_typst()
    if kind in ("core:tex", "cortex"):
        return core.install_extra("pandoc") and core.install_tectonic() and core.install_extra("fonts:core")
    if kind == "math:katex":
        return install_katex()
    if kind == "math:mathjax":
        return install_mathjax()
    if kind == "calibre":
        return install_calibre()
    if kind == "diagram" or kind.startswith("diagram:"):
        return install_diagram(kind.partition(":")[2])
    if kind == "ocr" or kind.startswith("ocr:"):
        return core.install_ocr_languages(kind.partition(":")[2])
    if kind == "emoji" or kind == "fonts" or kind.startswith("fonts:"):
        return install_fonts("emoji" if kind == "emoji" else kind.partition(":")[2])
    if kind == "math" and sys.version_info < (3, 11):
        print("pymd2pdf needs Python 3.11 or newer; this is "
              f"{sys.version.split()[0]}. Install pdfmd with a newer Python (pipx install pdfmd-cli).",
              file=sys.stderr)
        return False
    if kind == "batchocr":
        emit("note", "batchocr-licence", "NOTE  PyMuPDF (AGPL-3.0) is installed by batchocr as its own package; pdfmd does not bundle it")
        specs = [core.batchocr_spec()]
    else:
        specs = INSTALL_SPECS[kind]
    from pdfmd_config.destinations import python_folder, python_setting, use_python_folder
    folder = python_folder(kind) if python_setting(kind) else None
    command = pip_command(specs, folder)
    print(f"INSTALL  {kind} ({core.INSTALL_SIZES[kind]}): " + command_text(command))
    try:
        with preserve_md2pdf_launcher() if kind == "math" and folder is None else contextlib.nullcontext():
            completed = subprocess.run(command, stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
            if completed.stderr:
                print(completed.stderr, end="", file=sys.stderr)
            if folder is None and completed.returncode != 0 and "externally-managed-environment" in (completed.stderr or ""):
                # PEP 668 (Homebrew's or Debian's Python): not the system's packages, pdfmd's own folder (v3.28.26)
                folder = core.own_python_folder()
                command = pip_command(specs, folder)
                emit("note", "install-managed-python", f"NOTE  this Python is managed by the system (PEP 668); installing into pdfmd's own folder {folder.absolute()}: "
                      + command_text(command))
                folder.mkdir(parents=True, exist_ok=True)
                completed = subprocess.run(command)
            if completed.returncode == 0 and folder is not None:
                use_python_folder(folder)
                importlib.invalidate_caches()
    except OSError as error:
        if kind == "pikepdf":
            emit("error", "pdf-tool-install", f"ERROR  --install pikepdf: {error}", file=sys.stderr)
        else:
            print(f"Could not run pip ({error}).", file=sys.stderr)
        return False
    if completed.returncode != 0:
        if kind == "pikepdf":
            emit("error", "pdf-tool-install", f"ERROR  --install pikepdf: pip exited with status {completed.returncode}",
                 file=sys.stderr)
        else:
            print(f'pip failed. Install by hand: pip install "pdfmd-cli[{kind}]"', file=sys.stderr)
        return False
    if kind == "batchocr":
        importlib.invalidate_caches()
        found = core.find_batchocr()
        version = core.batchocr_version(found) if found else None
        print(f"Installed batchocr {'.'.join(map(str, version)) if version else '(not found yet)'}.")
        core.install_ocr_tools()
    if kind == "tui":
        print("Installed prompt_toolkit. `pdfmd --setup fancy` opens the full-screen setup; to make it the default, "
              "set \"This setup screen\" to fancy there.")
    return True
