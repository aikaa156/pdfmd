"""Server endpoints and background job runner for `/api/programs*` (Colophon's first window and Kits page).

Nothing here prints to stdout (stdout is `--serve`'s JSON protocol). Downloads go through `pdfmd_install.fetch_program()`,
one program at a time in `programs.json` order.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from pdfmd_base import core as pdfmd_core
from pdfmd_base import spelling
from pdfmd_base.process import run_process_tree
from pdfmd_config import destinations, global_option_layers
from pdfmd_engines import tools as engine_tools
from pdfmd_install import ProgramInstallError, TREE_MARK, _BLOCKED_WINERRORS, _NO_ROOM_ERRNOS, _NO_ROOM_WINERRORS
from pdfmd_install import _downloads_cache_dir, _program_spec, _version_at_least, _version_numbers, fetch_program, install_probe_timeout, put_there_by_pdfmd
from pdfmd_install import programs as catalogue

from .core import ApiError

PROGRAM_ROUTES = frozenset({
    ("GET", "/api/programs"),
    ("GET", "/api/programs/found"),
    ("GET", "/api/programs/queue"),
    ("POST", "/api/programs"),
    ("DELETE", "/api/programs"),
    ("PUT", "/api/programs/place"),
    ("PUT", "/api/programs/folder"),
})

_ACTIVE_STATES = frozenset({"waiting", "fetching", "unpacking", "starting"})
_PLAIN_PART_RE = re.compile(r"[A-Za-z0-9._-]+")
_FETCHABLE_ALL_SYSTEMS = frozenset({"pandoc", "typst", "tectonic"})
_HOMEBREW_PREFIXES = ("/opt/homebrew/", "/usr/local/Cellar/", "/usr/local/opt/", "/home/linuxbrew/")

_PROGRAM_PATTERNS: dict[str, re.Pattern] = {
    "pandoc": re.compile(r"\bpandoc(?:\.exe)?\s+(\d+(?:\.\d+)+)", re.I),
    "typst": re.compile(r"\btypst\s+(\d+(?:\.\d+)+)", re.I),
    "git": re.compile(r"\bgit\s+version\s+(\d+(?:\.\d+)+(?:[.\w-]*)?)", re.I),
    "tectonic": re.compile(r"\btectonic(?:\s+[^\n\d]*?)?\s+(\d+(?:\.\d+)+)", re.I),
    "tesseract": re.compile(r"\btesseract\s+v?(\d+(?:\.\d+)+)", re.I),
    "soffice": re.compile(r"\blibreoffice\s+(\d+(?:\.\d+)+)", re.I),
    "dot": re.compile(r"\bgraphviz\s+version\s+(\d+(?:\.\d+)+)", re.I),
    "mmdc": re.compile(r"\b(\d+(?:\.\d+)+)\b"),
    "poppler": re.compile(r"\b(?:pdftotext|pdftoppm|pdftocairo|poppler)\b[^\n\d]*(\d+(?:\.\d+)+)", re.I),
    "ghostscript": re.compile(r"(?:\bghostscript\s+)?(\d+\.\d+(?:\.\d+)*)", re.I),
    "mutool": re.compile(r"\bmutool\s+version\s+(\d+(?:\.\d+)+)", re.I),
    "chrome": re.compile(r"\b(?:google\s+chrome|chromium|microsoft\s+edge)\s+(\d+(?:\.\d+)+)", re.I),
    "calibre": re.compile(r"\b(?:ebook-convert|calibre)\b[^\n\d]*(\d+(?:\.\d+)+)", re.I),
    "d2": re.compile(r"\b(?:d2\s+)?v?(\d+\.\d+(?:\.\d+)*)", re.I),
    "resvg": re.compile(r"\b(?:resvg\s+)?v?(\d+\.\d+(?:\.\d+)*)", re.I),
    "node": re.compile(r"\bv(\d+\.\d+(?:\.\d+)*)\b"),
    "qpdf": re.compile(r"\bqpdf\s+version\s+(\d+(?:\.\d+)+)", re.I),
}


def _existing_ancestor(path: Path) -> Path:
    current = path
    while current != current.parent:
        try:
            if current.exists():
                break
        except OSError:
            pass
        current = current.parent
    return current


def _free_bytes(path: Path) -> int | None:
    try:
        return int(shutil.disk_usage(_existing_ancestor(path)).free)
    except OSError:
        return None


def _same_filesystem(a: Path, b: Path) -> bool:
    try:
        return os.stat(_existing_ancestor(a)).st_dev == os.stat(_existing_ancestor(b)).st_dev
    except OSError:
        return False


def _same_folder(a: Path, b: Path) -> bool:
    """The disk's answer, not the spelling's: most disks of Macs and PCs take `Project` and `project` for one folder."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _short_path(path: Path) -> str:
    try:
        rel = path.relative_to(Path.home())
    except ValueError:
        return str(path)
    return "~" if str(rel) == "." else "~" + os.sep + str(rel)


def _is_plain_path(path: Path) -> bool:
    raw = str(path)
    if " " in raw:
        return False
    parts = path.parts
    if not parts:
        return True
    start = 1 if (path.is_absolute() or path.drive) else 0
    return all(_PLAIN_PART_RE.fullmatch(part) is not None for part in parts[start:] if part)


def _is_folder_writable(path: Path) -> bool:
    try:
        if path.exists() and not path.is_dir():
            return False
        ancestor = _existing_ancestor(path)
        if not ancestor.is_dir():
            return False
        if not os.access(ancestor, os.W_OK):
            return False
        if hasattr(os, "statvfs") and hasattr(os, "ST_RDONLY"):
            if os.statvfs(ancestor).f_flag & os.ST_RDONLY:
                return False
    except OSError:
        return False
    return True


def may_replace(target: Path) -> bool:
    """Whether a download may take the place of ``target``: in pdfmd's own folder always, in a folder that a person has chosen only what pdfmd
    put there. A page is not to write over somebody's own program."""
    if not os.path.lexists(target):
        return True
    try:
        if destinations.setting("tools-dir") is None or target.parent.resolve() == destinations.original("tools").resolve():
            return True
    except OSError:
        return False
    return put_there_by_pdfmd(target)


def current_tools_folder() -> Path:
    return destinations.setting("tools-dir") or pdfmd_core.tools_directory()


def folder_info(folder: Path) -> dict:
    return {
        "path": str(folder),
        "short": _short_path(folder),
        "free": _free_bytes(folder),
        "writable": _is_folder_writable(folder),
        "plain": _is_plain_path(folder),
    }


def _list_drives(folder: Path) -> list[dict]:
    drives: list[dict] = []
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            mask = int(kernel32.GetLogicalDrives())
            current_drive = folder.drive.casefold()
            for index in range(26):
                if not (mask & (1 << index)):
                    continue
                letter = chr(ord("A") + index)
                root = f"{letter}:\\"
                if kernel32.GetDriveTypeW(root) not in (2, 3):  # removable or fixed
                    continue
                try:
                    free = int(shutil.disk_usage(root).free)
                except OSError:
                    continue
                here = current_drive == f"{letter}:".casefold()
                drives.append({"path": str(folder) if here else f"{letter}:\\pdfmd", "free": free, "here": here})
        except (OSError, AttributeError, ValueError):
            return []
        return drives
    if sys.platform == "darwin":
        volumes = Path("/Volumes")
        try:
            if not volumes.is_dir():
                return []
        except OSError:
            return []
        try:
            current_dev = os.stat(_existing_ancestor(folder)).st_dev
        except OSError:
            current_dev = None
        seen_devs: set[int] = set()
        if current_dev is not None:
            free = _free_bytes(folder)
            if free is not None:
                seen_devs.add(current_dev)
                drives.append({"path": str(folder), "free": free, "here": True})
        try:
            entries = sorted(volumes.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            return []
        for entry in entries:
            try:
                if entry.is_symlink() or not entry.is_dir():
                    continue
                dev = os.stat(entry).st_dev
                if dev in seen_devs or not _is_folder_writable(entry):
                    continue
                free = _free_bytes(entry)
            except OSError:
                continue
            if free is None:
                continue
            seen_devs.add(dev)
            drives.append({"path": str(entry / "pdfmd"), "free": free, "here": False})
        return drives if len(drives) > 1 else []
    return []


def _platform_pair() -> tuple[str, str]:
    sys_name = platform.system().lower()
    mach_name = platform.machine().lower()
    mach_name = {"amd64": "x86_64", "arm64": "aarch64"}.get(mach_name, mach_name)
    return sys_name, mach_name


def _size_for_this_machine(row: dict) -> dict:
    sys_key = catalogue.system_key()
    sys_name, mach_name = _platform_pair()
    download: int | None = None
    pin = row.get("pin")
    if isinstance(pin, dict):
        asset = (pin.get("assets") or {}).get(f"{sys_name}/{mach_name}")
        if isinstance(asset, dict) and isinstance(asset.get("size"), int) and asset["size"] > 0:
            download = asset["size"]
    sizes = (row.get("sizes") or {}).get(sys_key) or {}
    if download is None and isinstance(sizes.get("download"), int) and sizes["download"] > 0:
        download = sizes["download"]
    disk = sizes.get("disk") if isinstance(sizes.get("disk"), int) and sizes["disk"] > 0 else None
    return {"download": download, "disk": disk}


def _is_fetchable(row: dict) -> bool:
    pid = row.get("id")
    if pid in _FETCHABLE_ALL_SYSTEMS:
        return catalogue.pinned_asset(pid) is not None
    if pid in ("git", "qpdf"):
        return catalogue.system_key() == "windows" and catalogue.pinned_asset(pid) is not None
    return False


def _program_entries() -> list[dict]:
    entries = []
    for row in catalogue.load():
        entries.append({
            "id": row["id"],
            "goal": row["goal"],
            "name": row["name"],
            "way": catalogue.way_for(row),
            "install": row.get("install"),
            "minimum": row.get("minimum"),
            "path": row.get("path"),
            "needs": list(row.get("needs") or []),
            "licence": row.get("licence"),
            "start": row["start"],
            "size": _size_for_this_machine(row),
            "fetchable": _is_fetchable(row),
        })
    return entries


def _configured_path_setting(key: str) -> str | None:
    """Read a `-path` setting from machine-level sources only (CLI, PDFMD_* env, global configs)."""
    cli = getattr(pdfmd_core, "TOOL_PATHS_CLI", {}) or {}
    if isinstance(cli.get(key), str) and cli[key].strip():
        return cli[key].strip()
    env_val = os.environ.get("PDFMD_" + key.upper().replace("-", "_"), "").strip()
    if env_val:
        return env_val
    for _, _, options in global_option_layers():
        for alias in spelling.spellings(key):
            value = options.get(alias)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _managed_roots() -> list[Path]:
    roots: list[Path] = []
    for candidate in (
        current_tools_folder(),
        destinations.destination("pandoc"),
        destinations.destination("typst"),
        destinations.destination("diagram"),
        destinations.original("tools"),
        *pdfmd_core.managed_tool_directories(),
    ):
        if candidate is None:
            continue
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _classify_origin(exe: Path) -> str:
    raw = str(exe)
    try:
        resolved = exe.resolve()
    except OSError:
        resolved = exe
    for root in _managed_roots():
        if resolved == root or root in resolved.parents:
            return "own"
    for text in (raw, str(resolved)):
        if any(text.startswith(prefix) for prefix in _HOMEBREW_PREFIXES):
            return "homebrew"
    return "system"


def _resolve_in_folder(place: Path, names: tuple[str, ...]) -> Path | None:
    if place.is_file():
        if engine_tools.runnable_file(place):
            if sys.platform == "win32" and place.suffix.casefold() not in engine_tools.WINDOWS_SUFFIXES:
                return None
            return place
        return None
    if not place.is_dir():
        return None
    for sub in (place, place / "bin", place / "cmd"):
        if not sub.is_dir():
            continue
        for name in names:
            found = engine_tools.tool_program(sub, name)
            if found is not None:
                return found
    return None


def _run_probe_isolated(exe: Path, args: list[str], timeout: float | None) -> tuple[str, str | None]:
    """Run ``[exe, *args]`` without a shell in an empty temp folder. Returns ``(status, combined_output)``."""
    if engine_tools.is_macos_clt_stub(exe) and not engine_tools.macos_clt_installed():
        return "missing", None
    with tempfile.TemporaryDirectory(prefix="pdfmd-probe-") as empty:
        try:
            ran = run_process_tree([str(exe), *args], timeout, cwd=empty, stdin=subprocess.DEVNULL)      # with what it has started
        except subprocess.TimeoutExpired:
            return "error", None
        except OSError as error:
            winerror = getattr(error, "winerror", None)
            if isinstance(error, PermissionError) or error.errno in (errno.EACCES, errno.EPERM) or winerror in _BLOCKED_WINERRORS:
                return "blocked", None
            return "error", None
    if ran.returncode != 0:
        return "error", None
    output = "\n".join(part for part in (ran.stdout, ran.stderr) if part).strip()
    return "ok", output


def _looks_like_program(program_id: str, output: str) -> tuple[bool, str | None]:
    pattern = _PROGRAM_PATTERNS.get(program_id)
    if pattern is not None:
        match = pattern.search(output or "")
        if not match:
            return False, None
        return True, match.group(1)
    ver = _version_numbers(output or "")
    if ver is None:
        return False, None
    return True, ".".join(str(x) for x in ver)


def _meets_minimum(program_id: str, version: str | None, minimum: str | None) -> bool:
    if not minimum:
        return True
    if not version:
        return False
    norm = version.replace(".windows.", ".") if program_id == "git" else version
    have = _version_numbers(norm)
    want = _version_numbers(minimum)
    if have is None or want is None:
        return True
    return _version_at_least(have, want)


def _probe_one(row: dict) -> dict:
    pid = row["id"]
    probe = row.get("probe") or {}
    names = tuple(probe.get("programs") or ())
    args = list(probe.get("args") or ["--version"])
    minimum = row.get("minimum")
    path_key = row.get("path")
    timeout = pdfmd_core.PROBE_TIMEOUT

    if path_key:
        configured = _configured_path_setting(path_key)
        if configured:
            expanded = Path(os.path.expanduser(os.path.expandvars(configured)))
            exe = _resolve_in_folder(expanded, names) if expanded.is_absolute() else None
            if exe is None and not expanded.is_absolute():
                found_on_path = engine_tools.path_program(configured)
                exe = Path(found_on_path) if found_on_path else None
            if exe is None:
                return {"state": "gone", "version": None, "path": configured, "from": "yours"}
            status, output = _run_probe_isolated(exe, args, timeout)
            if status == "blocked":
                return {"state": "blocked", "version": None, "path": str(exe), "from": "yours"}
            if status != "ok":
                return {"state": "gone", "version": None, "path": str(exe), "from": "yours"}
            _, version = _looks_like_program(pid, output or "")
            if not _meets_minimum(pid, version, minimum):
                return {"state": "old", "version": version, "path": str(exe), "from": "yours"}
            return {"state": "yours", "version": version, "path": str(exe), "from": "yours"}

    found_exe: Path | None = None
    if pid == "calibre":
        cal = pdfmd_core.resolve_calibre()
        found_exe = Path(cal) if cal else None
    else:
        for name in names:
            hit = engine_tools.which(name)
            if hit:
                found_exe = Path(hit)
                break
        if found_exe is None:
            for folder in _managed_roots():
                hit_path = _resolve_in_folder(folder, names)
                if hit_path is not None:
                    found_exe = hit_path
                    break
    if found_exe is None:
        return {"state": "missing", "version": None, "path": None, "from": None}
    origin = _classify_origin(found_exe)
    status, output = _run_probe_isolated(found_exe, args, timeout)
    if status == "blocked":
        return {"state": "blocked", "version": None, "path": str(found_exe), "from": origin}
    if status != "ok":
        return {"state": "missing", "version": None, "path": None, "from": None}
    _, version = _looks_like_program(pid, output or "")
    if not _meets_minimum(pid, version, minimum):
        return {"state": "old", "version": version, "path": str(found_exe), "from": origin}
    state = "own" if origin == "own" else "found"
    return {"state": state, "version": version, "path": str(found_exe), "from": origin}


def probe_found(ids: list[str] | set[str] | None = None) -> dict[str, dict]:
    rows = catalogue.load()
    if ids is not None:
        wanted = set(ids)
        rows = [row for row in rows if row["id"] in wanted]
    if not rows:
        return {}
    if len(rows) == 1:
        return {rows[0]["id"]: _probe_one(rows[0])}
    with ThreadPoolExecutor(max_workers=min(8, len(rows))) as pool:
        results = list(pool.map(_probe_one, rows))
    return {row["id"]: result for row, result in zip(rows, results)}


def _refresh_tool_search() -> None:
    pdfmd_core.load_config.cache_clear()
    pdfmd_core.folder_walk.cache_clear()
    pdfmd_core.use_managed_tools()
    for name in ("_PANDOC_INFO", "_PANDOC_HELP"):
        if hasattr(pdfmd_core, name):
            setattr(pdfmd_core, name, None)
    if hasattr(pdfmd_core, "_PANDOC_EXTENSIONS"):
        pdfmd_core._PANDOC_EXTENSIONS.clear()
    if hasattr(pdfmd_core, "typst_version") and hasattr(pdfmd_core.typst_version, "cache_clear"):
        pdfmd_core.typst_version.cache_clear()


def _rewrite_config_option(text: str, key: str, value: str | None) -> str:
    """``text`` (a config.yaml) with `options.<key>` set to ``value``, or without it. The YAML parser says where the key and its value stand, and
    only there is something changed: comments, order and the other values stay. What it cannot do safely it refuses."""
    yaml = pdfmd_core.yaml
    refused = ApiError(409, "config", f"config.yaml is written in a way that cannot be changed safely here; set `{key}` in it by hand")
    bom, text = ("\ufeff", text[1:]) if text.startswith("\ufeff") else ("", text)
    newline = "\r\n" if "\r\n" in text else "\n"
    entry = f"{key}: {json.dumps(value, ensure_ascii=False)}"

    def line_end(at: int) -> int:
        """Behind the line that ``at`` stands in, its end included."""
        found = text.find("\n", at)
        return len(text) if found < 0 else found + 1

    def changed(start: int, end: int, new: str = "") -> str:
        return bom + text[:start] + new + text[end:]

    def last(node, names):
        return next(((at, name, held) for at, (name, held) in reversed(list(enumerate(node.value))) if getattr(name, "value", None) in names), None)

    root = yaml.compose(text, Loader=yaml.SafeLoader)
    if root is not None and (not isinstance(root, yaml.MappingNode) or root.flow_style):
        raise refused
    options = last(root, ("options",)) if root is not None else None
    if options is None:
        if value is None:
            return bom + text
        gap = "" if not text else newline if text.endswith("\n") else newline * 2
        return bom + text + gap + f"options:{newline}  {entry}{newline}"
    _, name, node = options
    colon = text.index(":", name.end_mark.index) + 1
    if isinstance(node, yaml.ScalarNode):                 # `options:` with nothing below it, or with comments only
        if node.value not in ("", "~", "null", "Null", "NULL"):
            raise refused
        if value is None:
            return bom + text
        end = line_end(colon)
        rest = text[colon:node.start_mark.index] + text[node.end_mark.index:end].rstrip("\r\n") if node.value else text[colon:end].rstrip("\r\n")
        return changed(colon, end, rest.rstrip() + newline + " " * (name.start_mark.column + 2) + entry + newline)
    if not isinstance(node, yaml.MappingNode):
        raise refused
    pairs = node.value
    here = last(node, spelling.spellings(key))
    if here is None:
        if value is None:
            return bom + text
        if node.flow_style:
            brace = text.index("{", node.start_mark.index) + 1
            return changed(brace, brace, entry + (", " if pairs else ""))
        first = pairs[0][0].start_mark
        return changed(first.index, first.index, entry + newline + " " * first.column)
    at, name, held = here
    if not isinstance(held, yaml.ScalarNode) or held.style in ("|", ">"):
        raise refused
    start, end = held.start_mark.index, held.end_mark.index
    if value is not None:
        return changed(start, end, ("" if text[start - 1:start].isspace() else " ") + json.dumps(value, ensure_ascii=False))
    if node.flow_style:
        if at + 1 < len(pairs):
            return changed(name.start_mark.index, pairs[at + 1][0].start_mark.index)
        return changed(pairs[at - 1][1].end_mark.index if at else name.start_mark.index, end)
    begin = name.start_mark.index - name.start_mark.column
    without = text[:begin] + text[line_end(end):]
    return bom + (without if len(pairs) > 1 else without[:colon] + " {}" + without[colon:])


def _update_user_config_option(key: str, value: str | None) -> None:
    """Persist ``options.<key>`` in the user's config.yaml, preserving comments and key order."""
    path = pdfmd_core.config_path()
    if path is None:
        raise ApiError(409, "config-disabled", "The user config file is switched off by PDFMD_CONFIG.")
    if pdfmd_core.yaml is None:
        raise ApiError(500, "no-yaml", "PyYAML is not available to update config.yaml.")
    from pdfmd_yaml_support import safe_load_settings

    def loaded(text: str) -> dict:
        found = safe_load_settings(pdfmd_core.yaml, text.removeprefix("\ufeff"))
        if found is not None and not isinstance(found, dict):
            raise ApiError(400, "config", "config.yaml must contain a YAML mapping")
        return found or {}

    original = ""
    before: dict = {}
    if path.is_file():
        try:
            original = path.read_bytes().decode("utf-8")
            before = loaded(original)
        except (OSError, UnicodeDecodeError, pdfmd_core.yaml.YAMLError) as error:
            raise ApiError(400, "config", f"config.yaml cannot be read ({error})") from None
    elif value is None:
        _refresh_tool_search()
        return

    # Everything else in the file has to mean what it meant before: only then is it written.
    wanted = {name: item for name, item in before.items() if name != "options"}
    options = dict(before.get("options") or {}) if isinstance(before.get("options") or {}, dict) else {}
    held = [name for name in spelling.spellings(key) if name in options]
    for name in held:
        del options[name]
    if value is not None:
        options[held[-1] if held else key] = value
    if options:
        wanted["options"] = options
    try:
        updated = _rewrite_config_option(original, key, value)
        after = loaded(updated)
    except (ValueError, pdfmd_core.yaml.YAMLError) as error:
        raise ApiError(409, "config", f"config.yaml could not be changed safely ({error}); set `{key}` in it by hand") from None
    if {name: item for name, item in after.items() if name != "options" or item} != wanted:
        raise ApiError(409, "config", f"config.yaml could not be changed safely; set `{key}` in it by hand")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        pdfmd_core.atomic_write_text(path, updated, newline="")
    except OSError as error:
        winerror = getattr(error, "winerror", None)
        if error.errno in _NO_ROOM_ERRNOS or winerror in _NO_ROOM_WINERRORS:
            raise ApiError(507, "no-room", f"config.yaml was not written: {error}") from None
        if isinstance(error, PermissionError) or error.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise ApiError(403, "permission", f"config.yaml was not written: {error}") from None
        raise ApiError(500, "filesystem", f"config.yaml was not written: {error}") from None
    _refresh_tool_search()


@dataclass
class _QueueItem:
    id: str
    order: int
    state: str = "waiting"
    done: int = 0
    total: int = 0
    reason: str | None = None
    need: int | None = None
    free: int | None = None
    version: str | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "state": self.state,
            "done": self.done,
            "total": self.total,
            "reason": self.reason,
            "need": self.need,
            "free": self.free,
            "version": self.version,
        }


class ProgramManager:
    """Single-worker download queue for one Core instance."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[_QueueItem] = []
        self._worker: threading.Thread | None = None
        self._closing = False

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [item.to_dict() for item in self._items]

    def _by_id_locked(self, pid: str) -> _QueueItem | None:
        return next((item for item in self._items if item.id == pid), None)

    def _sort_locked(self) -> None:
        self._items.sort(key=lambda item: item.order)

    def enqueue(self, ids: list[str]) -> list[dict]:
        rows = catalogue.load()
        order_map = {row["id"]: idx for idx, row in enumerate(rows)}
        row_map = {row["id"]: row for row in rows}

        wanted: list[str] = []
        for pid in ids:
            if pid not in row_map:
                raise ApiError(400, "unknown-program", f"no such program: {pid}")
            if not _is_fetchable(row_map[pid]):
                raise ApiError(400, "not-fetchable", f"{row_map[pid]['name']} cannot be downloaded on this system")
            if pid not in wanted:
                wanted.append(pid)
        wanted.sort(key=lambda pid: order_map[pid])

        with self._lock:
            if self._closing:
                raise ApiError(503, "closing", "the server is ending")
            in_queue_ok = {item.id for item in self._items if item.state in (*_ACTIVE_STATES, "done")}
            active_now = {item.id for item in self._items if item.state in _ACTIVE_STATES}

        # Pre-flight 1: needs
        missing_deps = []
        for pid in wanted:
            for dep in row_map[pid].get("needs") or ():
                if dep not in wanted and dep not in in_queue_ok and dep not in missing_deps:
                    missing_deps.append(dep)
        probed_map = probe_found(missing_deps) if missing_deps else {}
        for pid in wanted:
            for dep in row_map[pid].get("needs") or ():
                if dep in wanted or dep in in_queue_ok:
                    continue
                dep_state = (probed_map.get(dep) or {}).get("state")
                if dep_state not in ("found", "own", "yours"):
                    dep_name = row_map[dep]["name"] if dep in row_map else dep
                    raise ApiError(409, "needs", f"{row_map[pid]['name']} needs {dep_name}", program=pid, needs=dep)

        # Pre-flight 2: occupied (managed folder not created by pdfmd)
        tools_folder = current_tools_folder()
        for pid in wanted:
            spec = _program_spec(pid, folder=tools_folder)
            if spec["is_tree"]:
                target = spec["folder"]
                if (target.exists() or target.is_symlink()) and not (target.is_dir() and (target / TREE_MARK).is_file()):
                    raise ApiError(
                        409,
                        "occupied",
                        f"{target} already exists and pdfmd did not make it",
                        program=pid,
                    )
            else:
                if not may_replace(spec["folder"] / spec["executable"]):
                    raise ApiError(409, "occupied", f"There is a {spec['executable']} in {tools_folder} that pdfmd did not put there. Choose another folder.", program=pid)

        # Pre-flight 3: combined disk room across queue + newly requested (cache archives + unpacked programs)
        combined = list(dict.fromkeys([*active_now, *wanted]))
        cache_dir = _downloads_cache_dir()
        need_cache = 0
        need_target = 0
        for pid in combined:
            sz = _size_for_this_machine(row_map[pid])
            dl = sz["download"] or 0
            disk = sz["disk"] or dl
            need_cache += dl
            need_target += disk
        if _same_filesystem(cache_dir, tools_folder):
            total_need = need_cache + need_target
            free = _free_bytes(tools_folder)
            if free is not None and total_need > free:
                raise ApiError(507, "no-room", f"not enough free space in {tools_folder}", need=total_need, free=free)
        else:
            free_target = _free_bytes(tools_folder)
            if free_target is not None and need_target > free_target:
                raise ApiError(507, "no-room", f"not enough free space in {tools_folder}", need=need_target, free=free_target)
            free_cache = _free_bytes(cache_dir)
            if free_cache is not None and need_cache > free_cache:
                raise ApiError(507, "no-room", f"not enough free space in {cache_dir}", need=need_cache, free=free_cache)

        with self._lock:
            if self._closing:
                raise ApiError(503, "closing", "the server is ending")
            for pid in wanted:
                existing = self._by_id_locked(pid)
                if existing is not None and existing.state in _ACTIVE_STATES:
                    continue
                if existing is not None:
                    self._items.remove(existing)
                sz = _size_for_this_machine(row_map[pid])
                self._items.append(_QueueItem(
                    id=pid,
                    order=order_map[pid],
                    state="waiting",
                    done=0,
                    total=sz["download"] or 0,
                ))
            self._sort_locked()
            self._ensure_worker_locked()
            return [item.to_dict() for item in self._items]

    def stop(self, pid: str) -> list[dict]:
        with self._lock:
            item = self._by_id_locked(pid)
            if item is not None and item.state in _ACTIVE_STATES:
                item.stop_event.set()
                item.state = "stopped"
                item.reason = None
            return [entry.to_dict() for entry in self._items]

    def close(self) -> None:
        with self._lock:
            self._closing = True
            for item in self._items:
                if item.state in _ACTIVE_STATES:
                    item.stop_event.set()
                    if item.state == "waiting":
                        item.state = "stopped"
            worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=3.0)

    def _ensure_worker_locked(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run_loop, name="pdfmd-program-jobs", daemon=True)
        self._worker.start()

    def _next_waiting(self) -> _QueueItem | None:
        with self._lock:
            if self._closing:
                self._worker = None
                return None
            for item in self._items:
                if item.state == "waiting" and not item.stop_event.is_set():
                    item.state = "fetching"
                    item.done = 0
                    item.reason = None
                    item.need = None
                    item.free = None
                    return item
            self._worker = None          # under the lock: whoever adds a program now has to start a new one
            return None

    def _run_loop(self) -> None:
        while True:
            item = self._next_waiting()
            if item is None:
                return
            try:
                self._run_one(item)
            except Exception:  # noqa: BLE001 - a state that never ends would keep the window asking for ever
                with self._lock:
                    if item.state in _ACTIVE_STATES:
                        item.state, item.reason = "failed", "broken"

    def _run_one(self, item: _QueueItem) -> None:
        row = catalogue.by_id(item.id)
        folder = current_tools_folder()

        def on_progress(received: int, total: int | None) -> None:
            with self._lock:
                if item.stop_event.is_set():
                    return
                item.done = received
                if total is not None and total > 0:
                    item.total = total

        def on_event(event: str, info: dict) -> None:
            if event != "stage":
                return
            stage = info.get("stage")
            if stage in ("fetching", "unpacking", "starting"):
                with self._lock:
                    if not item.stop_event.is_set():
                        item.state = stage

        try:
            result = fetch_program(
                item.id,
                progress=on_progress,
                stop=item.stop_event,
                folder=folder,
                on_event=on_event,
                may_replace=may_replace,
                terminal=False,
            )
        except ProgramInstallError as error:
            with self._lock:
                if error.reason == "stopped" or item.stop_event.is_set():
                    item.state = "stopped"
                    item.reason = None
                else:
                    item.state = "failed"
                    if error.reason == "offline" and error.broke_off:
                        item.reason = "broke-off"
                        if error.received:
                            item.done = error.received
                        if error.total:
                            item.total = error.total
                    else:
                        item.reason = error.reason
                    if error.reason == "no-room" and row is not None:
                        sz = _size_for_this_machine(row)
                        item.need = sz["disk"] or sz["download"] or 0
                        item.free = _free_bytes(folder)
            return
        except Exception:
            with self._lock:
                if item.stop_event.is_set():
                    item.state = "stopped"
                    item.reason = None
                else:
                    item.state = "failed"
                    item.reason = "broken"
            return

        with contextlib.suppress(Exception):      # the program is in its place, whatever the search says
            _refresh_tool_search()
        with self._lock:
            if item.stop_event.is_set():
                item.state = "stopped"
                item.reason = None
            else:
                item.state = "done"
                item.version = result.get("version")
                if item.total:
                    item.done = item.total


def _manager(core_obj) -> ProgramManager:
    with core_obj.lock:
        if core_obj.program_jobs is None:
            core_obj.program_jobs = ProgramManager()
        return core_obj.program_jobs


# ---- route handlers ---------------------------------------------------------------------------------------------------------


def list_programs(core_obj, query: dict, body: dict) -> tuple[int, dict]:
    folder = current_tools_folder()
    return 200, {
        "system": catalogue.system_key(),
        "folder": folder_info(folder),
        "drives": _list_drives(folder),
        "programs": _program_entries(),
        "queue": _manager(core_obj).snapshot(),
    }


def found_programs(core_obj, query: dict, body: dict) -> tuple[int, dict]:
    return 200, {"found": probe_found()}


def queue_programs(core_obj, query: dict, body: dict) -> tuple[int, dict]:
    return 200, {"queue": _manager(core_obj).snapshot()}


def start_programs(core_obj, query: dict, body: dict) -> tuple[int, dict]:
    if not isinstance(body, dict) or "get" not in body:
        raise ApiError(400, "body", "send {\"get\": [\"pandoc\", ...]}")
    ids = body.get("get")
    if not isinstance(ids, list) or not ids or not all(isinstance(pid, str) and pid for pid in ids):
        raise ApiError(400, "body", "`get` must be a non-empty list of program ids")
    queue = _manager(core_obj).enqueue(ids)
    return 202, {"queue": queue}


def stop_program(core_obj, query: dict, body: dict) -> tuple[int, dict]:
    pid = query.get("id")
    if not isinstance(pid, str) or not pid:
        raise ApiError(400, "id", "pass ?id=PROGRAM to stop a download")
    queue = _manager(core_obj).stop(pid)
    return 200, {"queue": queue}


def place_program(core_obj, query: dict, body: dict) -> tuple[int, dict]:
    if not isinstance(body, dict) or "id" not in body or "path" not in body:
        raise ApiError(400, "body", "send {\"id\": \"...\", \"path\": \"...\" | null}")
    pid = body.get("id")
    raw_path = body.get("path")
    if not isinstance(pid, str) or not pid:
        raise ApiError(400, "id", "`id` must name a program")
    row = catalogue.by_id(pid)
    if row is None:
        raise ApiError(400, "unknown-program", f"no such program: {pid}")
    setting_key = row.get("path")
    if not setting_key:
        raise ApiError(409, "no-path-setting", f"{row['name']} has no -path setting yet", program=pid)

    if raw_path is None:
        _update_user_config_option(setting_key, None)
        return 200, {"state": "missing", "version": None, "file": None}

    if not isinstance(raw_path, str) or not raw_path.strip() or "\0" in raw_path:
        raise ApiError(400, "path", "`path` must be a file or folder path, or null")

    expanded = Path(os.path.expanduser(raw_path.strip()))
    if not expanded.is_absolute():
        raise ApiError(400, "relative", "give an absolute path to the program or its folder")

    probe = row.get("probe") or {}
    names = tuple(probe.get("programs") or ())
    args = list(probe.get("args") or ["--version"])
    exe = _resolve_in_folder(expanded, names)
    if exe is None:
        return 200, {"state": "other", "version": None, "file": str(expanded)}

    timeout = install_probe_timeout()
    status, output = _run_probe_isolated(exe, args, timeout)
    if status != "ok":
        return 200, {"state": "other", "version": None, "file": str(exe)}

    matched, version = _looks_like_program(pid, output or "")
    if not matched:
        return 200, {"state": "other", "version": None, "file": str(exe)}

    if not _meets_minimum(pid, version, row.get("minimum")):
        return 200, {"state": "old", "version": version, "file": str(exe)}

    stored = str(expanded) if (pid == "poppler" and expanded.is_dir()) else str(exe)
    _update_user_config_option(setting_key, stored)
    return 200, {"state": "yours", "version": version, "file": str(exe)}


def set_folder(core_obj, query: dict, body: dict) -> tuple[int, dict]:
    if not isinstance(body, dict) or "path" not in body:
        raise ApiError(400, "body", "send {\"path\": \"...\"}")
    raw_path = body.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip() or "\0" in raw_path:
        raise ApiError(400, "path", "give a folder path")

    expanded = Path(os.path.expanduser(raw_path.strip()))
    if not expanded.is_absolute():
        raise ApiError(400, "relative", "the programs folder must be an absolute path")

    target = expanded.resolve()
    lexical = Path(os.path.abspath(expanded))
    if (target.exists() or target.is_symlink()) and not target.is_dir():
        raise ApiError(400, "not-folder", f"{target} is a file, not a folder")

    project_root = core_obj.root.resolve()
    if (target == project_root or project_root in target.parents
            or lexical == project_root or project_root in lexical.parents
            or any(_same_folder(place, project_root) for start in (target, lexical) for place in (start, *start.parents))):
        raise ApiError(403, "inside-project", "choose a folder outside the open project")

    created: list[Path] = []
    if not target.exists():
        # Record missing directories so a failed write probe leaves no empty directories behind.
        cur = target
        while not cur.exists() and cur != cur.parent:
            created.append(cur)
            cur = cur.parent
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            winerror = getattr(error, "winerror", None)
            if error.errno in _NO_ROOM_ERRNOS or winerror in _NO_ROOM_WINERRORS:
                raise ApiError(507, "no-room", f"cannot create {target}: {error}") from None
            raise ApiError(403, "not-writable", f"cannot create {target}: {error}") from None

    probe_file: Path | None = None
    try:
        fd, raw_probe = tempfile.mkstemp(prefix=".pdfmd-write-test-", dir=target)
        probe_file = Path(raw_probe)
        try:
            os.write(fd, b"ok\n")
        finally:
            os.close(fd)
        probe_file.unlink()
        probe_file = None
    except OSError as error:
        if probe_file is not None:
            with contextlib.suppress(OSError):
                probe_file.unlink()
        for folder in created:
            with contextlib.suppress(OSError):
                folder.rmdir()
        winerror = getattr(error, "winerror", None)
        if error.errno in _NO_ROOM_ERRNOS or winerror in _NO_ROOM_WINERRORS:
            raise ApiError(507, "no-room", f"{target} has no free space") from None
        raise ApiError(403, "not-writable", f"cannot write in {target}: {error}") from None

    _update_user_config_option("tools-dir", str(target))
    return 200, folder_info(target)
