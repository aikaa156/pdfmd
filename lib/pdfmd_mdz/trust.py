"""First-use trust prompt, system marks, saved-archive registry and trust memory for `.mdz` (docs/design/mdz.md, step 2).

An `.mdz` archive is made to be passed on, so code inside it (a `.qmd` entry, files that a tool runs by itself, `.lua` files, and whatever a text or a
settings file names as a filter) runs only when one of the following holds: `--trust-embedded` was passed, the archive is unquarantined and its exact SHA-256 was recorded locally when pdfmd
wrote it (`mdz-saved.txt`), it is an empty document with nothing else in it (`is_blank()`), the person remembered trust for this exact file path and code digest (`trusted-mdz.json`), or the person answered `[y]` or
`[a]` at an interactive terminal prompt. Quarantine / Mark-of-the-Web attributes always override `mdz-saved.txt`.

To edit a foreign archive is a permission of its own (`mdz-edited.txt`, by the archive's SHA-256): it says nothing about the code, so an archive that
was foreign when it was opened stays foreign when it is saved here.

Reads `core.atomic_write_text`, `core.config_root` and `core.display_path` through `pdfmd_base.core`."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pdfmd_base import core
from pdfmd_log import emit

from . import FOREIGN, HELD, latex
from .container import Archive, MdzError, contents, open_zip, read, read_file
from .manifest import NAME, Manifest
from .named import FRONT, NOTHING, front_and_body, named_code, names_in

SAVED_FILE = "mdz-saved.txt"
EDITED_FILE = "mdz-edited.txt"
TRUSTED_FILE = "trusted-mdz.json"
LOCK_FILE = ".mdz-trust.lock"
CHUNK_SIZE = 1 << 16
PREVIEW_LIMIT = 100
_ZONE_ID_RE = re.compile(r"(?im)^\s*ZoneId\s*=\s*(\d+)\s*$")


@dataclass(frozen=True)
class CodeItem:
    """One code-bearing entry discovered inside an `.mdz` archive."""

    kind: str       # "quarto" | "auto-run" | "lua" | "latex"
    path: str
    sha256: str
    preview: str


@dataclass(frozen=True)
class TrustDecision:
    """Result of deciding whether code inside an `.mdz` archive may run."""

    allowed: bool
    reason: str     # "flag" | "no-code" | "saved-here" | "remembered" | "once" | "always" | "declined" | "non-tty"
    items: list[CodeItem]
    code_hash: str
    foreign_reason: str


def visible(text: str) -> str:
    """``text`` with each sign that steers a terminal or turns the reading direction written out (`\\x1b`, `\\u202e`): what an archive says must not change the
    question about it."""
    return "".join(sign.encode("unicode_escape").decode("ascii") if unicodedata.category(sign) in ("Cc", "Cf", "Zl", "Zp") else sign for sign in text)


def _preview(raw: bytes, limit: int = PREVIEW_LIMIT) -> str:
    if b"\x00" in raw[:1024]:
        return "binary file"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return "binary file"
    for line in text.splitlines():
        stripped = visible(line.strip())
        if stripped:
            if len(stripped) > limit:
                return stripped[:limit - 3].rstrip() + "..."
            return stripped
    return "(empty)"


def inspect_code(found: Archive, manifest: Manifest, entry: str, *, everything: bool = False) -> list[CodeItem]:
    """Detect code surfaces inside ``found``: `.qmd` entry, auto-run tool files, `.lua` files and what is named as a filter, of the project and of what is unpacked beside it.
    A packed kit for which the person's own is used does not count, unless ``everything`` is asked for."""
    from .kits import belongs_to, own_ones
    from .route import BESIDE, is_sidecar, runs_by_itself

    del manifest  # reserved for future manifest-level code checks
    items: list[CodeItem] = []
    own = {} if everything else own_ones(found)
    files = [name for name in found.files if not belongs_to(name, own)]
    with open_zip(found.path) as archive:
        def names_of(name: str, settings: bool):
            blocks = contents(archive, found.files[name], name)
            start = next(blocks, b"")
            return names_in(name, start + b"".join(blocks), settings=settings) if settings or FRONT.match(start) else NOTHING

        named = named_code(files, names_of)
        for name in sorted(files):
            if name.casefold().endswith(".qmd"):
                kind = "quarto"                     # also one that is not the first file: a window builds any of them
            elif name not in named and is_sidecar(name) and not name.startswith(BESIDE):
                continue
            elif runs_by_itself(name):
                kind = "auto-run"
            elif name in named or Path(name).suffix.casefold() == ".lua":
                kind = "lua"
            else:
                continue
            items.append(code_item(kind, name, b"".join(contents(archive, found.files[name], name))))
        seen = {item.path for item in items}
        for name in sorted(files):
            if name not in seen and name.casefold().endswith(latex.LOOKED_INTO) and (not is_sidecar(name) or name.startswith((*BESIDE, "pdfmd/above/"))):
                items += latex_item(name, b"".join(contents(archive, found.files[name], name)))
    return items


def latex_item(name: str, raw: bytes) -> list[CodeItem]:
    """The LaTeX in a file that waits for the reader's word, as one item of the question; none when nothing in it does. It is known by the commands and not by the
    file, so a word changed beside them asks nothing again."""
    pieces = latex.pieces(name, raw, lambda text: front_and_body(name, text))
    return [CodeItem(kind="latex", path=name, sha256=latex.digest(pieces), preview=_preview(pieces[0].encode("utf-8")))] if pieces else []


def code_item(kind: str, name: str, raw: bytes) -> CodeItem:
    return CodeItem(kind=kind, path=name, sha256=hashlib.sha256(raw).hexdigest(), preview=_preview(raw))


def code_digest(items: list[CodeItem]) -> str:
    """Deterministic SHA-256 over sorted ``(item.path, item.sha256)`` pairs."""
    payload = "\n".join(f"{item.path}\0{item.sha256}" for item in sorted(items, key=lambda item: (item.path, item.sha256)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def archive_digest(path: Path) -> str:
    """Streamed SHA-256 hex digest of an `.mdz` file."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _darwin_quarantine(path: Path) -> str | None:
    attr = "com.apple.quarantine"
    if hasattr(os, "getxattr"):
        try:
            os.getxattr(path, attr)
            return attr
        except (OSError, AttributeError):
            return None
    try:
        import ctypes
        import ctypes.util

        libname = ctypes.util.find_library("c") or "libc.dylib"
        libc = ctypes.CDLL(libname)
        getxattr = libc.getxattr
        getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
        getxattr.restype = ctypes.c_ssize_t
        size = getxattr(os.fsencode(path), attr.encode("ascii"), None, 0, 0, 0)
        return attr if size >= 0 else None
    except (OSError, AttributeError, ValueError):
        return None


def _windows_zone_identifier(path: Path) -> str | None:
    try:
        with open(f"{path}:Zone.Identifier", encoding="utf-8", errors="ignore") as handle:
            content = handle.read(4096)
    except OSError:
        return None
    match = _ZONE_ID_RE.search(content)
    if match and int(match.group(1)) >= 3:
        return "Zone.Identifier"
    return None


def has_system_mark(path: Path) -> str | None:
    """Return the OS download/quarantine mark name if present on ``path``, otherwise ``None``."""
    if sys.platform == "darwin":
        return _darwin_quarantine(path)
    if os.name == "nt":
        return _windows_zone_identifier(path)
    return None


def _is_isolated() -> bool:
    return bool(core.load_package("pdfmd_config").ISOLATED.get())


@contextmanager
def _lock_store(root: Path):
    """Serialise updates to `.mdz` trust files across processes."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / LOCK_FILE).open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def _trusted_path() -> Path:
    return core.config_root() / TRUSTED_FILE


def record_saved(path: Path) -> None:
    """Atomically record ``<sha256> <resolved_path>`` in `mdz-saved.txt`. What a run packs out of somebody else's archive is not the person's own."""
    _note_digest(EDITED_FILE if os.environ.get(FOREIGN) or os.environ.get(HELD) else SAVED_FILE, path)


def record_editing(path: Path, digest: str | None = None) -> None:
    """Remember that the person edits this foreign archive (``digest``, or as it is now) in `mdz-edited.txt`. Its code stays held."""
    _note_digest(EDITED_FILE, path, digest)


def _note_digest(name: str, path: Path, digest: str | None = None) -> None:
    if _is_isolated():
        return
    resolved = str(Path(path).resolve())
    if "\n" in resolved or "\r" in resolved:
        return
    line = f"{digest or archive_digest(Path(path))} {resolved}"
    root = core.config_root()
    target = root / name
    with _lock_store(root):
        try:
            existing = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            existing = ""
        lines = [item for item in existing.splitlines() if item.strip()]
        if line in lines:
            return
        lines.append(line)
        core.atomic_write_text(target, "\n".join(lines) + "\n", newline="\n")


def was_saved_here(path: Path, digest: str | None = None) -> bool:
    """Return ``True`` iff the archive's current SHA-256 is recorded in `mdz-saved.txt`."""
    return _is_noted(SAVED_FILE, path, digest)


def may_edit(path: Path) -> bool:
    """Whether the archive opens for editing: saved on this computer, or a foreign one that the person chose to edit, unchanged since."""
    return not is_foreign(path)[0] or _is_noted(EDITED_FILE, path)


def _is_noted(name: str, path: Path, digest: str | None = None) -> bool:
    if _is_isolated():
        return False
    target = core.config_root() / name
    try:
        content = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    wanted = digest if digest is not None else archive_digest(Path(path))
    for line in content.splitlines():
        recorded, sep, _name = line.strip().partition(" ")
        if sep and recorded == wanted:
            return True
    return False


def is_foreign(path: Path) -> tuple[bool, str]:
    """Classify an `.mdz` archive as foreign or locally saved. Quarantine marks always win."""
    mark = has_system_mark(path)
    if mark:
        return True, mark
    if was_saved_here(path):
        return False, "saved-here"
    if is_blank(path):
        return False, "blank"
    return True, "not-saved-here"


def is_blank(path: Path) -> bool:
    """Whether the archive is an empty document and nothing else, as the Explorer's New makes one: one Markdown text without a byte, and exactly the
    manifest that pdfmd writes for it. It goes by the content alone, never by the file's name or place."""
    from .route import limits
    from .writer import HOMEPAGE

    try:
        found = read(path, limits())
        texts = [name for name in found.files if name != NAME]
        if len(texts) != 1 or NAME not in found.files or len(found.files) != 2 or found.links or found.folders:
            return False
        name = texts[0]
        if "/" in name or not name.endswith(".md") or found.files[name].file_size or read_file(found, name):
            return False
        manifest = json.loads(read_file(found, NAME))
        spec, version = manifest["spec"]["version"], manifest["pdfmd"]["pdfmdVersion"]
        made = {"application": {"name": "pdfmd", "version": version, "url": HOMEPAGE}}
        if manifest.get("producer", made) != made:          # an older pdfmd did not write it
            return False
        manifest.pop("producer", None)
    except (MdzError, OSError, ValueError, KeyError, TypeError, RecursionError):
        return False
    return isinstance(spec, str) and isinstance(version, str) and manifest == {
        "spec": {"version": spec}, "mode": "document", "entryPoint": name,
        "pdfmd": {"layout": 1, "main": name, "documents": [], "generated": {}, "pdfmdVersion": version}}


def _load_trusted_map(target: Path) -> dict:
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def is_trusted_code(path: Path, digest: str) -> bool:
    """Return ``True`` iff ``path`` (resolved) is stored in `trusted-mdz.json` with exact ``code_hash == digest``."""
    if _is_isolated():
        return False
    key = str(Path(path).resolve())
    data = _load_trusted_map(_trusted_path())
    entry = data.get(key)
    return isinstance(entry, dict) and entry.get("code_hash") == digest


def trusted_bytes(path: Path, items: list[CodeItem]) -> set[str] | None:
    """The SHA-256 of the code that the person let run for good, when the archive's code (``items``) is still the same; None when it is not."""
    if not is_trusted_code(path, code_digest(items)):
        return None
    if any(item.kind == "quarto" for item in items) and _load_trusted_map(_trusted_path()).get(str(Path(path).resolve()), {}).get("archive_hash") != archive_digest(path):
        return None                                 # Quarto's own settings name more programs than the question lists: only the very same archive runs unasked
    shown = _load_trusted_map(_trusted_path()).get(str(Path(path).resolve()), {}).get("sha256")
    return {item.sha256 for item in items} if shown is None else {str(digest) for digest in shown} if isinstance(shown, list) else set()


def remember_trust(path: Path, digest: str, arc_digest: str, files: list[str], shown=None) -> None:
    """Persist per-archive trust bound to ``digest`` (the code digest) in `trusted-mdz.json`. ``shown``: the SHA-256 of each file that the person was shown,
    when that is not just the code which ``digest`` stands for."""
    if _is_isolated():
        return
    key = str(Path(path).resolve())
    root = core.config_root()
    target = root / TRUSTED_FILE
    with _lock_store(root):
        data = _load_trusted_map(target)
        data[key] = {"code_hash": digest, "archive_hash": arc_digest, "files": list(files), **({} if shown is None else {"sha256": sorted(shown)})}
        core.atomic_write_text(target, json.dumps(data, indent=2, sort_keys=True) + "\n", newline="\n")


def forget_trust(path: Path) -> bool:
    """Remove any remembered trust entry for ``path`` (resolved). Returns ``True`` if an entry was removed."""
    if _is_isolated():
        return False
    key = str(Path(path).resolve())
    root = core.config_root()
    if not root.exists():
        return False
    target = root / TRUSTED_FILE
    with _lock_store(root):
        data = _load_trusted_map(target)
        if key not in data:
            return False
        del data[key]
        core.atomic_write_text(target, json.dumps(data, indent=2, sort_keys=True) + "\n", newline="\n")
        return True


def what_it_can_do(items: list[CodeItem]) -> str:
    """What the reader says yes to, in one or two sentences."""
    said = []
    if any(item.kind != "latex" for item in items):
        said.append("Code can do whatever you can do on this computer.")
    if any(item.kind == "latex" for item in items):
        said.append("LaTeX can read any of your files and put it into the result.")
    return " ".join(said)


def _foreign_label(reason: str) -> str:
    if reason == "not-saved-here":
        return "not saved on this computer"
    return reason


def decide_trust(
    path: Path,
    found: Archive,
    manifest: Manifest,
    entry: str,
    args,
    *,
    input_fn=None,
    interactive: bool | None = None,
) -> TrustDecision:
    """Decide whether code inside ``found`` may run, prompting on an interactive terminal when needed."""
    if getattr(args, "trust_embedded", False):
        return TrustDecision(allowed=True, reason="flag", items=[], code_hash="", foreign_reason="")

    items = inspect_code(found, manifest, entry)
    if not items:
        return TrustDecision(allowed=False, reason="no-code", items=[], code_hash="", foreign_reason="")

    digest = code_digest(items)
    foreign, foreign_reason = is_foreign(path)
    if not foreign:
        return TrustDecision(allowed=True, reason="saved-here", items=items, code_hash=digest, foreign_reason=foreign_reason)

    trusted = trusted_bytes(path, items)
    if trusted is not None and {item.sha256 for item in items} <= trusted:
        emit("note", "mdz-trust-remembered", f"NOTE  {core.display_path(path)}: running remembered code ({len(items)} file(s), matching hash)",
             source=path)
        return TrustDecision(allowed=True, reason="remembered", items=items, code_hash=digest, foreign_reason=foreign_reason)

    if interactive is None:
        is_tty = bool(sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("PDFMD_NO_PROMPT"))
    else:
        is_tty = bool(interactive)

    if not is_tty:
        return TrustDecision(allowed=False, reason="non-tty", items=items, code_hash=digest, foreign_reason=foreign_reason)

    shown = visible(core.display_path(path))
    print(f"\n{shown} is treated as foreign ({_foreign_label(foreign_reason)}). Until you allow it, this is left out:", file=sys.stderr)
    for item in items:
        print(f"  [{'LaTeX' if item.kind == 'latex' else item.kind}] {visible(item.path)}: {item.preview}", file=sys.stderr)
    print(f"{what_it_can_do(items)} Allow it only when you trust who sent the file.", file=sys.stderr)
    prompt = "Allow it? [y] once / [a] always for this file / [n] no [n]: "
    try:
        if input_fn is not None:
            answer = input_fn(prompt)
        else:
            sys.stderr.write(prompt)
            sys.stderr.flush()
            answer = input()
    except (EOFError, KeyboardInterrupt):
        print("", file=sys.stderr)
        answer = ""

    choice = (answer or "").strip().casefold()
    if choice in ("y", "yes"):
        return TrustDecision(allowed=True, reason="once", items=items, code_hash=digest, foreign_reason=foreign_reason)
    if choice in ("a", "always"):
        remember_trust(path, digest, archive_digest(path), [item.path for item in items])
        return TrustDecision(allowed=True, reason="always", items=items, code_hash=digest, foreign_reason=foreign_reason)

    emit("note", "mdz-trust-declined", f"NOTE  {shown}: declined, so it is built without that", source=path)
    return TrustDecision(allowed=False, reason="declined", items=items, code_hash=digest, foreign_reason=foreign_reason)
