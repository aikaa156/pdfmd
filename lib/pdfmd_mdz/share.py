"""Save an `.mdz` archive for sharing with choice rows, delta persistence and isolated build check.

Implements Step 3b of `docs/design/mdz.md` (§4 "What goes in" and "The choice for a shared copy").
Reuses `pdfmd_mdz.writer.write_mdz()` for manifest merging, TOC generation, sidecar packing,
atomic writing and read-back verification. Strips `share:` from the archived `.pdfmd/config.yaml`
(omitting the file if `share:` was its only key) so a shared copy never reveals what was left out.
"""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import pdfmd_attach
from pdfmd_base import UsageError, core, emit_json_report
from pdfmd_base.markdown import EMPTY_FLOW_KEY_RE, EMPTY_KEY_RE, PANDOC_READS, SURROGATES_RE, _yaml_events
from pdfmd_log import emit
from pdfmd_yaml_support import safe_load_settings

from . import ALLOWED, CHECKED, FOREIGN, HELD, SUFFIX
from .container import MdzError, read, read_file
from .kits import FOLDER as KITS, LICENCES, PackedKit, in_short, licences_of, outside_kits
from .manifest import MARKDOWN, NAME, parse
from .route import PICTURES, RUN_NAMES, entry_of, limits, readable, runs_by_itself
from .trust import CodeItem, inspect_code
from .writer import (
    CONTENTS_PAGES,
    SKIP_DIRS,
    SKIP_NAMES,
    _collect_external_used,
    _effective_metadata,
    _find_sibling_files,
    _is_relative_to,
    is_working_file,
    levels_up,
    _load_existing_manifest,
    project_walk,
    _recorded_pages,
    _same_path,
    contents_page,
    needs_contents,
    write_mdz,
)
from .yaml_block import said, with_block

DEFAULT_SHARE_EXCLUDE: tuple[str, ...] = (
    ".backups",
    "*.hst",
    "*.bak",
    ".claude",
    ".gemini",
    ".cursor",
    ".codex",
    ".windsurf",
    ".aider",
    ".aider*",
    "CLAUDE.md",
    "GEMINI.md",
    "AGENTS.md",
)

LICENCE_LINE_RE = re.compile(
    r"\b(?:licen[cs]e|lppl|mit|gpl|lgpl|agpl|bsd|apache|cc[ -]?by|public domain)\b",
    re.IGNORECASE,
)
LICENCE_SCAN_LINES = 40
KIT_LICENCE_NOTE = "No licence file was found for it."
LICENCE_NOTE = "Package licence compliance is the sender's responsibility."
CODE_NOTE = "it holds code ({names}): whoever opens it is asked before it runs"
NO_OPENED_LIST_NOTE = "No engine opened-file list from the last build; text references alone are used."
HISTORY_SUFFIXES = (".hst",)
BACKUP_SUFFIXES = (".bak",)
IMAGE_SUFFIXES = frozenset(p.casefold() for p in PICTURES) | frozenset({".avif", ".heic"})
PDF_BUILD_CHECK_TIMEOUT = 600
SEARCH_PATHS = ("TEXINPUTS", "BIBINPUTS", "BSTINPUTS")      # where TeX looks for a person's own files; also with a program's name (TEXINPUTS_xelatex)
NOT_FOUND = ("-missing", "-unreadable", "-unresolved", "-unsupported")  # ids of warnings about something lost or not found
LOST_IDS = frozenset({"raw-latex-left-out"})                       # exact warning ids that report dropped content
OWN_FONTS = frozenset({"preferred-font-missing", "mono-font-missing", "main-font-missing"})      # pdfmd's default fonts, which this computer lacks: nobody chose them
LOCAL_PATH_RE = re.compile(r"(?<![\w.])(?:[A-Za-z]:)?[/\\][^\s:;,'\"]+")      # from the root of the disk
RESERVED_ROWS = frozenset({"pictures", "history", "backups", "newest-pdf", "parts", "comments"})      # the rows that every project has
ROW_VALUES = {"pictures": ("all", "used", "none"), "parts": ("as-is", "joined")}       # those that are more than in and out
BESIDE = "./"           # the row of the files beside the document: no folder can have this name


@dataclass
class ShareRow:
    name: str
    kind: str
    default: str
    choice: str
    options: tuple[str, ...]
    size_bytes: int = 0
    files: tuple[str, ...] = ()
    left_out: tuple[str, ...] = ()      # those of `files` that do not go in now: of a folder, the parts, the history, the backups
    always: tuple[str, ...] = ()        # those that cannot be left out: the document itself, and `made`
    made: tuple[str, ...] = ()          # the page of contents that the copy has and the project has not
    note: str = ""
    licence: str = ""

    def to_dict(self) -> dict:
        item = {
            "name": self.name,
            "kind": self.kind,
            "default": self.default,
            "choice": self.choice,
            "options": list(self.options),
            "size_bytes": self.size_bytes,
            "files": list(self.files),
        }
        if self.kind == "folder":
            item["left_out"] = list(self.left_out)
            item["always"] = list(self.always)
        if self.kind in ("parts", "history", "backups"):
            item["left_out"] = list(self.left_out)
        if self.made:
            item["made"] = list(self.made)
        if self.note:
            item["note"] = self.note
        if self.licence:
            item["licence"] = self.licence
        return item


@dataclass
class SharePlan:
    source: Path
    base: Path
    output: Path | None
    rows: list[ShareRow]
    total_bytes: int
    excluded_used: list[str]
    warnings: list[str]
    deltas: dict
    parts: list[Path] = field(default_factory=list)
    metadata_files: list[Path] = field(default_factory=list)
    no_auto: list[str] | None = None
    pandoc_options: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    newest_pdf: Path | None = None
    exclude_patterns: tuple[str, ...] = DEFAULT_SHARE_EXCLUDE
    whole: bool = False                                 # `--share-whole`: the person's own copy, as `-o FILE.mdz` writes it
    pictures_mode: str = "all"
    parts_mode: str = "as-is"
    comments_mode: str = "in"
    history_mode: str = "out"
    backups_mode: str = "out"
    newest_pdf_mode: str = "in"
    included_project_rels: set[str] = field(default_factory=set)
    excluded_project_rels: set[str] = field(default_factory=set)
    included_siblings: list[Path] = field(default_factory=list)
    excluded_siblings: list[Path] = field(default_factory=list)
    included_used_paths: list[Path] = field(default_factory=list)
    excluded_used_paths: list[Path] = field(default_factory=list)
    kits: list[PackedKit] = field(default_factory=list)                   # those that go in, with their files
    kit_needs: set[str] = field(default_factory=set)    # the packages that they load: their licence files go in too
    kit_used_paths: list[Path] = field(default_factory=list)            # files of the document that lie in such a kit
    package_deps: dict[str, list[dict]] = field(default_factory=dict)
    selected_packages: set[str] = field(default_factory=set)
    archive_root: Path | None = None
    root_prefix: str = ""
    kept_raw: dict = field(default_factory=dict)
    unreadable_settings: list[tuple[str, str]] = field(default_factory=list)
    code: list[str] = field(default_factory=list)       # the files that go in and that a build runs: whoever opens the copy is asked before they do


@dataclass
class VerifyResult:
    ok: bool
    message: str
    pages: int | None = None
    skipped: bool = False


def share_exclude_patterns(source: Path, metadata_files: list[Path] | None = None) -> tuple[str, ...]:
    """Effective `options.mdz-share-exclude` pattern tuple."""
    opts = core.config_options(source)
    raw = opts.get("mdz-share-exclude")
    if raw is None:
        return DEFAULT_SHARE_EXCLUDE
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
        return tuple(items)
    if isinstance(raw, (list, tuple)):
        items = [str(part).strip() for part in raw if str(part).strip()]
        return tuple(items)
    return DEFAULT_SHARE_EXCLUDE


def _matches_exclude(rel_posix: str, patterns: tuple[str, ...]) -> bool:
    parts = rel_posix.split("/")
    name = parts[-1]
    for pattern in patterns:
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(rel_posix, pattern):
            return True
        if any(fnmatch.fnmatch(part, pattern) for part in parts):
            return True
    return False


def _is_history_rel(rel_posix: str) -> bool:
    return rel_posix.casefold().endswith(HISTORY_SUFFIXES)


def _is_backup_rel(rel_posix: str) -> bool:
    if _is_history_rel(rel_posix):
        return False
    parts = rel_posix.split("/")
    return parts[0] == ".backups" or rel_posix.casefold().endswith(BACKUP_SUFFIXES)


def _is_picture_rel(rel_posix: str, newest_pdf_rel: str | None) -> bool:
    if newest_pdf_rel is not None and rel_posix == newest_pdf_rel:
        return False
    return Path(rel_posix).suffix.casefold() in IMAGE_SUFFIXES


def extract_licence(path: Path) -> str:
    """First licence-like header comment line within the first 40 lines of a TeX package."""
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
            for _ in range(LICENCE_SCAN_LINES):
                line = handle.readline()
                if not line:
                    break
                stripped = line.lstrip()
                if not stripped.startswith("%"):
                    continue
                cleaned = stripped.lstrip("%").strip()
                if cleaned and LICENCE_LINE_RE.search(cleaned):
                    return cleaned
    except OSError:
        return ""
    return ""


def _load_kept_deltas(base: Path) -> dict:
    cfg_path = base / ".pdfmd" / "config.yaml"
    if not cfg_path.is_file() or core.yaml is None:
        return {}
    try:
        data = safe_load_settings(core.yaml, cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, core.yaml.YAMLError):
        return {}
    if not isinstance(data, dict):
        return {}
    share = data.get("share")
    return share if isinstance(share, dict) else {}


def _strip_share_key_from_config(payload: bytes) -> bytes | None:
    """Remove `share:` from `.pdfmd/config.yaml` bytes; return None if nothing remains."""
    if core.yaml is None:
        return payload
    try:
        data = safe_load_settings(core.yaml, payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, core.yaml.YAMLError):
        return payload
    if not isinstance(data, dict):
        return payload
    if "share" not in data:
        return payload
    cleaned = dict(data)
    cleaned.pop("share", None)
    if not cleaned:
        return None
    dumped = core.yaml.safe_dump(cleaned, allow_unicode=True, sort_keys=False)
    return dumped.encode("utf-8")


def _parse_toggle(token: str) -> tuple[str, str | None]:
    """Parse `name`, `name=value`, or `name:value` (preserving `outside:`/`package:`/`kit:` prefixes). Only `pictures` and `parts` have a value, and only the ones they
    know: `a=b.png` is a file and `pictures=x` can be a folder."""
    raw = token.strip()
    for sign in ("=", ":"):
        key, found, value = raw.partition(sign)
        if found and value.strip() in ROW_VALUES.get(key.strip(), ()):
            return key.strip(), value.strip()
    return raw, None


def _like_a_row(name: str) -> bool:
    """Whether the name of a file or folder means something else as a choice: a row, a mode, a file from outside, a package or a kit."""
    return name in RESERVED_ROWS or name == "outside" or name.startswith(("outside:", "package:", "kit:")) or _parse_toggle(name)[1] is not None


def _file_word(rel: str) -> str:
    """What a file of the project is called in a choice: its path, with `./` before one that would be read as something else."""
    return f"./{rel}" if _like_a_row(rel) else rel


def _is_project_settings_file(rel: str, full_abs: Path, metadata_abs: set[Path]) -> tuple[bool, bool]:
    """Return `(is_settings, is_config)` for a project file relative path."""
    parts = rel.casefold().split("/")
    name = parts[-1]
    parent = parts[-2] if len(parts) >= 2 else ""
    if parent == ".pdfmd" and name == "config.yaml":
        return True, True
    if parent == ".pdfmd" and name in ("metadata.yaml", "metadata.yml"):
        return True, False
    if name in ("metadata.yaml", "metadata.yml") or full_abs in metadata_abs:
        return True, False
    return False, False


_AFTER_DOC_END_RE = re.compile(r"(?m)^\.\.\.[ \t]*\r?\n(?=[ \t]*[^-#.\s])")


def _pandoc_yaml_error(text: str) -> str | None:
    """Return a short reason if Pandoc would refuse metadata YAML ``text``, else None.

    Allows unknown tags (such as ``!expr``), multiple YAML documents, and duplicate anchors;
    rejects syntax errors, deep recursion, mapping/list keys, undefined aliases, duplicate keys
    (except ``<<``), and a first document whose root is neither a mapping nor null.
    """
    if core.yaml is None:
        return None
    yaml = core.yaml
    plain = SURROGATES_RE.sub(r"\1x", text.translate(PANDOC_READS))
    named = EMPTY_KEY_RE.sub(r'\1"":', plain)
    flow_named = EMPTY_FLOW_KEY_RE.sub(r"\1~ : ", named)
    candidates: list[str] = []
    for base in (text, plain, named, flow_named):
        for variant in (base, _AFTER_DOC_END_RE.sub("...\n---\n", base)):
            if variant not in candidates:
                candidates.append(variant)
    first_error: str | None = None
    for candidate in candidates:
        doc_count = 0
        need_doc_root = False
        anchors: set[str | None] = set()
        first_keys: dict[tuple[int, str], int] = {}
        problem: str | None = None
        try:
            for event, is_key, mapping in _yaml_events(yaml, candidate):
                if isinstance(event, yaml.DocumentStartEvent):
                    doc_count += 1
                    need_doc_root = doc_count == 1
                    anchors.clear()
                    continue
                is_node = isinstance(event, yaml.NodeEvent)
                if need_doc_root and is_node:
                    need_doc_root = False
                    is_null = (
                        isinstance(event, yaml.ScalarEvent)
                        and event.style is None
                        and event.value in ("", "~", "null", "Null", "NULL")
                    )
                    if not isinstance(event, yaml.MappingStartEvent) and not is_null:
                        problem = "expected a mapping of settings"
                        break
                if is_key and isinstance(event, yaml.CollectionStartEvent):
                    kind = "mapping" if isinstance(event, yaml.MappingStartEvent) else "list"
                    mark = getattr(event, "start_mark", None)
                    where = f" (line {mark.line + 1})" if mark is not None else ""
                    problem = f"found a {kind} in the place of a key{where}"
                    break
                if isinstance(event, yaml.AliasEvent) and event.anchor not in anchors:
                    mark = getattr(event, "start_mark", None)
                    where = f" (line {mark.line + 1})" if mark is not None else ""
                    problem = f"undefined alias {event.anchor!r}{where}"
                    break
                if is_node:
                    anchors.add(getattr(event, "anchor", None))
                if is_key and isinstance(event, yaml.ScalarEvent) and event.value != "<<":
                    line = event.start_mark.line + 1
                    if (mapping, event.value) in first_keys:
                        problem = f"duplicate key {event.value!r} (line {line}, first in line {first_keys[mapping, event.value]})"
                        break
                    first_keys[mapping, event.value] = line
        except yaml.YAMLError as error:
            problem = said(error)
        except RecursionError:
            problem = "it refers to itself, or is nested too deeply"
        if problem is None:
            return None
        if first_error is None:
            first_error = problem
    return first_error


def _settings_read_error(path: Path, *, is_config: bool) -> str | None:
    """Return a short reason if settings file ``path`` cannot be read, else None.

    ``.pdfmd/config.yaml`` is read by pdfmd (strict YAML mapping); metadata files are read by
    Pandoc, so tags such as ``!expr`` and multiple YAML documents stay allowed while syntax
    errors, non-mapping first documents, undefined aliases, and duplicate keys are rejected.
    """
    try:
        raw = path.read_bytes()
    except OSError as error:
        return error.strerror or str(error)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "it is not UTF-8 text"
    if core.yaml is None:
        return None
    if not is_config:
        return _pandoc_yaml_error(text)
    try:
        data = safe_load_settings(core.yaml, text)
    except core.yaml.YAMLError as error:
        return said(error)
    except RecursionError:
        return "it refers to itself, or is nested too deeply"
    if data is not None and not isinstance(data, dict):
        return "expected a mapping of settings"
    return None


def _unreadable_warning(rel: str, reason: str) -> str:
    return f"{rel} cannot be read ({reason}) and is left out of the shared copy"


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _collect_project_files(base: Path, output: Path | None) -> tuple[list[tuple[str, Path, int]], list[str]]:
    """All packable project files `(rel_posix, full_path, size)` and top-level folders."""
    files: list[tuple[str, Path, int]] = []
    top_folders: set[str] = set()
    for folder_path, folders, filenames in project_walk(base):
        if folder_path == base:
            top_folders.update(folders)
        for filename in filenames:
            if filename.casefold() in SKIP_NAMES or is_working_file(filename):
                continue
            if filename.lower().endswith(pdfmd_attach.BUNDLE_SKIP_SUFFIXES):
                continue
            full = folder_path / filename
            if output is not None and _same_path(full, output):
                continue
            if full.is_symlink() and not full.exists():
                continue
            rel = Path(os.path.relpath(full, base)).as_posix()
            if rel == "manifest.json":
                continue
            files.append((rel, full, _file_size(full)))
            if "/" in rel:
                top_folders.add(rel.split("/", 1)[0])
    return files, sorted(top_folders)


def _referenced_and_opened(
    source: Path,
    parts: list[Path],
    base: Path,
    output: Path | None,
    metadata_files: list[Path],
    no_auto: list[str] | None,
    pandoc_options: list[str] | tuple[str, ...],
) -> tuple[set[Path], set[Path], bool]:
    """(referenced_or_opened_files, opened_tex_tree_files, has_engine_opened_list)."""
    preambles: list[Path] = []
    try:
        preambles = core.document_preambles(source, list(pandoc_options), no_auto, metadata_files)
    except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
        preambles = []
    dummy_out = output if output is not None else source.with_suffix(SUFFIX)
    found, outside = pdfmd_attach.bundle_files(
        source,
        parts,
        preambles,
        "referenced",
        set(),
        dummy_out,
        [],
        base=base,
        reach=pdfmd_attach.bundle_reach(base),
        metadata_files=metadata_files,
    )
    used: set[Path] = {Path(os.path.abspath(p)) for p in found}
    for raw in outside:
        cand = Path(os.path.abspath(raw))
        if cand.is_file():
            used.add(cand)
    # Also scan direct Markdown image references in case bundle_files skipped an extension/path
    for doc in (source, *parts):
        if doc.suffix.lower() not in MARKDOWN:
            continue
        try:
            text = core.strip_markdown_comments(doc.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue
        for match in core.IMAGE_REF_RE.finditer(text):
            raw = match.group(1) or match.group(2)
            if not raw or raw.startswith(("http://", "https://", "data:", "mailto:", "#")):
                continue
            cleaned = raw.split("#", 1)[0].split("?", 1)[0]
            cand = Path(os.path.abspath(doc.parent / cleaned))
            if cand.is_file():
                used.add(cand)
            else:
                cand_base = Path(os.path.abspath(base / cleaned))
                if cand_base.is_file():
                    used.add(cand_base)

    has_opened = core.BUILD.get("read") is not None
    opened_tree: set[Path] = set()
    if has_opened:
        try:
            from pdfmd_attach.opened import opened_files

            mine, tree = opened_files(source, base)
            for item in mine:
                used.add(Path(os.path.abspath(item)))
            for item in tree:
                opened_tree.add(Path(os.path.abspath(item)))
        except (ImportError, OSError, RuntimeError, ValueError):
            pass
    return used, opened_tree, has_opened


def _packed_tex(base: Path) -> Path | None:
    """The folder of the packages that came in the opened archive whose working folder ``base`` is (`route.unpack_build_layout`)."""
    for above in base.parents:
        if above.name == "above" and above.parent.name == "mdz":
            packed = above.parent.parent / "tex"
            return packed if packed.is_dir() else None
    return None


def _discover_packages(
    source: Path,
    parts: list[Path],
    base: Path,
    metadata_files: list[Path],
    no_auto: list[str] | None,
    pandoc_options: list[str] | tuple[str, ...],
    meta: dict,
    opened_tree: set[Path],
    kits: list[PackedKit] = (),
) -> tuple[dict[str, list[dict]], set[str], set[str], set[str]]:
    """Personal TeX packages loaded or named by the build, mapped by stem -> list of dep dicts, those that go in at first, those that the build uses, and those that
    ``kits`` need, which go in at first too. The files of these kits are no packages of their own."""
    enabled, named = pdfmd_attach.bundle_package_names(source, metadata_files)
    named_set = {Path(pkg).stem for pkg in named} if named else set()

    preambles: list[Path] = []
    try:
        preambles = core.document_preambles(source, list(pandoc_options), no_auto, metadata_files)
    except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
        preambles = []
    scan_sources = [*preambles]
    if source.suffix.lower() in pdfmd_attach.TEX_SOURCE_SUFFIXES:
        scan_sources.append(source)
    extra_texts: list[str] = []
    header_text = core.header_includes_text(meta.get("header-includes"))
    if header_text:
        extra_texts.append(header_text)
    try:
        from pdfmd_tex.references import markdown_tex

        for item in (source, *parts):
            if item.suffix.lower() in MARKDOWN:
                extra_texts.append(markdown_tex(item.read_text(encoding="utf-8-sig", errors="replace")))
    except OSError:
        pass

    all_deps: list[dict] = []
    seen_paths: set[Path] = set()

    def record(dep: dict) -> None:
        resolved = dep["path"].resolve()
        if resolved in seen_paths or _is_relative_to(resolved, base) or any(kit.holds(resolved) for kit in kits):
            return
        seen_paths.add(resolved)
        all_deps.append(dep)

    for dep in pdfmd_attach.tex_tree_dependencies([path for kit in kits for name, path in kit.files.items() if path.suffix.casefold() in (".sty", ".cls")],
                                                  [f"\\usepackage{{{name}}}" for kit in kits for name in kit.dependencies], base):
        record(dep)
    needed = set(seen_paths)
    for dep in pdfmd_attach.tex_tree_dependencies(scan_sources, extra_texts, base, include_local=False):
        record(dep)
    from_text = set(seen_paths)

    # Also include explicitly named bundle-packages even if not directly scanned
    for pkg in named:
        candidates = (pkg,) if Path(pkg).suffix else (pkg, f"{pkg}.sty", f"{pkg}.cls", f"{pkg}.tex")
        hit = next((found for found in (pdfmd_attach.find_in_tex_tree(c) for c in candidates) if found is not None), None)
        if hit is not None:
            kind = {".sty": "package", ".cls": "class"}.get(hit.suffix.lower(), "input")
            try:
                raw = hit.read_bytes()
            except OSError:
                continue
            record({
                "name": hit.name,
                "kind": kind,
                "path": hit,
                "version": None,
                "sha256": hashlib.sha256(raw).hexdigest(),
            })

    # Include any personal TeX tree files reported by the last build's recorder
    for item in sorted(opened_tree):
        if item.suffix.lower() in (".sty", ".cls", ".tex") and item.is_file():
            kind = {".sty": "package", ".cls": "class"}.get(item.suffix.lower(), "input")
            try:
                raw = item.read_bytes()
            except OSError:
                continue
            record({
                "name": item.name,
                "kind": kind,
                "path": item,
                "version": None,
                "sha256": hashlib.sha256(raw).hexdigest(),
            })

    by_stem: dict[str, list[dict]] = {}
    for dep in all_deps:
        if dep["kind"] in ("package", "class"):
            stem = Path(dep["name"]).stem
            bucket = by_stem.setdefault(stem, [])
            bucket.append(dep)
            for comp in pdfmd_attach.package_companions([dep], base):
                bucket.append(comp)
            try:
                content = dep["path"].read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                content = ""
            for graphic in pdfmd_attach.graphics_named_in(content):
                try:
                    graw = graphic.read_bytes()
                except OSError:
                    continue
                bucket.append({
                    "name": graphic.name,
                    "kind": "graphic",
                    "path": graphic,
                    "version": None,
                    "sha256": hashlib.sha256(graw).hexdigest(),
                })

    default_in: set[str] = set()
    if enabled:
        if named:
            default_in = {stem for stem in by_stem if stem in named_set}
        else:
            default_in = set(by_stem)
    needs = {stem for stem, deps in by_stem.items() if any(dep["path"].resolve() in needed for dep in deps if dep["kind"] in ("package", "class"))}
    default_in |= needs
    packed = _packed_tex(base)
    loaded = from_text | {path.resolve() for path in opened_tree}
    used: set[str] = set()
    for stem, deps in by_stem.items():
        mine = [dep["path"].resolve() for dep in deps if dep["kind"] in ("package", "class")]
        if loaded.intersection(mine):
            used.add(stem)
            if packed is not None and any(_is_relative_to(path, packed.resolve()) for path in mine):
                default_in.add(stem)                    # it travels with the archive already
    return by_stem, default_in, used, needs


def _resolve_context(source: Path, metadata_files, no_auto, parts):
    source = Path(os.path.abspath(source))
    if not source.is_file():
        raise UsageError(f"{source}: no such file")
    base = Path(os.path.abspath(source.parent))
    if no_auto is None:
        try:
            no_auto = core.effective_no_auto(source, None)
        except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
            no_auto = None
    if metadata_files is None:
        try:
            metadata_files = core.scaffold_metadata_files(source, None, no_auto=no_auto)
        except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
            metadata_files = []
    if parts is None:
        parts = []
        if source.suffix.lower() in MARKDOWN:
            try:
                plan = core.plan_scaffold(source, [], no_auto, None)
                if plan is not None and plan.scaffold.resolve() == source.resolve():
                    parts = list(plan.parts)
            except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
                parts = []
    return source, base, list(parts), list(metadata_files), no_auto


def _external_used_paths(
    source: Path,
    base: Path,
    metadata_files: list[Path],
    pandoc_options: list[str] | tuple[str, ...],
) -> list[tuple[str, Path]]:
    """List `(display_name, resolved_path)` for external bibliography/CSL/reference-doc files."""
    # Re-use writer's resolver by running with an empty archive map.
    _pandoc, used_entries, used_meta = _collect_external_used(
        source, base, metadata_files, pandoc_options, {},
    )
    if not used_entries:
        return []
    # Match each used_entry back to its resolved Path via byte comparison + candidate order
    from pdfmd_config.pandoc_defaults import option_values

    data_dir = None
    try:
        from pdfmd_engines import tools as engine_tools

        data_dir = engine_tools.pandoc_user_data_dir()
    except (ImportError, OSError, subprocess.SubprocessError):
        data_dir = None
    cwd = base
    try:
        cwd = core.metadata_cwd(metadata_files, base)
    except (OSError, RuntimeError, ValueError):
        cwd = base

    raw_cands: list[tuple[str, str, Path]] = []

    def add(kind: str, val, origin: Path) -> None:
        if isinstance(val, str) and val.strip():
            raw_cands.append((kind, val.strip(), origin))
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    raw_cands.append((kind, item.strip(), origin))

    front: dict = {}
    if source.suffix.lower() in (".md", ".markdown", ".qmd"):
        try:
            front = core.front_matter_dict(source.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            front = {}
    for key, kind in (("bibliography", "bibliography"), ("csl", "csl"), ("reference-doc", "referenceDoc")):
        add(kind, front.get(key), base)
    fopts = front.get("pdfmd-options")
    if isinstance(fopts, dict) and isinstance(fopts.get("office"), dict):
        add("referenceDoc", fopts["office"].get("reference-doc"), base)
    for flag, kind in (("--bibliography", "bibliography"), ("--csl", "csl"), ("--reference-doc", "referenceDoc")):
        for value in option_values(list(pandoc_options), flag):
            add(kind, value, Path.cwd())
    for mpath in (core.metadata_files_by_priority(list(metadata_files)) if metadata_files else []):
        mdata = core.metadata_file_yaml(mpath)
        add("bibliography", mdata.get("bibliography"), mpath.parent)
        add("csl", mdata.get("csl"), mpath.parent)
        add("referenceDoc", mdata.get("reference-doc"), mpath.parent)
        mopts = mdata.get("pdfmd-options")
        if isinstance(mopts, dict) and isinstance(mopts.get("office"), dict):
            add("referenceDoc", mopts["office"].get("reference-doc"), mpath.parent)

    result: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for kind, raw, origin in raw_cands:
        if raw.startswith(("http://", "https://", "data:", "mailto:")):
            continue
        p = Path(raw).expanduser()
        names = [p]
        if kind == "csl" and not p.suffix:
            names.append(Path(raw + ".csl").expanduser())
        dirs = [origin, base, cwd]
        if data_dir is not None:
            if kind == "csl":
                dirs.extend((data_dir / "csl", data_dir))
            elif kind == "referenceDoc":
                dirs.extend((data_dir / "templates", data_dir))
            else:
                dirs.append(data_dir)
        hit = None
        for cand in names:
            if cand.is_absolute():
                if cand.is_file():
                    hit = cand.resolve()
                    break
            else:
                for d in dirs:
                    probe = d / cand
                    if probe.is_file():
                        hit = probe.resolve()
                        break
                if hit is not None:
                    break
        if hit is None or hit in seen or _is_relative_to(hit, base):
            continue
        seen.add(hit)
        result.append((hit.name, hit))
    # Keep only those that matched writer's external used entries
    expected_names = {info.get("name") for info in used_meta.values()}
    return [(name, path) for name, path in result if name in expected_names]


def _kit_choices(kits: list[PackedKit], kept, turned_on, turned_off, whole: bool) -> tuple[dict[str, str], dict[str, str]]:
    """(what is chosen for each kit, what it is at first). A copy of one's own names its kits; one that the opened archive brought travels on."""
    at_first = {kit.name: "in" if not whole or kit.brought else "out" for kit in kits}
    chosen = dict(at_first)
    if isinstance(kept, dict):
        chosen.update({name: state for name, state in kept.items() if name in chosen and state in ("in", "out")})
    for tokens, state in ((turned_on, "in"), (turned_off, "out")):
        chosen.update({name: state for token in tokens if (name := token.strip().removeprefix("kit:")) in chosen and token.strip().startswith("kit:")})
    return chosen, at_first


def plan_share(
    source: Path,
    *,
    share_with: list[str] | tuple[str, ...] = (),
    share_without: list[str] | tuple[str, ...] = (),
    output: Path | None = None,
    parts: list[Path] | None = None,
    metadata_files: list[Path] | None = None,
    no_auto: list[str] | None = None,
    pandoc_options: list[str] | tuple[str, ...] = (),
    keep_deltas: dict | None = None,
    whole: bool = False,
) -> SharePlan:
    """Build the share choice plan with rows, sizes, warnings and deltas. ``whole``: everything is in until somebody leaves it out; what is
    remembered or set for copies that others get does not count."""
    source, base, parts, metadata_files, no_auto = _resolve_context(source, metadata_files, no_auto, parts)
    output_abs = Path(os.path.abspath(output)) if output is not None else None
    meta = _effective_metadata(source, metadata_files)
    exclude_patterns = () if whole else share_exclude_patterns(source, metadata_files)
    kept = {} if whole else _load_kept_deltas(base) if keep_deltas is None else dict(keep_deltas)

    project_files, top_folders = _collect_project_files(base, output_abs)
    main_rel = source.name
    metadata_abs = {Path(os.path.abspath(p)) for p in metadata_files}
    unreadable_settings: dict[str, str] = {}
    for rel, full, _size in project_files:
        if rel == main_rel:
            continue
        is_settings, is_config = _is_project_settings_file(rel, Path(os.path.abspath(full)), metadata_abs)
        if not is_settings:
            continue
        reason = _settings_read_error(full, is_config=is_config)
        if reason is not None:
            unreadable_settings[rel] = reason
    top_folders = [folder for folder in top_folders if folder != ".backups"]        # its files are those of the rows for the history and the backups
    newest_pdf_cand = source.with_suffix(".pdf")
    newest_pdf = newest_pdf_cand if newest_pdf_cand.is_file() else None
    newest_pdf_rel = Path(os.path.relpath(newest_pdf, base)).as_posix() if newest_pdf is not None else None

    used_files, opened_tree, has_opened_list = _referenced_and_opened(
        source, parts, base, output_abs, metadata_files, no_auto, pandoc_options,
    )
    all_kits = outside_kits(source, base, metadata_files, no_auto, leave_out=lambda name: _matches_exclude(name, DEFAULT_SHARE_EXCLUDE))
    kit_choices, default_kits = _kit_choices(all_kits, kept.get("kits"), share_with, share_without, whole)
    kits = [kit for kit in all_kits if kit_choices[kit.name] == "in"]
    siblings, up = _find_sibling_files(
        source, parts, base, output_abs or source.with_suffix(SUFFIX), metadata_files, no_auto, pandoc_options,
    )
    kit_used_paths = [path for path in siblings if any(kit.holds(path) for kit in kits)]
    if kit_used_paths:
        siblings = [path for path in siblings if path not in kit_used_paths]
        up = levels_up(siblings, base)
    archive_root = base.parents[up - 1] if up else base
    root_prefix = base.relative_to(archive_root).as_posix() if up else ""
    sibling_labels: list[tuple[str, Path]] = []
    for sib in siblings:
        try:
            label = sib.relative_to(archive_root).as_posix()
        except ValueError:
            label = sib.name
        sibling_labels.append((label, sib))

    ext_used = _external_used_paths(source, base, metadata_files, pandoc_options)
    sibling_resolved = {Path(os.path.abspath(s)) for s in siblings}
    kit_used_paths += [path for _label, path in ext_used if any(kit.holds(path) for kit in kits)]
    ext_used_items = [(label, path) for label, path in ext_used if Path(os.path.abspath(path)) not in sibling_resolved and path not in kit_used_paths]

    pkg_deps, pkg_default_in, pkg_used, kit_needs = _discover_packages(
        source, parts, base, metadata_files, no_auto, pandoc_options, meta, opened_tree, kits,
    )

    # Defaults
    default_pictures = "all"
    default_history = default_backups = "in" if whole else "out"
    default_newest_pdf = "in"
    default_parts = "as-is"
    strip_set = core.resolve_strip_comments(source, metadata_files, default=False)
    default_comments = "out" if "markdown" in strip_set and not whole else "in"
    default_folders: dict[str, str] = {
        folder: ("out" if _matches_exclude(folder, exclude_patterns) else "in")
        for folder in top_folders
    }
    default_folders[BESIDE] = "in"
    default_outside: dict[str, str] = {}
    for label, _p in (*sibling_labels, *ext_used_items):
        default_outside[label] = "in"
    default_packages: dict[str, str] = {
        stem: ("in" if stem in pkg_default_in else "out")
        for stem in sorted(pkg_deps)
    }

    # Start from defaults, then apply kept deltas, then CLI --share-with / --share-without
    pictures_mode = default_pictures
    history_mode = default_history
    backups_mode = default_backups
    newest_pdf_mode = default_newest_pdf
    parts_mode = default_parts
    comments_mode = default_comments
    folder_choices = dict(default_folders)
    file_overrides: dict[str, str] = {}
    outside_choices = dict(default_outside)
    package_choices = dict(default_packages)

    if isinstance(kept.get("pictures"), str) and kept["pictures"] in ("all", "used", "none"):
        pictures_mode = kept["pictures"]
    if isinstance(kept.get("history"), str) and kept["history"] in ("in", "out"):
        history_mode = kept["history"]
    if isinstance(kept.get("backups"), str) and kept["backups"] in ("in", "out"):
        backups_mode = kept["backups"]
    if isinstance(kept.get("newest-pdf"), str) and kept["newest-pdf"] in ("in", "out"):
        newest_pdf_mode = kept["newest-pdf"]
    if isinstance(kept.get("parts"), str) and kept["parts"] in ("as-is", "joined"):
        parts_mode = kept["parts"]
    if isinstance(kept.get("comments"), str) and kept["comments"] in ("in", "out"):
        comments_mode = kept["comments"]
    if isinstance(kept.get("folders"), dict):
        if kept["folders"].get(".backups") == "in":        # until 3.36.24 the folder had a row of its own
            history_mode, backups_mode = kept.get("history", "in"), kept.get("backups", "in")
        for fname, val in kept["folders"].items():
            if fname in folder_choices and val in ("in", "out"):
                folder_choices[fname] = val
    if isinstance(kept.get("files"), dict):
        known_rels = {rel for rel, _f, _s in project_files}
        for rel, val in kept["files"].items():
            if rel in known_rels and rel != main_rel and val in ("in", "out"):
                file_overrides[rel] = val
    if isinstance(kept.get("outside"), dict):
        for label, val in kept["outside"].items():
            if label in outside_choices and val in ("in", "out"):
                outside_choices[label] = val
    if isinstance(kept.get("packages"), dict):
        for stem, val in kept["packages"].items():
            if stem in package_choices and val in ("in", "out"):
                package_choices[stem] = val

    known_rels = {rel for rel, _f, _s in project_files}
    outside_by_basename = {}
    for label in outside_choices:
        outside_by_basename.setdefault(Path(label).name, []).append(label)

    asked_files: dict[str, str] = {}            # single files that this request names: they count on top of its folders

    def choose_folder(folder: str, state: str) -> None:
        """A folder as a whole: what was remembered of single files in it is over."""
        if folder in folder_choices:
            folder_choices[folder] = state
        forget(lambda rel: (rel.partition("/")[0] if "/" in rel else BESIDE) == folder)

    def forget(belongs) -> None:
        for rel in [rel for rel in file_overrides if belongs(rel)]:
            del file_overrides[rel]

    def apply_toggle(token: str, turning_on: bool) -> None:
        nonlocal history_mode, backups_mode
        state = "in" if turning_on else "out"
        if token.strip() == BESIDE:
            choose_folder(BESIDE, state)
            return
        if token.startswith("./") or token.endswith("/") or not _like_a_row(token):
            exact = token[2:] if token.startswith("./") else token
            for name in (exact, exact.replace("\\", "/")):
                folder = name.rstrip("/")
                if folder == ".backups" and any(rel.startswith(".backups/") for rel in known_rels):
                    history_mode = backups_mode = state
                    choose_folder(folder, state)
                    return
                if folder in folder_choices:
                    choose_folder(folder, state)
                    return
                if name == main_rel:
                    if not turning_on:
                        raise UsageError(f"{main_rel} is the document itself: a copy without it cannot be made")
                    return
                if name in known_rels:
                    asked_files[name] = state
                    return
        key, val = _parse_toggle(token)
        if key == "pictures":
            nonlocal pictures_mode
            if val is not None:
                pictures_mode = val
            else:
                pictures_mode = "all" if turning_on else "none"
            return
        if key == "parts":
            nonlocal parts_mode
            if val is not None:
                parts_mode = val
            else:
                parts_mode = "joined" if turning_on else "as-is"
            return
        if key == "history":
            history_mode = state
            forget(_is_history_rel)
            return
        if key == "backups":
            backups_mode = state
            forget(_is_backup_rel)
            return
        if key == "newest-pdf":
            nonlocal newest_pdf_mode
            newest_pdf_mode = state
            return
        if key == "comments":
            nonlocal comments_mode
            comments_mode = state
            return
        if key.startswith("kit:"):
            return                              # chosen before the other rows, since they show what no kit holds
        if key == "outside":
            for label in outside_choices:
                outside_choices[label] = state
            return
        if key.startswith("outside:"):
            target = key[len("outside:"):]
            if target in outside_choices:
                outside_choices[target] = state
            elif target in outside_by_basename and len(outside_by_basename[target]) == 1:
                outside_choices[outside_by_basename[target][0]] = state
            return
        if key.startswith("package:"):
            target = key[len("package:"):]
            if target in package_choices:
                package_choices[target] = state
            return
        # A folder or file with blanks around it was found above: this is the word without them, else an outside label or a bare package name
        norm = key.replace("\\", "/").strip("/")
        if norm != token and (norm in folder_choices or norm in known_rels):
            apply_toggle(f"./{norm}", turning_on)
        elif norm in outside_choices:
            outside_choices[norm] = state
        elif norm in outside_by_basename and len(outside_by_basename[norm]) == 1:
            outside_choices[outside_by_basename[norm][0]] = state
        elif norm in package_choices:
            package_choices[norm] = state
        else:
            row = re.match("(pictures|parts) *[=:]", key)
            if row:
                raise UsageError(f"{row[1]} must be {', '.join(ROW_VALUES[row[1]][:-1])} or {ROW_VALUES[row[1]][-1]} (got {key!r})")
            # any other unknown name is passed over: a project changes after its choices were written down

    for token in share_with:
        apply_toggle(token, True)
    for token in share_without:
        apply_toggle(token, False)
    file_overrides.update(asked_files)

    # Resolve inclusion for every project file
    used_abs = {Path(os.path.abspath(p)) for p in used_files}
    part_abs = {Path(os.path.abspath(p)) for p in parts}

    included_project_rels: set[str] = set()
    excluded_project_rels: set[str] = set()
    file_sizes: dict[str, int] = {}
    history_files: list[str] = []
    backup_files: list[str] = []
    picture_files: list[str] = []
    folder_files: dict[str, list[str]] = {f: [] for f in top_folders}
    beside_files: list[str] = []
    newest_pdf_size = 0

    for rel, full, size in project_files:
        file_sizes[rel] = size
        full_abs = Path(os.path.abspath(full))
        if "/" in rel:
            top = rel.split("/", 1)[0]
            folder_files.setdefault(top, []).append(rel)
        elif not (rel == newest_pdf_rel or _is_history_rel(rel) or _is_backup_rel(rel) or full_abs in part_abs and rel != main_rel):
            beside_files.append(rel)

        # Determine inclusion
        if rel == main_rel:
            included = True
        elif rel in file_overrides:
            included = file_overrides[rel] == "in"
        elif rel in unreadable_settings:
            included = False
        elif newest_pdf_rel is not None and rel == newest_pdf_rel:
            included = newest_pdf_mode == "in"
            if included:
                newest_pdf_size = size
        elif _is_history_rel(rel):
            included = history_mode == "in"
        elif _is_backup_rel(rel):
            included = backups_mode == "in"
        else:
            top = rel.split("/", 1)[0] if "/" in rel else None if full_abs in part_abs else BESIDE
            if top is not None and folder_choices.get(top) == "out":
                included = False
            elif _matches_exclude(rel, exclude_patterns):
                included = False
            elif _is_picture_rel(rel, newest_pdf_rel):
                picture_files.append(rel)
                if pictures_mode == "all":
                    included = True
                elif pictures_mode == "used":
                    included = full_abs in used_abs
                else:
                    included = False
            else:
                included = True

        if _is_history_rel(rel):
            history_files.append(rel)
        elif _is_backup_rel(rel):
            backup_files.append(rel)

        # Track picture files even if their parent folder is currently out
        if _is_picture_rel(rel, newest_pdf_rel) and rel not in picture_files:
            picture_files.append(rel)

        if parts_mode == "joined" and full_abs in part_abs:
            # Parts are folded into the main document text rather than packed as separate files
            included = False

        if included:
            included_project_rels.add(rel)
        else:
            excluded_project_rels.add(rel)

    # Resolve outside files
    included_siblings: list[Path] = []
    excluded_siblings: list[Path] = []
    included_used_paths: list[Path] = []
    excluded_used_paths: list[Path] = []
    for label, sib in sibling_labels:
        if outside_choices.get(label, "in") == "in":
            included_siblings.append(sib)
        else:
            excluded_siblings.append(sib)
    for label, path in ext_used_items:
        if outside_choices.get(label, "in") == "in":
            included_used_paths.append(path)
        else:
            excluded_used_paths.append(path)

    selected_packages = {stem for stem, state in package_choices.items() if state == "in"}

    # The page of contents that the copy opens with, which only the copy has
    page_rel, page_size = None, 0
    if needs_contents(source, parts) and not (parts_mode == "joined" and parts):
        def prefixed(rel: str) -> str:
            return f"{root_prefix}/{rel}" if root_prefix else rel

        earlier, archived = _load_existing_manifest(base, output_abs)
        lying = {prefixed(rel): full.read_bytes() if rel in CONTENTS_PAGES and os.access(full, os.R_OK) else b"" for rel, full, _s in project_files if rel in included_project_rels}
        name, page, _made = contents_page(source, parts, base, meta, prefixed, lying, {prefixed(rel) for rel in excluded_project_rels}, _recorded_pages(earlier), archived)
        if name in lying:
            file_sizes[name[len(root_prefix) + 1:] if root_prefix else name] = len(page)
        else:
            page_rel, page_size = name[len(root_prefix) + 1:] if root_prefix else name, len(page)
    made = (_file_word(page_rel),) if page_rel else ()

    # Build rows
    rows: list[ShareRow] = []

    pic_included_size = sum(file_sizes[r] for r in picture_files if r in included_project_rels)
    pic_note = NO_OPENED_LIST_NOTE if (pictures_mode == "used" and not has_opened_list) else ""
    rows.append(ShareRow(
        name="pictures",
        kind="pictures",
        default=default_pictures,
        choice=pictures_mode,
        options=("all", "used", "none"),
        size_bytes=pic_included_size,
        files=tuple(sorted(picture_files)),
        note=pic_note,
    ))

    for folder in (BESIDE, *top_folders):
        f_rels = beside_files if folder == BESIDE else folder_files.get(folder, [])
        if (folder == "parts" and parts and all(Path(os.path.abspath(base / r)) in part_abs for r in f_rels)
                and folder_choices[folder] == default_folders[folder] and not any(r in file_overrides for r in f_rels)):
            continue                            # the row "parts" shows the same files; a choice about them needs its own
        f_size = sum(file_sizes[r] for r in f_rels if r in included_project_rels)
        row_name = f"{folder}/" if _like_a_row(folder) else folder
        rows.append(ShareRow(
            name=row_name,
            kind="folder",
            default=default_folders[folder],
            choice=folder_choices[folder],
            options=("in", "out"),
            size_bytes=f_size + (page_size if folder == BESIDE else 0),
            files=tuple(_file_word(r) for r in sorted(f_rels)) + (made if folder == BESIDE else ()),
            left_out=tuple(_file_word(r) for r in sorted(f_rels) if r in excluded_project_rels),
            always=(_file_word(main_rel), *made) if folder == BESIDE else (),
            made=made if folder == BESIDE else (),
        ))

    for label, path in (*sibling_labels, *ext_used_items):
        state = outside_choices[label]
        rows.append(ShareRow(
            name=f"outside:{label}",
            kind="outside",
            default=default_outside[label],
            choice=state,
            options=("in", "out"),
            size_bytes=_file_size(path) if state == "in" else 0,
            files=(label,),
        ))

    for kit in all_kits:
        state = kit_choices[kit.name]
        licences = kit.licence_names()
        rows.append(ShareRow(
            name=f"kit:{kit.name}",
            kind="kit",
            default=default_kits[kit.name],
            choice=state,
            options=("in", "out"),
            size_bytes=sum(map(_file_size, {*kit.files.values(), *kit.licences.values()})) if state == "in" else 0,
            files=(*kit.files, *kit.licences),
            note="" if licences else KIT_LICENCE_NOTE,
            licence=f"with {', '.join(licences)}" if licences else "",
        ))

    for stem in sorted(pkg_deps):
        deps = pkg_deps[stem]
        main_dep = next((d for d in deps if d["kind"] in ("package", "class")), deps[0])
        licence = extract_licence(main_dep["path"])
        state = package_choices[stem]
        pkg_size = sum(_file_size(d["path"]) for d in deps) if state == "in" else 0
        rows.append(ShareRow(
            name=f"package:{stem}",
            kind="package",
            default=default_packages[stem],
            choice=state,
            options=("in", "out"),
            size_bytes=pkg_size,
            files=tuple(d["name"] for d in deps),
            note=LICENCE_NOTE,
            licence=licence,
        ))

    rows.append(ShareRow(
        name="history",
        kind="history",
        default=default_history,
        choice=history_mode,
        options=("out", "in"),
        size_bytes=sum(file_sizes[r] for r in history_files if r in included_project_rels),
        files=tuple(sorted(history_files)),
        left_out=tuple(rel for rel in sorted(history_files) if rel in excluded_project_rels),
    ))
    rows.append(ShareRow(
        name="backups",
        kind="backups",
        default=default_backups,
        choice=backups_mode,
        options=("out", "in"),
        size_bytes=sum(file_sizes[r] for r in backup_files if r in included_project_rels),
        files=tuple(sorted(backup_files)),
        left_out=tuple(rel for rel in sorted(backup_files) if rel in excluded_project_rels),
    ))
    rows.append(ShareRow(
        name="newest-pdf",
        kind="newest-pdf",
        default=default_newest_pdf,
        choice=newest_pdf_mode,
        options=("in", "out"),
        size_bytes=newest_pdf_size if newest_pdf_mode == "in" else 0,
        files=(newest_pdf_rel,) if newest_pdf_rel else (),
    ))
    part_rels = tuple(Path(os.path.relpath(p, base)).as_posix() for p in parts)
    rows.append(ShareRow(
        name="parts",
        kind="parts",
        default=default_parts,
        choice=parts_mode,
        options=("as-is", "joined"),
        size_bytes=sum(file_sizes[rel] for rel in part_rels if rel in included_project_rels),
        files=part_rels,
        left_out=tuple(rel for rel in part_rels if rel in excluded_project_rels) if parts_mode == "as-is" else (),
    ))
    rows.append(ShareRow(
        name="comments",
        kind="comments",
        default=default_comments,
        choice=comments_mode,
        options=("in", "out"),
        size_bytes=0,
        files=(),
        note="Matches --attach-source (strip-comments) by default.",
    ))

    # Total bytes across unique included files (no double-counting)
    total_bytes = sum(file_sizes[r] for r in included_project_rels) + page_size
    total_bytes += sum(_file_size(p) for p in included_siblings)
    total_bytes += sum(_file_size(p) for p in included_used_paths)
    total_bytes += sum(map(_file_size, {path for kit in kits for path in (*kit.files.values(), *kit.licences.values())}))
    for stem in selected_packages:
        total_bytes += sum(_file_size(d["path"]) for d in pkg_deps.get(stem, ()))

    left_out_unreadable = [
        (rel, reason)
        for rel, reason in unreadable_settings.items()
        if rel in excluded_project_rels and file_overrides.get(rel) != "in"
    ]
    left_out_unreadable_rels = {rel for rel, _ in left_out_unreadable}

    # Identify any used/opened file that is currently excluded
    excluded_used: list[str] = []
    warnings: list[str] = []
    for rel, full, _size in project_files:
        if rel not in excluded_project_rels or rel in left_out_unreadable_rels:
            continue
        full_abs = Path(os.path.abspath(full))
        if parts_mode == "joined" and full_abs in part_abs:
            continue
        if full_abs in used_abs:
            excluded_used.append(rel)
            warnings.append(f"{rel} is used by the build but excluded; the isolated check may fail on it")
    for label, path in (*sibling_labels, *ext_used_items):
        if outside_choices.get(label, "in") == "out":
            excluded_used.append(label)
            warnings.append(f"{label} is used by the build but excluded; the isolated check may fail on it")
    for stem in sorted(pkg_used - selected_packages):
        name = next(dep["name"] for dep in pkg_deps[stem] if dep["kind"] in ("package", "class"))
        excluded_used.append(name)
        warnings.append(f"{name} is used by the build but excluded; the isolated check may fail on it")
    for kit in all_kits:
        if kit_choices[kit.name] == "out" and not whole:
            excluded_used.append(f"the kit {kit.name}")
            warnings.append(f"the kit {kit.name} is used by the build but excluded; whoever opens the copy needs it installed, and the isolated check will fail without it")
    kit_warnings = [warning for kit in kits for warning in kit.warnings]
    warnings += kit_warnings
    for rel, reason in left_out_unreadable:
        warnings.append(_unreadable_warning(rel, reason))

    code = sorted(rel for rel in included_project_rels
                  if rel.casefold().endswith(".lua") or runs_by_itself(rel) or rel == source.name and source.suffix.casefold() == ".qmd") + [f"the filters of the kit {kit.name}" for kit in kits if kit.filters]

    deltas = _compute_deltas(
        pictures_mode=pictures_mode, default_pictures=default_pictures,
        history_mode=history_mode, default_history=default_history,
        backups_mode=backups_mode, default_backups=default_backups,
        newest_pdf_mode=newest_pdf_mode, default_newest_pdf=default_newest_pdf,
        parts_mode=parts_mode, default_parts=default_parts,
        comments_mode=comments_mode, default_comments=default_comments,
        folder_choices=folder_choices, default_folders=default_folders,
        file_overrides=file_overrides,
        outside_choices=outside_choices, default_outside=default_outside,
        package_choices=package_choices, default_packages=default_packages,
        kit_choices=kit_choices, default_kits=default_kits,
    )

    return SharePlan(
        source=source,
        base=base,
        output=output_abs,
        rows=rows,
        total_bytes=total_bytes,
        excluded_used=excluded_used,
        warnings=warnings,
        deltas=deltas,
        parts=parts,
        metadata_files=metadata_files,
        no_auto=no_auto,
        pandoc_options=list(pandoc_options),
        meta=meta,
        newest_pdf=newest_pdf,
        exclude_patterns=exclude_patterns,
        whole=whole,
        pictures_mode=pictures_mode,
        parts_mode=parts_mode,
        comments_mode=comments_mode,
        history_mode=history_mode,
        backups_mode=backups_mode,
        newest_pdf_mode=newest_pdf_mode,
        included_project_rels=included_project_rels,
        excluded_project_rels=excluded_project_rels,
        included_siblings=included_siblings,
        excluded_siblings=excluded_siblings,
        included_used_paths=included_used_paths,
        excluded_used_paths=excluded_used_paths,
        kits=kits,
        kit_needs=kit_needs,
        kit_used_paths=kit_used_paths,
        package_deps=pkg_deps,
        selected_packages=selected_packages,
        archive_root=archive_root,
        root_prefix=root_prefix,
        kept_raw=kept,
        unreadable_settings=left_out_unreadable,
        code=code,
    )


def _compute_deltas(
    *,
    pictures_mode: str, default_pictures: str,
    history_mode: str, default_history: str,
    backups_mode: str, default_backups: str,
    newest_pdf_mode: str, default_newest_pdf: str,
    parts_mode: str, default_parts: str,
    comments_mode: str, default_comments: str,
    folder_choices: dict[str, str], default_folders: dict[str, str],
    file_overrides: dict[str, str],
    outside_choices: dict[str, str], default_outside: dict[str, str],
    package_choices: dict[str, str], default_packages: dict[str, str],
    kit_choices: dict[str, str], default_kits: dict[str, str],
) -> dict:
    deltas: dict = {}
    if pictures_mode != default_pictures:
        deltas["pictures"] = pictures_mode
    if history_mode != default_history:
        deltas["history"] = history_mode
    if backups_mode != default_backups:
        deltas["backups"] = backups_mode
    if newest_pdf_mode != default_newest_pdf:
        deltas["newest-pdf"] = newest_pdf_mode
    if parts_mode != default_parts:
        deltas["parts"] = parts_mode
    if comments_mode != default_comments:
        deltas["comments"] = comments_mode
    folder_deltas = {k: v for k, v in folder_choices.items() if v != default_folders.get(k)}
    if folder_deltas:
        deltas["folders"] = folder_deltas
    if file_overrides:
        deltas["files"] = dict(sorted(file_overrides.items()))
    outside_deltas = {k: v for k, v in outside_choices.items() if v != default_outside.get(k)}
    if outside_deltas:
        deltas["outside"] = outside_deltas
    pkg_deltas = {k: v for k, v in package_choices.items() if v != default_packages.get(k)}
    if pkg_deltas:
        deltas["packages"] = pkg_deltas
    if kit_deltas := {k: v for k, v in kit_choices.items() if v != default_kits.get(k)}:
        deltas["kits"] = kit_deltas
    return deltas


def save_share_deltas(base: Path, plan: SharePlan) -> Path | None:
    """Persist ONLY differences from defaults into `<base>/.pdfmd/config.yaml` under `share:`, and nothing else in it. A file that cannot be read, or not be
    changed safely, stays as it is, and that the choices were not remembered is said."""
    cfg_path = base / ".pdfmd" / "config.yaml"
    try:
        text = cfg_path.read_bytes().decode("utf-8") if cfg_path.exists() else ""
        changed = with_block(text, "share", plan.deltas)
        if changed != text:
            if cfg_path.exists() and not (cfg_path.stat().st_mode & 0o222 and os.access(cfg_path, os.W_OK)):
                raise ValueError("it is read-only")         # a file is replaced, not written into, which its folder would allow
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            core.atomic_write_bytes(cfg_path, changed.encode("utf-8"))
    except (OSError, ValueError) as error:
        why = "it is not UTF-8 text" if isinstance(error, UnicodeDecodeError) else getattr(error, "strerror", None) or str(error)
        emit("warning", "mdz-share-not-kept", f"WARN  {core.display_path(cfg_path)}: the choices for a shared copy were not remembered: {why}. "
             "The file is as it was", file=sys.stderr, source=cfg_path)
        return None
    return cfg_path if cfg_path.is_file() else None


def _build_joined_main(plan: SharePlan) -> bytes:
    """Join main document and parts into a single Markdown text for `parts=joined`."""
    chunks: list[str] = []
    sources = [plan.source, *plan.parts]
    for index, path in enumerate(sources):
        text = core.strip_location_markers(path.read_text(encoding="utf-8-sig"))
        if index:
            text = core.strip_part_front_matter(text)
        if plan.comments_mode == "out":
            text = core.strip_markdown_comments(text)
        chunks.append(text.rstrip("\n") + "\n")
    return ("\n".join(chunks)).encode("utf-8")


def _selected_tex_override(plan: SharePlan, taken: dict[Path, bytes] | None = None) -> tuple[dict[str, bytes], list[str]]:
    entries: dict[str, bytes] = {}
    used_names: set[str] = set()
    package_names: list[str] = []
    for stem in sorted(plan.selected_packages):
        for dep in plan.package_deps.get(stem, ()):
            name = dep["path"].name
            if name in used_names:
                idx = 2
                while f"{Path(name).stem}-{idx}{Path(name).suffix}" in used_names:
                    idx += 1
                name = f"{Path(name).stem}-{idx}{Path(name).suffix}"
            used_names.add(name)
            try:
                entries[f"pdfmd/tex/{name}"] = dep["path"].read_bytes()
            except OSError:
                continue
            if taken is not None:
                taken[dep["path"]] = entries[f"pdfmd/tex/{name}"]
            if dep["kind"] in ("package", "class") and stem not in package_names:
                package_names.append(stem)
    package_names.sort()
    return entries, package_names


def _first_apart(own: str, shared: str) -> str:
    """Where two texts part for the first time, as a few words of both: the first place where whole words differ, else what the blanks between them do."""
    words, others = own.split(), shared.split()
    if "".join(words) == "".join(others):
        return "only the blanks between its words differ"
    blocks = difflib.SequenceMatcher(None, words, others, autojunk=False).get_opcodes() if len(words) * len(others) < 4_000_000 else [
        ("replace", first := next((index for index, (one, two) in enumerate(zip(words, others)) if one != two), min(len(words), len(others))), first + 8, first, first + 8)]
    for kind, start, end, begin, stop in blocks:
        if kind != "equal" and "".join(words[start:end]) != "".join(others[begin:stop]):
            before = " ".join(words[max(0, start - 4):start])
            yours, its = (" ".join(chosen[:8]) + (" …" if len(chosen) > 8 else "") for chosen in (words[start:end], others[begin:stop]))
            return f"after “{before}”, yours has {f'“{yours}”' if yours else 'nothing more'}, the copy {f'“{its}”' if its else 'nothing'}"
    return "only the blanks between its words differ"


def _extract_pdf_info(pdf_path: Path) -> tuple[int, str] | None:
    """Return `(page_count, normalised_text)` via pypdf or pdftotext, or None if unavailable."""
    pypdf = getattr(core, "pypdf", None)
    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(pdf_path))
            texts = [page.extract_text() or "" for page in reader.pages]
            return len(reader.pages), " ".join(" ".join(texts).split())
        except Exception:  # noqa: BLE001 -- third-party pypdf raises arbitrary errors (DependencyError, zlib.error, KeyError, IndexError...) on damaged/encrypted PDFs; fall back to pdftotext
            pass
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            done = subprocess.run(
                [pdftotext, str(pdf_path), "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            if done.returncode == 0:
                pages = max(1, done.stdout.count("\f"))
                if done.stdout.endswith("\f"):
                    pages = done.stdout.count("\f")
                return pages, " ".join(done.stdout.split())
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _isolated_env(iso_root: Path) -> dict[str, str]:
    for sub in ("config", "config/pdfmd", "cache", "data", "appdata", "localappdata", "kits", "texmfhome", "pandoc", "work"):
        (iso_root / sub).mkdir(parents=True, exist_ok=True)
    kept = {key: value for key, value in os.environ.items() if key not in (HELD, FOREIGN) and not key.startswith(SEARCH_PATHS)}
    return {
        **kept,
        "XDG_CONFIG_HOME": str(iso_root / "config"),
        "XDG_CACHE_HOME": str(iso_root / "cache"),
        "XDG_DATA_HOME": str(iso_root / "data"),
        "APPDATA": str(iso_root / "appdata"),
        "LOCALAPPDATA": str(iso_root / "localappdata"),
        "PDFMD_CONFIG": str(iso_root / "config" / "pdfmd" / "config.yaml"),
        "PDFMD_KITS_DIR": str(iso_root / "kits"),
        "TEXMFHOME": str(iso_root / "texmfhome"),
        "PANDOC_DATA_DIR": str(iso_root / "pandoc"),
        "PDFMD_NO_PROMPT": "1",
    }


def _baseline_is_fresh(candidate: Path, files: list[Path]) -> bool:
    """Whether the PDF beside the document is newer than each file of the copy, the settings of the folders above among them."""
    try:
        made = candidate.stat().st_mtime
        return candidate.is_file() and all(made > path.stat().st_mtime for path in files if path != candidate)
    except OSError:
        return False


def _code_of(archive_path: Path) -> tuple[list[CodeItem], str]:
    """What a build of the archive could run of it, and its first file."""
    found = read(archive_path, limits())
    manifest = parse(read_file(found, NAME))
    entry = entry_of(found, manifest, None)
    return [item for item in inspect_code(found, manifest, entry, everything=True) if item.kind != "latex"], entry


def _reason(done: subprocess.CompletedProcess) -> str:
    """What went wrong in a build that ended without its PDF: from its `--json` record, else the last line that says something. The log that pdfmd names lies
    in a folder that is gone after the check."""
    try:
        error = json.loads(done.stdout)["error"]
        words = error.get("summary") or error["message"].strip().splitlines()[0]
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        lines = [line.strip() for line in (done.stderr or done.stdout).splitlines() if line.strip() and not line.strip().startswith("full record:")]
        words = lines[-1] if lines else ""
    return words or f"exit {done.returncode}"


def _record(done: subprocess.CompletedProcess | None) -> dict:
    """The `--json` record of a build; empty when it gave none, and then nothing is known of it."""
    try:
        record = json.loads(done.stdout)
    except (AttributeError, TypeError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _that_ran(record: dict, items: list[CodeItem], entry: str) -> set[str]:
    """The SHA-256 of each file of code that a build says it ran. latexmk reads its settings beside the document without a word, so its own run is the sign."""
    ran = {item.get("sha256") for item in record.get("code") or () if isinstance(item, dict)}
    engine = record.get("engine")
    if isinstance(engine, dict) and engine.get("used") == "latexmk":
        ran |= {item.sha256 for item in items if item.kind == "auto-run" and item.path.rpartition("/")[0] == entry.rpartition("/")[0] and Path(item.path).name.casefold() in RUN_NAMES}
    return {digest for digest in ran if isinstance(digest, str)}


def _losses(record: dict, names: tuple[str, ...]) -> dict[tuple[str, str], str]:
    """What a build says that it did worse than asked or did not find, by its id and its words without the ``names`` of the document and the folders of this
    computer. Code that did not run is told apart from it."""
    found = {}
    for kind in ("degraded", "warnings"):
        for item in record.get(kind) or ():
            ident, message = str(item.get("id")), str(item.get("message"))
            if ident == "code-not-run" or kind == "warnings" and not (ident.endswith(NOT_FOUND) or ident in LOST_IDS):
                continue
            words = LOCAL_PATH_RE.sub(lambda path: re.split(r"[/\\]", path.group())[-1], message)
            for name in names:
                words = words.replace(name, "")
            found.setdefault((ident, words), re.sub(r"^(?:WARN|\[WARNING\]) *", "", message))
    return found


def _lies_there(message: str, folders: list[Path], laid_out: Path, top: Path) -> bool:
    """Whether what a build in the folder ``laid_out`` did not find is a file of the real project, which ``top`` holds, that nobody laid out there. The words name it as the
    document does, seen from one of ``folders``, or by its scratch path; blanks may belong to the name."""
    words = message.split()
    for start in range(len(words)):
        for end in range(len(words), start, -1):
            name = " ".join(words[start:end]).strip("`'\"“”‘’()[]<>,;:")
            for text in dict.fromkeys((name, name.rstrip("."), unquote(name))):
                try:
                    path = Path(text)
                    if path.is_absolute():
                        if not path.is_relative_to(laid_out):
                            continue        # found, or not, in the same place by every build
                        real = [top / path.relative_to(laid_out)]
                    else:
                        real = [folder / path for folder in folders] if text else []
                    for file in (Path(os.path.abspath(file)) for file in real):
                        if file.is_file() and not (file.is_relative_to(top) and (laid_out / file.relative_to(top)).exists()):
                            return True
                except (OSError, ValueError):
                    continue
    return False


def _changed(taken: dict[Path, bytes]) -> bool:
    """Whether a file does not hold any more what went into the copy."""
    for path, payload in taken.items():
        try:
            if path.stat().st_size != len(payload) or path.read_bytes() != payload:
                return True
        except OSError:
            return True
    return False


def _opened_root(base: Path) -> Path | None:
    """The folder that an opened archive is unpacked to, with `used/` and `tex/` beside the project (`route.unpack_build_layout()`)."""
    return next((folder.parent.parent for folder in base.parents
                 if folder.name == "above" and folder.parent.name == "mdz" and (folder / ".pdfmd" / "config.yaml").is_file()), None)


def _as_it_was(source: Path, archive_path: Path, target: Path, taken: dict[Path, bytes], left_out: list[Path], *, held: bool,
               skip_baseline: list[Path] | tuple[Path, ...] = ()) -> tuple[Path, Path, Path]:
    """The project laid out below ``target`` with the bytes that went into the copy: the document in it, its folder, and what ``target`` stands for. What was left
    out of the copy is there as it is now, with the settings of the folders above it, each at its distance from the document, and what is unpacked beside the
    project of an opened archive. Files that a tool runs by itself are not there: no build says that it ran them, but for latexmk's (`_that_ran`)."""
    base = source.parent
    real = base.resolve()
    above = [(layer[0], base.parents[len(real.parts) - len(layer[0].parts)]) for layer in core.folder_walk(str(real))
             if layer[0].parent != real and len(real.parts) - len(layer[0].parts) < len(base.parents)]
    beside = [path for path in (*taken, *left_out) if Path(path).drive == base.drive]
    skip_abs = {Path(os.path.abspath(path)) for path in skip_baseline}
    unpacked = _opened_root(base)
    top = Path(os.path.commonpath([base, *([unpacked] if unpacked else ()), *(folder for _, folder in above), *(path.parent for path in beside)]))

    def by_itself(path: Path) -> bool:
        return runs_by_itself(path.as_posix()) and (held or path.name.casefold() not in RUN_NAMES) and not path.is_dir()

    def skip(folder: str, names: list[str]) -> list[str]:
        here = Path(folder)
        return [name for name in names if name in SKIP_DIRS or _same_path(here / name, archive_path) or by_itself(here / name)
                or Path(os.path.abspath(here / name)) in skip_abs
                or (here / name).is_symlink() and (here / name).is_dir() and _is_relative_to(here.resolve(), (here / name).resolve())]

    def copied(folder: Path, place: Path) -> None:
        try:
            shutil.copytree(folder, target / place.relative_to(top), ignore=skip, ignore_dangling_symlinks=True, dirs_exist_ok=True)
        except shutil.Error:
            pass                # a file that went away meanwhile, or that cannot be read: the document's own build has it no more either

    copied(base, base)
    for name in ("mdz", "used", "tex") if unpacked else ():
        if (unpacked / name).is_dir():
            copied(unpacked / name, unpacked / name)
    for settings, folder in above:
        copied(settings, folder / settings.name)
    for path in beside:
        if by_itself(path) or Path(os.path.abspath(path)) in skip_abs:
            continue
        place = target / path.relative_to(top)
        place.parent.mkdir(parents=True, exist_ok=True)
        if path in taken:
            place.write_bytes(taken[path])
        elif path.is_file():
            shutil.copyfile(path, place)
    return target / source.relative_to(top), target / base.relative_to(top), top


class _BuildFailed(Exception):
    """A build of the check ended without its PDF."""


def verify_shared_build(
    source: Path,
    archive_path: Path,
    *,
    parts: list[Path] | None = None,
    pandoc_options: list[str] | tuple[str, ...] = (),
    taken: dict[Path, bytes] | None = None,
    tex_taken: dict[Path, bytes] | None = None,
    kit_taken: dict[Path, bytes] | None = None,
    left_out: list[Path] | tuple[Path, ...] = (),
    skip_baseline: list[Path] | tuple[Path, ...] = (),
    unreadable: list[tuple[str, str]] | tuple[tuple[str, str], ...] = (),
) -> VerifyResult:
    """Build the shared `.mdz` in an isolated environment and compare it with a build of the document. ``taken`` holds the bytes of each file that went into the copy
    (``tex_taken`` those of the packages, ``kit_taken`` those of the kits): the build it is compared with is made of the same ones, in a scratch folder, so the project is only read. A file of
    code runs in the copy only when that build says it ran it: never while the code of an opened archive is held, nor when the person's settings switch it off."""
    from pdfmd_config.limits import TOOL_PATHS, granted, trusted_roots, trusted_source

    source = Path(os.path.abspath(source))
    archive_path = Path(os.path.abspath(archive_path))
    taken, tex_taken, kit_taken = dict(taken or {}), dict(tex_taken or {}), dict(kit_taken or {})
    pdfmd_py = Path(__file__).resolve().parents[2] / "pdfmd.py"
    held = bool(os.environ.get(HELD))

    def failed(msg: str, pages: int | None = None) -> VerifyResult:
        emit("error", "mdz-share-check-failed", f"ERROR  {core.display_path(archive_path)}: {msg}", file=sys.stderr, source=archive_path)
        return VerifyResult(ok=False, message=msg, pages=pages)

    def build(document: Path, pdf: Path, cwd: Path, env: dict[str, str], *more: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(pdfmd_py), str(document), "-o", str(pdf), *pandoc_options, *more, "--json"], cwd=cwd, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=PDF_BUILD_CHECK_TIMEOUT)

    with tempfile.TemporaryDirectory(prefix="pdfmd-share-check-") as tmp:
        iso_root = Path(tmp).resolve()
        iso_env = _isolated_env(iso_root)
        baseline_pdf, shared_pdf = iso_root / "baseline.pdf", iso_root / "shared.pdf"
        beside = source.with_suffix(".pdf")
        try:
            items, entry = _code_of(archive_path)
        except (MdzError, OSError) as error:
            return failed(f"isolated build failed: {error}")

        def ended(kind: str, pdf: Path, start) -> dict:
            """The record of a build that made its PDF."""
            try:
                done = start()
            except (OSError, subprocess.SubprocessError) as error:
                raise _BuildFailed(f"{kind} build failed: {error}") from error
            if done.returncode != 0 or not pdf.is_file():
                raise _BuildFailed(f"{kind} build failed ({_reason(done)})")
            return _record(done)

        laid_out, tops = iso_root / "project", []

        def compared() -> subprocess.CompletedProcess:
            """The document's own build, with the person's settings and with what is held for it."""
            document, folder, top = _as_it_was(source, archive_path, laid_out, taken, list(left_out), held=held, skip_baseline=skip_baseline)
            tops.append(top)
            env = {**os.environ, "PDFMD_NO_PROMPT": "1", CHECKED: json.dumps({"folder": str(laid_out), "real": str(top)})}
            env.update({name: str(iso_root) for name in (HELD, FOREIGN) if os.environ.get(name)})
            limited = Path(os.environ.get(FOREIGN) or iso_root) / ALLOWED
            if limited.parent != iso_root and limited.is_file():
                shutil.copyfile(limited, iso_root / ALLOWED)       # what the person was not asked about is held here too
            if tex_taken:
                packages = iso_root / "packages"
                packages.mkdir()
                for path, payload in tex_taken.items():
                    (packages / path.name).write_bytes(payload)
                env["TEXINPUTS"] = os.pathsep.join((".", str(packages), os.environ.get("TEXINPUTS", "")))
            baseline_pdf.unlink(missing_ok=True)
            return build(document, baseline_pdf, folder, env)

        # Only a build says what it ran, and the PDF of an opened archive was made where it came from.
        skip_abs = {Path(os.path.abspath(path)) for path in skip_baseline}
        skipped_names: list[str] = []
        for path in skip_baseline:
            p = Path(os.path.abspath(path))
            try:
                rel = p.relative_to(source.parent).as_posix()
            except ValueError:
                rel = p.name
            if rel not in skipped_names:
                skipped_names.append(rel)
        settings = [path for layer in core.folder_walk(str(source.parent.resolve())) for path in (layer[0] / "config.yaml", layer[2])
                    if path is not None and path.is_file() and Path(os.path.abspath(path)) not in skip_abs]
        files = [path for path in (source, *(parts or ()), *taken, *tex_taken, *kit_taken, *settings) if Path(os.path.abspath(path)) not in skip_abs]
        # For the document a trusted folder counts for the settings that lie in it. The copy has one answer for all of its files, so each has to have that trust.
        roots = trusted_roots(source)
        tools = granted(TOOL_PATHS) or bool(roots) and all(trusted_source(path, roots) for path in (source, *settings, *(parts or ()), *taken) if not _is_picture_rel(path.name, None))
        fresh = not items and not held and not skip_baseline and _baseline_is_fresh(beside, files)
        if fresh:
            try:
                shutil.copyfile(beside, baseline_pdf)
            except OSError:
                fresh = False
        fresh = fresh and not _changed({**taken, **tex_taken, **kit_taken})
        try:
            own_record = {} if fresh else ended("baseline", baseline_pdf, compared)
            ran = _that_ran(own_record, items, entry)
            seen = sorted({item.sha256 for item in items if item.sha256 in ran})
            iso_env[CHECKED] = json.dumps({"ran": seen, "tools": tools})
            shared_record = ended("isolated", shared_pdf, lambda: build(archive_path, shared_pdf, iso_root / "work", iso_env, *(["--trust-embedded"] if seen else [])))
            if fresh and _losses(shared_record, ()):        # the PDF beside the document does not say what its build missed
                own_record = ended("baseline", baseline_pdf, compared)
        except _BuildFailed as error:
            message = str(error)
            if "Metadata file not found:" in message:
                missing_raw = message.split("Metadata file not found:", 1)[1].strip().rstrip(")").strip().replace("\\", "/")
                missing_base = missing_raw.rsplit("/", 1)[-1]
                matched = next(
                    (
                        (rel, reason)
                        for rel, reason in unreadable
                        if missing_raw == rel or missing_raw.endswith(f"/{rel}") or missing_base == Path(rel).name
                    ),
                    None,
                )
                if matched is None:
                    matched_name = next(
                        (
                            name
                            for name in skipped_names
                            if missing_raw == name or missing_raw.endswith(f"/{name}") or missing_base == Path(name).name
                        ),
                        None,
                    )
                    if matched_name is not None:
                        matched = (matched_name, "")
                if matched is not None:
                    rel, reason = matched
                    detail = f" ({reason})" if reason else ""
                    return failed(
                        f"{rel} cannot be read{detail} and was left out of the shared copy, "
                        "but the document names it; fix it or remove it from pdfmd-options"
                    )
            return failed(message)

        names = (str(archive_path), archive_path.name, source.name)
        lost, had = _losses(shared_record, names), _losses(own_record, names)
        unseen = [item.path for item in items if item.sha256 not in ran]
        apart = f"; code that is not known to have run for the document was not part of the check: {', '.join(in_short(unseen))}" if unseen else ""
        folders = list(dict.fromkeys(Path(os.path.abspath(path)).parent for path in (source, *(parts or ()))))
        if missing := list(dict.fromkeys(words for key, words in lost.items() if key not in had or tops and _lies_there(had[key], folders, laid_out, tops[-1]))):
            return failed(f"the copy lacks what the document has: {'; '.join(missing)}")

        base_info = _extract_pdf_info(baseline_pdf)
        share_info = _extract_pdf_info(shared_pdf)
        if base_info is None or share_info is None:
            msg = "no PDF text extractor available (install pypdf or pdftotext); isolated build check skipped"
            emit("warning", "mdz-share-check-skipped", f"WARN  {core.display_path(archive_path)}: {msg}",
                 file=sys.stderr, source=archive_path)
            return VerifyResult(ok=True, message=msg, skipped=True)

        base_pages, base_text = base_info
        share_pages, share_text = share_info
        if base_pages != share_pages:
            msg = f"page count differs: original {base_pages}, shared {share_pages}{apart}"
            return failed(msg, share_pages)
        if base_text != share_text:
            msg = f"its PDF does not say the same as yours: {_first_apart(base_text, share_text)}{apart}"
            return failed(msg, share_pages)

        fonts = {words for (ident, _), words in lost.items() if ident in OWN_FONTS}      # another entry of the record says the same words
        both = list(dict.fromkeys(words for key, words in lost.items() if key in had and words not in fonts))
        shared_lost = f"; both builds lost: {'; '.join(both)}" if both else ""
        left_out_both = f"; left out of both builds: {', '.join(skipped_names)}" if skipped_names else ""
        msg = f"isolated build matches: {share_pages} {'page' if share_pages == 1 else 'pages'}{shared_lost}{left_out_both}{apart}"
        emit("result", None, f"CHECK {core.display_path(archive_path)}: {msg}")
        return VerifyResult(ok=True, message=msg, pages=share_pages)


def write_shared_mdz(
    source: Path,
    output: Path,
    *,
    plan: SharePlan | None = None,
    share_with: list[str] | tuple[str, ...] = (),
    share_without: list[str] | tuple[str, ...] = (),
    check_build: bool = True,
    pandoc_options: list[str] | tuple[str, ...] = (),
) -> tuple[Path, VerifyResult | None]:
    """Write a shared `.mdz` according to ``plan`` and optionally verify via isolated build."""
    if plan is None:
        plan = plan_share(
            source,
            share_with=share_with,
            share_without=share_without,
            output=output,
            pandoc_options=pandoc_options,
        )
    output = Path(os.path.abspath(output))

    unreadable_msgs = {_unreadable_warning(rel, reason) for rel, reason in plan.unreadable_settings}
    kit_warnings = {warning for kit in plan.kits for warning in kit.warnings}
    for rel, reason in plan.unreadable_settings:
        emit("warning", "mdz-share-settings-unreadable",
             f"WARN  {core.display_path(plan.base / rel)}: cannot be read ({reason}); left out of the shared copy",
             file=sys.stderr, source=plan.base / rel)
    for warning in plan.warnings:
        if warning in kit_warnings:
            emit("warning", "mdz-share-kit-state", f"WARN  {warning}", file=sys.stderr, source=plan.source)
        elif warning not in unreadable_msgs:
            emit("warning", "mdz-share-used-excluded", f"WARN  {warning}", file=sys.stderr, source=plan.source)

    excluded_sib_abs = {Path(os.path.abspath(p)) for p in plan.excluded_siblings}
    excluded_used_abs = {Path(os.path.abspath(p)) for p in (*plan.excluded_used_paths, *plan.kit_used_paths)}

    def skip_file(rel: str, _full: Path) -> bool:
        return rel in plan.excluded_project_rels

    def skip_sibling(path: Path) -> bool:
        return Path(os.path.abspath(path)) in excluded_sib_abs or path in plan.kit_used_paths

    def skip_used(path: Path) -> bool:
        return Path(os.path.abspath(path)) in excluded_used_abs

    def transform_entry(arc_path: str, payload: bytes) -> bytes | None:
        # CRITICAL privacy strip: never let `.pdfmd/config.yaml`'s `share:` key travel in the shared archive.
        norm = arc_path.replace("\\", "/")
        if not plan.whole and (norm == ".pdfmd/config.yaml" or plan.root_prefix and norm == f"{plan.root_prefix}/.pdfmd/config.yaml"):
            return _strip_share_key_from_config(payload)
        if plan.comments_mode == "out" and not norm.startswith(KITS) and Path(norm).suffix.lower() in MARKDOWN:
            try:
                text = payload.decode("utf-8-sig")
                return core.strip_markdown_comments(text).encode("utf-8")
            except UnicodeDecodeError:
                return payload
        return payload

    joined_bytes = _build_joined_main(plan) if (plan.parts_mode == "joined" and plan.parts) else None
    taken: dict[Path, bytes] = {}
    tex_taken: dict[Path, bytes] = {}
    kit_taken: dict[Path, bytes] = {}
    tex_override = _selected_tex_override(plan, tex_taken)
    kit_entries = {name: raw for kit in plan.kits for name, raw in kit.entries(kit_taken).items()}
    for stem in sorted(plan.kit_needs & plan.selected_packages):
        main = next(dep["path"] for dep in plan.package_deps[stem] if dep["kind"] in ("package", "class"))
        kit_entries.update({f"{LICENCES}{stem}/{name}": path.read_bytes() for name, path in licences_of(main).items()})

    write_mdz(
        plan.source,
        output,
        parts=plan.parts,
        metadata_files=plan.metadata_files,
        no_auto=plan.no_auto,
        pandoc_options=plan.pandoc_options,
        skip_file=skip_file,
        skip_sibling=skip_sibling,
        skip_used=skip_used,
        transform_entry=transform_entry,
        tex_entries_override=tex_override,
        kits_override=(kit_entries, {kit.name: kit.told() for kit in plan.kits}),
        skip_toc=bool(joined_bytes is not None),
        override_main_bytes=joined_bytes,
        skip_parts_files=bool(joined_bytes is not None),
        taken=taken,
    )
    for kit in plan.kits:
        needs = f", and what it needs: {', '.join(sorted(plan.kit_needs & plan.selected_packages))}" if plan.kit_needs & plan.selected_packages else ""
        licences = f", {', '.join(kit.licence_names())} among them" if kit.licence_names() else f". {KIT_LICENCE_NOTE}"
        emit("note", "mdz-share-kit", f"NOTE  {core.display_path(output)}: the kit {kit.title} went in ({len(kit.files) + len(kit.licences)} files{licences}){needs}", source=output)
    if plan.code and not plan.whole:
        emit("note", "mdz-share-code", f"NOTE  {core.display_path(output)}: {CODE_NOTE.format(names=', '.join(plan.code))}", source=output)

    check = None
    if check_build:
        if joined_bytes is not None:            # their text is in the copy, though the files are not
            for part in plan.parts:
                taken.setdefault(part, part.read_bytes())
        check = verify_shared_build(plan.source, output, parts=plan.parts, pandoc_options=plan.pandoc_options, taken=taken, tex_taken=tex_taken, kit_taken=kit_taken,
                                    left_out=[*plan.excluded_siblings, *plan.excluded_used_paths],
                                    skip_baseline=[plan.base / rel for rel, _ in plan.unreadable_settings],
                                    unreadable=plan.unreadable_settings)
    return output, check


def share_plan_dict(plan: SharePlan) -> dict:
    return {
        "source": str(plan.source),
        "total_bytes": plan.total_bytes,
        "rows": [row.to_dict() for row in plan.rows],
        "excluded_used": list(plan.excluded_used),
        "code": list(plan.code),
        "warnings": list(plan.warnings),
        "deltas": dict(plan.deltas),
    }


def format_share_list(plan: SharePlan) -> str:
    lines = []
    for row in plan.rows:
        size = readable(row.size_bytes)
        extra = ""
        if row.licence:
            extra += f"  [{row.licence}]"
        if row.note:
            extra += f"  ({row.note})"
        lines.append(f"{row.name:<28} {row.choice:<8} {size:>10}{extra}")
    lines.append(f"{'Total':<28} {'':<8} {readable(plan.total_bytes):>10}")
    for warning in plan.warnings:
        lines.append(f"WARN  {warning}")
    if plan.code:
        lines.append(f"NOTE  {CODE_NOTE.format(names=', '.join(plan.code))}")
    return "\n".join(lines)


def _resolve_cli_source_and_output(args) -> tuple[Path, Path | None]:
    paths = [Path(p) for p in args.path or []]
    share_arg = getattr(args, "share", None)

    # Argparse pitfall guard: `pdfmd --share report.md` consumes report.md as args.share
    if not paths and isinstance(share_arg, str) and share_arg:
        cand = Path(share_arg)
        if cand.suffix.casefold() != SUFFIX and cand.is_file():
            paths = [cand]
            share_arg = ""

    if len(paths) > 1 or args.batch or args.report:
        raise UsageError("--share takes one project document: pdfmd report.md --share shared.mdz")
    if not paths:
        candidates = sorted(Path.cwd().glob("*.md"), key=lambda p: p.name.casefold())
        if len(candidates) != 1:
            raise UsageError("name the main document to share: pdfmd report.md --share shared.mdz")
        source = candidates[0]
    else:
        source = paths[0]

    # Resolve output path and reject conflicting --share FILE vs -o OTHER
    out_from_share = Path(share_arg) if (isinstance(share_arg, str) and share_arg) else None
    out_from_o = args.out
    if out_from_share is not None and out_from_o is not None:
        if not _same_path(out_from_share, out_from_o):
            raise UsageError(f"conflicting output paths: --share {out_from_share} and -o {out_from_o}")
        out = out_from_share
    else:
        out = out_from_share if out_from_share is not None else out_from_o

    if args.share_list and share_arg is None:
        return source, out

    if out is None:
        out = source.with_suffix(SUFFIX)
    elif out.is_dir():
        out = out / (source.stem + SUFFIX)
    elif not out.suffix:
        out = out.with_suffix(SUFFIX)
    return source, out


def share_command(args) -> int:
    """CLI handler for `--share`, `--share-list`, `--share-with`, `--share-without`, `--share-whole`, `--share-keep`."""
    source, out = _resolve_cli_source_and_output(args)
    if not source.is_file():
        emit("error", "mdz-write-error", f"ERROR  {core.display_path(source)}: no such file", file=sys.stderr, source=source)
        return 1

    no_auto = None
    try:
        no_auto = core.effective_no_auto(source, args.no_auto)
    except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
        no_auto = args.no_auto
    metadata_files = None
    if args.metadata_file is not None:
        try:
            metadata_files = core.scaffold_metadata_files(source, args.metadata_file, no_auto=no_auto)
        except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
            metadata_files = None

    plan = plan_share(
        source,
        share_with=list(getattr(args, "share_with", None) or ()),
        share_without=list(getattr(args, "share_without", None) or ()),
        output=out if not args.share_list else None,
        metadata_files=metadata_files,
        no_auto=no_auto,
        pandoc_options=list(getattr(args, "pandoc_options", None) or ()),
        whole=args.share_whole,
    )

    if args.share_keep:
        save_share_deltas(plan.base, plan)

    if args.share_list:
        if args.json:
            emit_json_report(share_plan_dict(plan))
        else:
            print(format_share_list(plan))
        return 0

    assert out is not None
    keep = core.load_package("pdfmd_output.keep")
    try:
        keep.guard([out], source, "mdz", metadata_files=metadata_files or (), pandoc_options=list(getattr(args, "pandoc_options", None) or ()))
        _written, check = write_shared_mdz(source, out, plan=plan, check_build=not plan.whole)
        keep.record_written([source], [out])               # the next copy replaces this one without a word
    except (MdzError, OSError, UsageError) as error:
        emit("error", "mdz-write-error", f"ERROR  {core.display_path(out)}: could not write shared .mdz ({error})",
             file=sys.stderr, source=source)
        return 1

    if check is not None and not check.ok:
        emit("result", None, f"WROTE {core.display_path(source)} > {core.display_path(out)}, but it did not pass the check: see the ERROR before you hand it on")
        return 1
    emit("result", None, f"OK    {core.display_path(source)} > {core.display_path(out)}")
    return 0
