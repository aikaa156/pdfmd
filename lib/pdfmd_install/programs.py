"""Single catalogue of external programs (`programs.json`) read by `--install`, `--doctor`, and Colophon."""

from __future__ import annotations

import json
import platform
import re
from functools import lru_cache
from pathlib import Path

PROGRAMS_FILE = Path(__file__).with_name("programs.json")
WAYS = ("download", "python", "installer", "system", "link")
GOALS = ("base", "pdf", "office", "chemistry", "diagrams", "excel", "figures", "scans", "ebooks", "pdftools")
START_MODES = ("ticked", "shown", "no")
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")

# Fallback size labels used only when `programs.json` has no exact download bytes recorded yet (e.g. offline build).
_FALLBACK_DOWNLOAD_MB: dict[str, tuple[int, int]] = {
    "pandoc": (30, 46),
    "git": (40, 40),
    "typst": (15, 15),
    "tectonic": (10, 22),
}


@lru_cache(maxsize=1)
def _document() -> dict:
    return json.loads(PROGRAMS_FILE.read_text(encoding="utf-8"))


def load() -> list[dict]:
    """Return every program row in catalogue order."""
    return list(_document()["programs"])


def by_id(program_id: str) -> dict | None:
    """Look up one program row by its unique ``id``."""
    return next((row for row in _document()["programs"] if row.get("id") == program_id), None)


def by_install(kind: str) -> dict | None:
    """Look up one program row by its ``--install`` kind."""
    return next((row for row in _document()["programs"] if row.get("install") == kind), None)


def system_key(system: str | None = None) -> str:
    raw = (system or platform.system()).lower()
    if raw == "darwin":
        return "mac"
    if raw == "windows":
        return "windows"
    return "linux"


def way_for(row: dict, system: str | None = None) -> str:
    override = row.get(system_key(system))
    if isinstance(override, dict) and isinstance(override.get("way"), str):
        return override["way"]
    return str(row["way"])


def download_mb_range(program_id: str) -> tuple[int, int] | None:
    """(low_mb, high_mb) across systems from `programs.json` (pin asset sizes first, then sizes.*.download)."""
    row = by_id(program_id)
    if row is None:
        return None
    byte_sizes: list[int] = []
    pin = row.get("pin")
    if isinstance(pin, dict):
        for asset in (pin.get("assets") or {}).values():
            if isinstance(asset, dict) and isinstance(asset.get("size"), int) and asset["size"] > 0:
                byte_sizes.append(asset["size"])
    if not byte_sizes:
        for entry in (row.get("sizes") or {}).values():
            if isinstance(entry, dict) and isinstance(entry.get("download"), int) and entry["download"] > 0:
                byte_sizes.append(entry["download"])
    if byte_sizes:
        lo = max(1, round(min(byte_sizes) / 1_000_000))
        hi = max(1, round(max(byte_sizes) / 1_000_000))
        return lo, hi
    return _FALLBACK_DOWNLOAD_MB.get(program_id)


def size_label(program_id: str) -> str:
    """Human download-size phrase for `--install`, derived from `programs.json`."""
    row = by_id(program_id)
    if row is None:
        return "varies by platform"
    if program_id in ("git", "qpdf"):
        span = download_mb_range(program_id)
        fallback = "about 40 MB" if program_id == "git" else "about 15 MB"
        win_part = (f"{span[0]} to {span[1]} MB" if span and span[0] != span[1]
                    else f"about {span[0]} MB" if span else fallback)
        return f"{win_part} download (Windows); system on macOS/Linux"
    if program_id == "dot":
        span = download_mb_range("dot") or (2, 2)
        return f"about {span[0]} MB, plus node if needed"
    if row.get("way") == "system":
        return "varies by platform"
    span = download_mb_range(program_id)
    if span is None:
        return "varies by platform"
    lo, hi = span
    return f"{lo} to {hi} MB download" if lo != hi else f"about {lo} MB download"


def pinned_asset(program: str, system: str | None = None,
                 machine: str | None = None) -> tuple[str, str, str, str] | None:
    """Return ``(version, filename, download_url, sha256)`` for a pinned program on this machine, or None."""
    row = by_id(program)
    pin = row.get("pin") if isinstance(row, dict) else None
    if not isinstance(pin, dict) or not pin.get("tag"):
        return None
    sys_name = (system or platform.system()).lower()
    mach_name = (machine or platform.machine()).lower()
    mach_name = {"amd64": "x86_64", "arm64": "aarch64"}.get(mach_name, mach_name)
    found = (pin.get("assets") or {}).get(f"{sys_name}/{mach_name}")
    if not isinstance(found, dict):
        return None
    name = found.get("file")
    sha256 = found.get("sha256")
    if not isinstance(name, str) or not name or not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
        return None
    url = f"https://github.com/{pin['repository']}/releases/download/{pin['tag']}/{name}"
    return str(pin["version"]), name, url, sha256.lower()
