"""The `.hst` format.

    # pdfmd history of report.md -- one entry per line, newest first: WHEN | KIND | TEXT [| key=value ...]
    2026-10-09 11:22:01 | compiled | with nulabreport v1.27.7, pdfmd v3.25.7 | sha=3fa91c0d
    2026-10-09 11:15:00 | restored | version 20261009110000 | from=report.md.bak.20261009110000

WHEN is a local time, `YYYY-MM-DD HH:MM:SS`; KIND is `compiled`, `restored`, `partial` (a build of some parts or sections only) or `note`; TEXT is free (a `|` is written
`\\|`, a line break `\\n`); the optional `key=value` words (no spaces) say more about the entry. Lines starting with `#`
are comments, and a line that is not an entry is kept as a comment of its own, so nothing a person wrote is lost.

Version names (`# pdfmd-name ...`) and studio failed builds (`# pdfmd-failed ...`) are stored as structured `#` lines so
older pdfmd versions read the file without error and preserve every line verbatim when rewriting it.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import math
import os
import re
import secrets
import stat
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote

HST_SUFFIX = ".hst"
KINDS = ("compiled", "restored", "note", "partial")
WHEN_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}$")
SPLIT_RE = re.compile(r"(?<!\\)\|")
_ASCII_UINT_RE = re.compile(r"^[0-9]{1,10}$")
_ASCII_SECONDS_RE = re.compile(r"^[0-9]{1,12}(?:\.[0-9]{1,6})?$")
_HEADER_MARKER = " -- one entry per line, newest first: WHEN | KIND | TEXT"

# Default of the user-only setting `options.history-lock-seconds`: how long writers wait for a held `.hst` lock.
# 0 = do not wait; negative = wait as long as it takes.
HISTORY_LOCK_SECONDS = 5

NAME_PREFIX = "# pdfmd-name "
FAILED_PREFIX = "# pdfmd-failed "
_SAFE_ID_CHARS = ":@./-_~"
_SAFE_ENGINE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")

_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}


class HstOutsideProject(Exception):
    """The `.hst` file or its folder escapes the project, or is a link to something that is no history of it."""

    def __init__(self, message: str = "the history file is a link that leaves the document's folder or names no .hst file"):
        super().__init__(message)


class HstDamaged(Exception):
    """The `.hst` file exists but cannot be read as UTF-8 text."""


class HstLockTimeout(Exception):
    """Timed out waiting for another writer to release the `.hst` lock."""

    def __init__(self, message: str = "Timed out waiting for the history file lock.", *, seconds: float | None = None):
        super().__init__(message)
        self.seconds = seconds


def history_lock_seconds() -> int | float:
    """Read `history-lock-seconds` from the person's own config only (default 5; 0 = no wait, negative = forever)."""
    from pdfmd_base import bound, core

    if bound() is None:
        return HISTORY_LOCK_SECONDS
    number = core.option_flag_number(core.config_options().get("history-lock-seconds"))
    if number is None or math.isnan(number):
        return HISTORY_LOCK_SECONDS
    if number == float("inf"):
        return -1
    if number == int(number):
        return int(number)
    return number


@dataclass(frozen=True)
class Entry:
    when: str                                   # YYYY-MM-DD HH:MM:SS
    kind: str                                   # compiled | restored | partial | note
    text: str
    meta: tuple[tuple[str, str], ...] = field(default=(), compare=False)

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.when, self.kind, self.text)

    def meta_dict(self) -> dict[str, str]:
        return dict(self.meta)


@dataclass(frozen=True)
class FailedBuild:
    when: str                                   # YYYY-MM-DD HH:MM:SS
    error: str                                  # first error's sentence (one line)
    bid: str                                    # unique token per failed build
    seconds: float | None = None
    engine: str | None = None
    version: str | None = None                  # id of the version kept before that build
    line: int | None = None
    doc_tag: str = ""
    file: str = ""                              # document filename (e.g. a.md vs a.tex sharing a.hst)


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r", "").replace("\n", "\\n")


def _unescape(text: str) -> str:
    out, index = [], 0
    while index < len(text):
        character = text[index]
        if character == "\\" and index + 1 < len(text):
            following = text[index + 1]
            out.append({"n": "\n", "|": "|", "\\": "\\"}.get(following, "\\" + following))
            index += 2
        else:
            out.append(character)
            index += 1
    return "".join(out)


def _has_control(text: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Zl", "Zp", "Cs") for ch in text)


def validate_name(raw: object) -> str:
    """Validate and trim a version name: one line, any script, no control characters."""
    if not isinstance(raw, str):
        raise ValueError("A version name must be a string.")
    if _has_control(raw):
        raise ValueError("A version name must be one line with no control characters.")
    return raw.strip()


def sanitize_error_sentence(raw: object) -> str:
    """Reduce a build error message to one clean single-line sentence without control characters."""
    text = raw if isinstance(raw, str) else ""
    parts = [part.strip() for part in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if part.strip()]
    first = parts[0] if parts else ""
    cleaned = "".join(" " if unicodedata.category(ch) in ("Cc", "Zl", "Zp", "Cs") else ch for ch in first).strip()
    return cleaned or "The build failed."


def _encode_id(ident: str) -> str:
    return quote(ident, safe=_SAFE_ID_CHARS)


def _decode_id(raw: str) -> str:
    return unquote(raw)


def name_line(version_id: str, title: str, *, doc_tag: str = "") -> str:
    encoded = _encode_id(version_id)
    head = f"@{doc_tag} {encoded}" if doc_tag else encoded
    return f"{NAME_PREFIX}{head} | {title}"


def _parse_name_line(line: str) -> tuple[str, str, str] | None:
    if not line.startswith(NAME_PREFIX):
        return None
    head, sep, title = line[len(NAME_PREFIX):].partition(" | ")
    if not sep or not title or _has_control(title):
        return None
    if head.startswith("@"):
        line_tag, sp, encoded = head[1:].partition(" ")
        if not sp or not line_tag or not encoded:
            return None
    else:
        line_tag, encoded = "", head
    if not encoded or any(ch.isspace() for ch in encoded):
        return None
    ident = _decode_id(encoded)
    if not ident:
        return None
    return line_tag, ident, title.strip()


def _is_hst_header(line: str) -> bool:
    """True only for pdfmd's own `.hst` header line, never for a hand-written comment starting `# pdfmd history of`."""
    return line.startswith("# pdfmd history of ") and _HEADER_MARKER in line


def _header_line(name: str) -> str:
    return f"# pdfmd history of {name}{_HEADER_MARKER} [| key=value ...]"


def _parse_positive_int(raw: str | None) -> int | None:
    if not raw or not _ASCII_UINT_RE.fullmatch(raw):
        return None
    value = int(raw)
    return value if value > 0 else None


def _parse_seconds(raw: str | None) -> float | None:
    if not raw or not _ASCII_SECONDS_RE.fullmatch(raw):
        return None
    try:
        parsed = float(raw)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def _split_raw_lines(text: str) -> tuple[bool, list[tuple[str, str]]]:
    """Split `text` only on CR/LF line breaks, preserving a leading BOM, exact EOLs, blank lines and `\\x0b`."""
    has_bom = text.startswith("\ufeff")
    body = text[1:] if has_bom else text
    if not body:
        return has_bom, []
    parts = re.split(r"(\r\n|\n|\r)", body)
    lines: list[tuple[str, str]] = []
    idx = 0
    while idx < len(parts):
        content = parts[idx]
        eol = parts[idx + 1] if idx + 1 < len(parts) else ""
        if content or eol:
            lines.append((content, eol))
        idx += 2
    return has_bom, lines


def _join_raw_lines(has_bom: bool, lines: list[tuple[str, str]]) -> str:
    return ("\ufeff" if has_bom else "") + "".join(content + eol for content, eol in lines)


def _default_eol(lines: list[tuple[str, str]]) -> str:
    for _, eol in lines:
        if eol:
            return eol
    return "\n"


def parse_names(other: list[str], *, doc_tag: str = "") -> dict[str, str]:
    """Extract `{version_id: title}` for `doc_tag` from `.hst` comment lines (newest/first wins)."""
    found: dict[str, str] = {}
    for line in other:
        parsed = _parse_name_line(line)
        if parsed is None:
            continue
        line_tag, ident, title = parsed
        if line_tag != doc_tag or not title:
            continue
        found.setdefault(ident, title)
    return found


def set_name_lines(other: list[str], version_id: str, title: str, *, doc_tag: str = "") -> list[str]:
    """Return updated `other` lines with `(doc_tag, version_id)` set to `title` (or removed if `title` is empty)."""
    kept: list[str] = []
    for line in other:
        parsed = _parse_name_line(line)
        if parsed is not None and parsed[0] == doc_tag and parsed[1] == version_id:
            continue
        kept.append(line)
    if not title:
        return kept
    new_line = name_line(version_id, title, doc_tag=doc_tag)
    insert_at = 0
    while insert_at < len(kept) and _is_hst_header(kept[insert_at]):
        insert_at += 1
    kept.insert(insert_at, new_line)
    return kept


def _put_line(lines: list[tuple[str, str]], at: int, content: str, eol: str) -> None:
    """Insert a line; the one before it gets its end when it was the last of a file that has none."""
    if at and not lines[at - 1][1]:
        lines[at - 1] = (lines[at - 1][0], eol)
    lines.insert(at, (content, eol))


def _set_name_raw(
    lines: list[tuple[str, str]],
    version_id: str,
    title: str,
    *,
    doc_tag: str = "",
    default_eol: str = "\n",
) -> list[tuple[str, str]]:
    kept: list[tuple[str, str]] = []
    for content, eol in lines:
        parsed = _parse_name_line(content)
        if parsed is not None and parsed[0] == doc_tag and parsed[1] == version_id:
            continue
        kept.append((content, eol))
    if not title:
        return kept
    new_line = name_line(version_id, title, doc_tag=doc_tag)
    insert_at = 0
    while insert_at < len(kept) and _is_hst_header(kept[insert_at][0]):
        insert_at += 1
    _put_line(kept, insert_at, new_line, default_eol)
    return kept


def failed_build_id(item: FailedBuild, prefix: str = "", *, seq: int = 1) -> str:
    base = f"build:{prefix}{item.when.replace(' ', 'T')}:fail-{item.bid}"
    return base if seq == 1 else f"{base}-{seq}"


def assign_failed_ids(items: list[FailedBuild], prefix: str = "") -> list[str]:
    """Assign a unique, stable id to each failed build in newest-first order (disambiguating duplicate lines)."""
    counts: dict[str, int] = {}
    ids: list[str] = []
    for item in items:
        base = failed_build_id(item, prefix)
        seen = counts.get(base, 0) + 1
        counts[base] = seen
        ids.append(base if seen == 1 else f"{base}-{seen}")
    return ids


def _failed_matches_doc(item: FailedBuild, *, doc_tag: str = "", doc_name: str = "") -> bool:
    if item.doc_tag != doc_tag:
        return False
    if item.file and doc_name and item.file != doc_name:
        return False
    return True


def failed_build_line(item: FailedBuild) -> str:
    meta: list[str] = [f"bid={item.bid}"]
    if item.seconds is not None and math.isfinite(item.seconds) and item.seconds >= 0:
        meta.append(f"took={item.seconds:.1f}")
    if item.engine and _SAFE_ENGINE_RE.fullmatch(item.engine):
        meta.append(f"engine={item.engine}")
    if item.version:
        meta.append(f"of={_encode_id(item.version)}")
    if item.line is not None and item.line > 0:
        meta.append(f"line={item.line}")
    if item.doc_tag:
        meta.append(f"doc={item.doc_tag}")
    if item.file:
        meta.append(f"file={_encode_id(item.file)}")
    return f"{FAILED_PREFIX}{item.when} | {_escape(sanitize_error_sentence(item.error))} | {' '.join(meta)}"


def _parse_failed_line(line: str) -> FailedBuild | None:
    if not line.startswith(FAILED_PREFIX):
        return None
    body = line[len(FAILED_PREFIX):]
    fields = [part.strip() for part in SPLIT_RE.split(body)]
    if len(fields) < 3 or not WHEN_RE.match(fields[0]):
        return None
    meta: dict[str, str] = {}
    for word in fields[2].split():
        key, sep, value = word.partition("=")
        if sep and key and value:
            meta[key] = value
    bid = meta.get("bid") or hashlib.sha256(line.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    seconds = _parse_seconds(meta.get("took"))
    engine = meta.get("engine") or None
    if engine is not None and not _SAFE_ENGINE_RE.fullmatch(engine):
        engine = None
    version = _decode_id(meta["of"]) if "of" in meta else None
    line_no = _parse_positive_int(meta.get("line"))
    doc_tag = meta.get("doc", "")
    file_name = _decode_id(meta["file"]) if "file" in meta else ""
    error = sanitize_error_sentence(_unescape(fields[1]))
    return FailedBuild(
        when=fields[0],
        error=error,
        bid=bid,
        seconds=seconds,
        engine=engine,
        version=version,
        line=line_no,
        doc_tag=doc_tag,
        file=file_name,
    )


def parse_failed_builds(other: list[str], *, doc_tag: str = "", doc_name: str = "") -> list[FailedBuild]:
    """Extract failed studio build records for `(doc_tag, doc_name)` from `.hst` comment lines (newest first)."""
    found: list[FailedBuild] = []
    for line in other:
        item = _parse_failed_line(line)
        if item is None or not _failed_matches_doc(item, doc_tag=doc_tag, doc_name=doc_name):
            continue
        found.append(item)
    return found


def add_failed_build_lines(other: list[str], item: FailedBuild, *, keep: int) -> list[str]:
    """Insert `item` as the newest failed build for `(item.doc_tag, item.file)` and trim older unnamed ones beyond `keep`."""
    raw_lines = [(line, "\n") for line in other]
    updated = _add_failed_build_raw(raw_lines, item, keep=keep, default_eol="\n")
    return [content for content, _ in updated]


def _add_failed_build_raw(
    lines: list[tuple[str, str]],
    item: FailedBuild,
    *,
    keep: int,
    default_eol: str = "\n",
) -> list[tuple[str, str]]:
    if keep == 0:
        return list(lines)
    new_line = failed_build_line(item)
    # Place newest failed build after header/name lines so names stay grouped at the top and failed builds stay newest-first.
    insert_at = 0
    while insert_at < len(lines) and (_is_hst_header(lines[insert_at][0]) or lines[insert_at][0].startswith(NAME_PREFIX)):
        insert_at += 1
    updated = list(lines)
    _put_line(updated, insert_at, new_line, default_eol)
    if keep < 0:
        return updated
    names = parse_names([content for content, _ in updated], doc_tag=item.doc_tag)
    matching: list[tuple[int, FailedBuild]] = []
    for idx, (content, _) in enumerate(updated):
        parsed = _parse_failed_line(content)
        if parsed is not None and _failed_matches_doc(parsed, doc_tag=item.doc_tag, doc_name=item.file):
            matching.append((idx, parsed))
    ids = assign_failed_ids([fb for _, fb in matching])
    drop_indices: set[int] = set()
    unnamed_seen = 0
    for (idx, _), ident in zip(matching, ids):
        if ident in names:
            continue  # Named failed builds stay and are not counted.
        unnamed_seen += 1
        if unnamed_seen > keep:
            drop_indices.add(idx)
    return [pair for idx, pair in enumerate(updated) if idx not in drop_indices]


def line_of(entry: Entry) -> str:
    parts = [entry.when, entry.kind, _escape(entry.text)]
    if entry.meta:
        parts.append(" ".join(f"{key}={value}" for key, value in entry.meta if value != ""))
    return " | ".join(part for part in parts if part != "" or part is parts[2])


def _parse_entry_line(raw: str) -> Entry | None:
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    fields = [part.strip() for part in SPLIT_RE.split(line)]
    if len(fields) >= 3 and WHEN_RE.match(fields[0]) and fields[1] in KINDS:
        meta: list[tuple[str, str]] = []
        for word in (fields[3].split() if len(fields) > 3 else []):
            key, _, value = word.partition("=")
            if key and value:
                meta.append((key, value))
        return Entry(fields[0], fields[1], _unescape(fields[2]), tuple(meta))
    return None


def insert_entry_lines(
    lines: list[tuple[str, str]],
    entry: Entry,
    *,
    default_eol: str = "\n",
    refresh_reader: bool = False,
) -> tuple[list[tuple[str, str]], bool]:
    """Insert `entry` into raw `.hst` lines in newest-first order without touching any unrelated line."""
    updated = list(lines)
    for idx, (content, eol) in enumerate(updated):
        old = _parse_entry_line(content)
        if old is not None and old.key == entry.key:
            if not refresh_reader:
                return updated, False
            joined = dict(entry.meta)
            for key, value in old.meta:
                joined.setdefault(key, value)
            merged = Entry(entry.when, entry.kind, entry.text, tuple(joined.items()))
            updated[idx] = (line_of(merged), eol or default_eol)
            return updated, True
    insert_at: int | None = None
    for idx, (content, _) in enumerate(updated):
        old = _parse_entry_line(content)
        if old is not None and old.when <= entry.when:
            insert_at = idx
            break
    if insert_at is None:
        if updated and not updated[-1][1]:
            updated[-1] = (updated[-1][0], default_eol)
        updated.append((line_of(entry), default_eol))
    else:
        updated.insert(insert_at, (line_of(entry), default_eol))
    return updated, True


def parse(text: str) -> tuple[list[Entry], list[str]]:
    """(the entries in the order written, the other lines: comments and anything that is not an entry)."""
    entries: list[Entry] = []
    other: list[str] = []
    _, raw_lines = _split_raw_lines(text)
    for raw, _ in raw_lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            other.append(raw.rstrip())
            continue
        entry = _parse_entry_line(raw)
        if entry is not None:
            entries.append(entry)
        else:
            other.append("# " + line)            # kept, as a comment: never lose what somebody wrote
    return entries, other


def merge(*lists: list[Entry]) -> list[Entry]:
    """The entries of all the lists, once each (same time, kind and text), newest first. Where two copies of an entry
    carry different `key=value` words, the words are joined."""
    seen: dict[tuple[str, str, str], Entry] = {}
    for entries in lists:
        for entry in entries:
            old = seen.get(entry.key)
            if old is None:
                seen[entry.key] = entry
            elif entry.meta:
                joined = dict(old.meta)
                for key, value in entry.meta:
                    joined.setdefault(key, value)
                seen[entry.key] = Entry(old.when, old.kind, old.text, tuple(joined.items()))
    return sorted(seen.values(), key=lambda entry: entry.when, reverse=True)


def render(entries: list[Entry], name: str, other: list[str] = ()) -> str:
    """The file's text: its header, the comments kept from before, and the entries newest first."""
    comments = [line for line in other if not _is_hst_header(line)]
    header = _header_line(name)
    body = [line_of(entry) for entry in merge(entries)]
    return "\n".join([header, *comments, *body]) + "\n"


def _real(path: Path) -> Path:
    """`path.resolve()`, which on Windows with Python 3.9 takes a link for its own target when the target is not there, or when the link is
    written with "/". From 3.10 on both are the same."""
    return type(path)(os.path.realpath(path))


def _is_inside(path: Path, resolved_root: Path) -> bool:
    try:
        _real(path).relative_to(resolved_root)
        return True
    except (OSError, ValueError):
        return False


def _link_allowed(path: Path, resolved_root: Path | None, document: Path | None) -> bool:
    """Whether a `.hst` that is a link may be followed. A project can come from a stranger, and its links with it: the target is a `.hst` too (never a script or a
    settings file, whose lines somebody runs), and lies in the project; without one, in the folder of the link or of the document."""
    target = _real(path)
    if target.suffix.lower() != ".hst":
        return False
    roots = [resolved_root] if resolved_root is not None else [_real(path.parent), *([_real(document.parent)] if document is not None else [])]
    return any(_is_inside(target, root) for root in roots)


def unpacked_history_file(document: Path | None, target: Path, *, project_root: Path | None = None) -> Path | None:
    """Find `NAME.unpacked/NAME.hst` (or its sole `*.hst`) when `target` does not exist yet."""
    if document is None or os.path.lexists(target):
        return None
    suffix = ".unpacked"
    try:
        from pdfmd_base import bound, core
        if bound() is not None:
            suffix = core.UNPACKED_SUFFIX
    except AttributeError:
        pass
    folder = document.with_name(f"{document.stem}{suffix}")
    if not folder.is_dir():
        return None
    resolved_root = _real(project_root) if project_root is not None else None
    candidate: Path | None = None
    direct = folder / target.name
    if direct.is_file():
        candidate = direct
    else:
        found = [item for item in sorted(folder.glob("*.hst")) if item.is_file()]
        if len(found) == 1:
            candidate = found[0]
    if candidate is None:
        return None
    if _real(candidate).suffix.lower() != ".hst" or not _is_inside(candidate, resolved_root or _real(document.parent)):
        return None
    return candidate


def check_hst_target(path: Path, *, project_root: Path | None = None, document: Path | None = None, write: bool = True) -> None:
    """Verify `path` stays inside `project_root`, is no link that must not be followed, is not a folder, and (for writes) is writable."""
    resolved_root = _real(project_root) if project_root is not None else None
    if resolved_root is not None:
        if os.path.lexists(path.parent) and not _is_inside(path.parent, resolved_root):
            raise HstOutsideProject()
        if not _is_inside(path.parent, resolved_root):
            raise HstOutsideProject()
    if os.path.lexists(path.parent) and not path.parent.is_dir():
        raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(path.parent))
    if os.path.lexists(path):
        if path.is_symlink() and not _link_allowed(path, resolved_root, document):
            raise HstOutsideProject()
        if path.is_symlink() and not os.path.exists(path):
            dest = _real(path)
            if not dest.parent.is_dir():
                raise FileNotFoundError(errno.ENOENT, "Broken history link target directory", str(path))
            return
        if path.is_dir():
            raise IsADirectoryError(errno.EISDIR, "Is a directory", str(path))
        if not path.is_file():
            raise OSError(errno.EINVAL, "History path is not a regular file", str(path))
        if write:
            st = path.stat()
            if (st.st_mode & stat.S_IWUSR) == 0 or not os.access(path, os.W_OK):
                raise PermissionError(errno.EACCES, "Read-only history file", str(path))


def resolve_write_target(path: Path, *, project_root: Path | None = None, document: Path | None = None) -> Path:
    """Return the path to write to: the symlink's target when `path` is a link that may be followed, else `path`."""
    check_hst_target(path, project_root=project_root, document=document, write=True)
    if path.is_symlink():
        return _real(path)
    return path


def read_file(path: Path) -> tuple[list[Entry], list[str]]:
    try:
        return parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        return [], []


def read_raw_strict(
    path: Path,
    *,
    project_root: Path | None = None,
    document: Path | None = None,
    seed: Path | None = None,
) -> tuple[bool, bool, list[tuple[str, str]]]:
    """Read `path` (or `seed` if `path` does not exist yet) as `(existed, has_bom, raw_lines)`.

    Raises `HstOutsideProject`, `IsADirectoryError`, `PermissionError` or `HstDamaged` on faults.
    """
    check_hst_target(path, project_root=project_root, document=document, write=False)
    source = path
    existed = os.path.lexists(path) and os.path.exists(path)
    if not existed and path.is_symlink() and _real(path).is_file():
        # Windows does not open a link that is written with "/", but the writer goes to its target: what stands there is read first.
        source, existed = _real(path), True
    if not existed:
        if seed is not None and os.path.lexists(seed):
            check_hst_target(seed, project_root=project_root, document=document, write=False)
            source = seed
            existed = True
        else:
            return False, False, []
    raw = source.read_bytes()
    if b"\0" in raw:
        raise HstDamaged("The history file contains binary data and cannot be read as UTF-8.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise HstDamaged("The history file is damaged and cannot be read as UTF-8.") from error
    has_bom, lines = _split_raw_lines(text)
    return existed, has_bom, lines


def read_file_strict(path: Path, *, project_root: Path | None = None) -> tuple[list[Entry], list[str]]:
    """Read `path`, raising `HstOutsideProject`, `IsADirectoryError`, `PermissionError` or `HstDamaged` on faults."""
    existed, has_bom, lines = read_raw_strict(path, project_root=project_root)
    if not existed:
        return [], []
    return parse(_join_raw_lines(has_bom, lines))


def read_names_checked(
    path: Path,
    *,
    doc_tag: str = "",
    project_root: Path | None = None,
) -> tuple[dict[str, str], BaseException | None]:
    """Read version names from `path`, returning `(names, error)` so callers can avoid pruning when `.hst` is unreadable."""
    try:
        _, other = read_file_strict(path, project_root=project_root)
    except (OSError, HstOutsideProject, HstDamaged) as error:
        return {}, error
    return parse_names(other, doc_tag=doc_tag), None


def _thread_lock_for(key: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _THREAD_LOCKS[key] = lock
        return lock


def _lock_folders() -> list[Path]:
    from pdfmd_base import bound, core
    return [*([core.cache_root() / "hst-locks"] if bound() is not None else []), Path(tempfile.gettempdir()) / "pdfmd-hst-locks"]


def _open_lock(canonical: str) -> int:
    """The open lock file of `canonical`, in the first folder that takes one."""
    name = hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()[:24] + ".lock"
    folders = _lock_folders()
    for folder in folders:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            return os.open(str(folder / name), os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except OSError:
            if folder is folders[-1]:
                raise
    raise AssertionError("no lock folder")


@contextlib.contextmanager
def locked(path: Path, *, timeout: float | None = None):
    """Serialize concurrent thread and process read-modify-write updates to `path`.

    Uses a stable lock file outside the backup folder (in pdfmd's cache, falling back to the temp folder)
    so `.backups/` stays clean and `os.replace` on `path` never defeats the OS file lock. Never yields without
    holding both the in-process and OS locks: raises `HstLockTimeout` when `timeout` (default `history-lock-seconds`)
    expires, or `OSError` if the lock file cannot be opened.
    """
    eff_timeout = history_lock_seconds() if timeout is None else timeout
    wait_forever = eff_timeout < 0 or math.isinf(eff_timeout)
    deadline = None if wait_forever else (time.monotonic() + float(eff_timeout))
    try:
        canonical = str(_real(path))
    except OSError:
        canonical = str(path)
    tlock = _thread_lock_for(canonical)
    if wait_forever:
        acquired_thread = tlock.acquire()
    elif eff_timeout == 0:
        acquired_thread = tlock.acquire(blocking=False)
    else:
        acquired_thread = tlock.acquire(timeout=max(0.0, deadline - time.monotonic()))
    if not acquired_thread:
        raise HstLockTimeout(seconds=float(eff_timeout))

    handle = None
    os_locked = False
    try:
        handle = os.fdopen(_open_lock(canonical), "a+b")
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    os_locked = True
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EDEADLK, getattr(errno, "EAGAIN", -1)):
                        raise
                    if not wait_forever:
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise HstLockTimeout(seconds=float(eff_timeout)) from error
                        time.sleep(min(0.05, rem))
                    else:
                        time.sleep(0.05)
        else:
            import fcntl
            if wait_forever:
                while True:
                    try:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                        os_locked = True
                        break
                    except InterruptedError:
                        continue
            else:
                while True:
                    try:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        os_locked = True
                        break
                    except InterruptedError:
                        continue
                    except OSError as error:
                        if error.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                            raise
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise HstLockTimeout(seconds=float(eff_timeout)) from error
                        time.sleep(min(0.05, rem))
        yield
    finally:
        if handle is not None:
            if os_locked:
                try:
                    if os.name == "nt":
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            with contextlib.suppress(OSError):
                handle.close()
        tlock.release()


def _target_mode(path: Path, document: Path | None) -> int | None:
    if document is not None:
        try:
            return (stat.S_IMODE(document.stat().st_mode) & 0o666) | stat.S_IWUSR
        except OSError:
            pass
    if os.path.lexists(path) and path.is_file():
        try:
            return stat.S_IMODE(path.stat().st_mode)
        except OSError:
            pass
    return None


def write_bytes_atomic(
    path: Path,
    data: bytes,
    *,
    document: Path | None = None,
    project_root: Path | None = None,
) -> None:
    """Atomically write `data` to `path` (or to the target of a link that may be followed, which keeps its own permissions)."""
    target = resolve_write_target(path, project_root=project_root, document=document)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.part")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    mode = _target_mode(target, None if path.is_symlink() and target.exists() else document)
    fd = os.open(str(partial), flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
        if mode is not None:
            with contextlib.suppress(OSError):
                os.chmod(partial, mode)
        elif os.name != "nt":
            with contextlib.suppress(OSError):
                os.chmod(partial, 0o644)
        from pdfmd_base import replace_file

        replace_file(partial, target)
    except BaseException:
        with contextlib.suppress(OSError):
            partial.unlink()
        raise


def write_file(
    path: Path,
    entries: list[Entry],
    name: str,
    other: list[str] = (),
    *,
    document: Path | None = None,
    project_root: Path | None = None,
) -> None:
    data = render(entries, name, other).encode("utf-8")
    write_bytes_atomic(path, data, document=document, project_root=project_root)


def update_raw_file(
    path: Path,
    transform: Callable[[list[tuple[str, str]], str], list[tuple[str, str]] | None],
    name: str,
    *,
    document: Path | None = None,
    project_root: Path | None = None,
    seed: Path | None = None,
    timeout: float | None = None,
) -> bool:
    """Lock, strictly read, transform raw lines and atomically write `path`, preserving untouched lines verbatim.

    Returns False when `transform` returns None (no write needed).
    """
    check_hst_target(path, project_root=project_root, document=document, write=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    if project_root is not None and not _is_inside(path.parent, _real(project_root)):
        raise HstOutsideProject()
    with locked(path, timeout=timeout):
        check_hst_target(path, project_root=project_root, document=document, write=True)
        eff_seed = seed if seed is not None else unpacked_history_file(document, path, project_root=project_root)
        existed, has_bom, lines = read_raw_strict(path, project_root=project_root, document=document, seed=eff_seed)
        if not existed:
            lines = [(_header_line(name), "\n")]
        eol = _default_eol(lines)
        updated = transform(lines, eol)
        if updated is None:
            return False
        data = _join_raw_lines(has_bom, updated).encode("utf-8")
        write_bytes_atomic(path, data, document=document, project_root=project_root)
        return True


def update_file(
    path: Path,
    transform: Callable[[list[Entry], list[str]], tuple[list[Entry], list[str]]],
    name: str,
    *,
    document: Path | None = None,
    project_root: Path | None = None,
    timeout: float | None = None,
) -> None:
    """Safely lock, read, transform and atomically write `path`, losing no concurrent line."""
    check_hst_target(path, project_root=project_root, document=document, write=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    if project_root is not None and not _is_inside(path.parent, _real(project_root)):
        raise HstOutsideProject()
    with locked(path, timeout=timeout):
        check_hst_target(path, project_root=project_root, document=document, write=True)
        eff_seed = unpacked_history_file(document, path, project_root=project_root)
        existed, has_bom, raw_lines = read_raw_strict(path, project_root=project_root, document=document, seed=eff_seed)
        entries, other = parse(_join_raw_lines(has_bom, raw_lines)) if existed else ([], [])
        new_entries, new_other = transform(entries, other)
        write_file(path, new_entries, name, new_other, document=document, project_root=project_root)


def set_version_name(
    path: Path,
    version_id: str,
    title: str,
    doc_name: str,
    *,
    doc_tag: str = "",
    document: Path | None = None,
    project_root: Path | None = None,
    timeout: float | None = None,
) -> None:
    """Store or clear `title` for `version_id` in `path`, preserving every unrelated line verbatim."""
    update_raw_file(
        path,
        lambda lines, eol: _set_name_raw(lines, version_id, title, doc_tag=doc_tag, default_eol=eol),
        doc_name,
        document=document,
        project_root=project_root,
        timeout=timeout,
    )


def record_failed_build(
    path: Path,
    item: FailedBuild,
    doc_name: str,
    *,
    keep: int,
    document: Path | None = None,
    project_root: Path | None = None,
    timeout: float | None = None,
) -> None:
    """Record a failed studio build in `path`, keeping the newest `keep` unnamed ones (negative = all; 0 = no-op)."""
    if keep == 0:
        return
    update_raw_file(
        path,
        lambda lines, eol: _add_failed_build_raw(lines, item, keep=keep, default_eol=eol),
        doc_name,
        document=document,
        project_root=project_root,
        timeout=timeout,
    )


def add_entry(
    path: Path,
    entry: Entry,
    name: str,
    *,
    document: Path | None = None,
    project_root: Path | None = None,
    timeout: float | None = None,
) -> bool:
    """Put `entry` in the file at `path` (made if need be). False when it was already there.

    Refuses to overwrite a damaged or locked file (`HstDamaged`, `HstLockTimeout`).
    """
    def _transform(lines: list[tuple[str, str]], eol: str) -> list[tuple[str, str]] | None:
        updated, changed = insert_entry_lines(lines, entry, default_eol=eol, refresh_reader=False)
        return updated if changed else None

    return update_raw_file(
        path,
        _transform,
        name,
        document=document,
        project_root=project_root,
        timeout=timeout,
    )
