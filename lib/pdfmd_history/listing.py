"""Structured history listing, lazy pagination, in-memory caching and version text reading.

Shared by `pdfmd --history FILE --json` and `lib/pdfmd_serve/history.py`. Reads `core.PDFMD_VERSION`,
`core.backup_sort_key`, `core.history_file`, `core.resolve_backup_options` and `core.sha256_text` lazily
when pdfmd is bound; works with defaults when called standalone."""

from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pdfmd_base import UsageError

from . import backups, branch, git, hst, keep as history_keep, record
from .change import normalize_text, summarize_change

_PDF_IN_NOTE_RE = re.compile(r"`([^`/\\\r\n]+\.pdf)`", re.IGNORECASE)
_BUILD_PROXIMITY_SECONDS = 5


class VersionNotFound(Exception):
    """The requested version id does not exist in this document's history."""


class VersionTextUnavailable(Exception):
    """The version exists, but its text is not kept or cannot be read as UTF-8."""


class VersionTooLarge(Exception):
    """The version's text exceeds the server's configured file-size limit."""


@dataclass(frozen=True)
class _TextMeta:
    readable: bool
    content_hash: str | None = None
    note_build: dict | None = None


@dataclass
class _Candidate:
    ident: str
    when: float
    source: str                                  # copy | history (a version on the git branch) | commit | build
    title: str | None = None
    path: Path | None = None
    commit: str = ""
    build: dict | None = None
    document: Path | None = None
    name: str | None = None                      # history: what the document is called in the repository


class HistoryCache:
    """In-memory cache of version metadata and computed change summaries (never written to disk)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._files: dict[tuple[str, int, int], _TextMeta] = {}
        self._commits: dict[tuple[str, str], _TextMeta] = {}
        self._changes: dict[tuple[str, str, str | None, str | None], dict[str, str | None]] = {}

    def get_file(self, key: tuple[str, int, int]) -> _TextMeta | None:
        with self._lock:
            return self._files.get(key)

    def put_file(self, key: tuple[str, int, int], meta: _TextMeta) -> None:
        with self._lock:
            self._files[key] = meta

    def get_commit(self, key: tuple[str, str]) -> _TextMeta | None:
        with self._lock:
            return self._commits.get(key)

    def put_commit(self, key: tuple[str, str], meta: _TextMeta) -> None:
        with self._lock:
            self._commits[key] = meta

    def get_change(self, key: tuple[str, str, str | None, str | None]) -> dict[str, str | None] | None:
        with self._lock:
            return self._changes.get(key)

    def put_change(self, key: tuple[str, str, str | None, str | None], value: dict[str, str | None]) -> None:
        with self._lock:
            self._changes[key] = value


def _format_when(timestamp: float) -> str:
    """Format a POSIX timestamp as ISO 8601 with the local UTC offset."""
    try:
        return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return datetime.fromtimestamp(0, timezone.utc).isoformat(timespec="seconds")


def _safe_pdf_name(raw: str) -> str | None:
    name = raw.strip()
    if not name or not name.casefold().endswith(".pdf"):
        return None
    if "/" in name or "\\" in name or ".." in name or "\0" in name:
        return None
    return name


def _build_info(entry: hst.Entry) -> dict[str, object]:
    """What the `.hst` entry really knows about a build (`ok`, `engine`, `pdf`; None when unknown)."""
    meta = entry.meta_dict()
    ok_raw = (meta.get("ok") or "").strip().casefold()
    ok = ok_raw not in ("false", "0", "no")
    engine = (meta.get("engine") or "").strip() or None
    pdf = _safe_pdf_name(meta.get("out") or "")
    if pdf is None:
        found = _PDF_IN_NOTE_RE.search(entry.text)
        if found:
            pdf = _safe_pdf_name(found.group(1))
    return {"ok": ok, "engine": engine, "pdf": pdf}


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _backup_options(document: Path, metadata_files: list[Path]) -> dict:
    from pdfmd_base import bound, core
    from .record import DEFAULT_BACKUP_OPTIONS

    if bound() is not None:
        try:
            return core.resolve_backup_options(document, metadata_files, None)
        except (OSError, UnicodeDecodeError, UsageError):        # a wrong setting: the list is still there
            return dict(DEFAULT_BACKUP_OPTIONS)
    return dict(DEFAULT_BACKUP_OPTIONS)


def _history_path(document: Path, metadata_files: list[Path], options: dict) -> Path:
    from pdfmd_base import bound, core

    if bound() is not None:
        try:
            return core.history_file(document, metadata_files, existing=True)
        except (OSError, UnicodeDecodeError, UsageError):
            pass
    return backups.backup_directory(document, options) / f"{document.stem}.hst"


def _backup_sort_key(path: Path, document: Path) -> tuple:
    from pdfmd_base import bound, core

    if bound() is not None:
        return core.backup_sort_key(path, document)
    from .record import backup_sort_key
    return backup_sort_key(path, document)


def _notes_entries(text: str) -> list[hst.Entry]:
    if "BUILD NOTES" not in text:
        return []
    from pdfmd_base import bound

    if bound() is None:
        return []
    return backups.notes_to_entries(text)[1]


def _copy_id(path: Path, document: Path, prefix: str = "") -> str:
    """Stable identifier for a backup copy without exposing absolute paths."""
    return history_keep.copy_id(path, document, prefix)


def _build_id(entry: hst.Entry, prefix: str = "") -> str:
    raw = f"{entry.when}\0{entry.kind}\0{entry.text}".encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()[:12]
    return f"build:{prefix}{entry.when.replace(' ', 'T')}:{digest}"


def _failed_build_id(item: hst.FailedBuild, prefix: str = "") -> str:
    return hst.failed_build_id(item, prefix)


def _failed_build_info(item: hst.FailedBuild, stamp: float, version_id: str | None) -> dict[str, object]:
    return {
        "ok": False,
        "engine": item.engine,
        "pdf": None,
        "when": _format_when(stamp),
        "seconds": item.seconds,
        "error": item.error,
        "version": version_id,
        "line": item.line,
    }


def _unprefixed_id(ident: str, prefix: str) -> str:
    if not prefix:
        return ident
    head, sep, rest = ident.partition(":")
    if sep and rest.startswith(prefix):
        return f"{head}:{rest[len(prefix):]}"
    return ident


def _parse_hst_timestamp(when: str) -> float | None:
    if not hst.WHEN_RE.fullmatch(when):
        return None
    try:
        return datetime.strptime(when, "%Y-%m-%d %H:%M:%S").timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def _merge_streams(
    copies: list[_Candidate],
    builds: list[_Candidate],
    commits: list[_Candidate],
) -> list[_Candidate]:
    """Merge newest-first streams while never inverting causal order within any stream."""
    stamped: list[tuple[tuple[float, int, int], _Candidate]] = []
    for priority, stream in ((2, builds), (1, copies), (0, commits)):
        eff = float("-inf")
        for seq, item in enumerate(reversed(stream)):
            eff = item.when if item.when > eff else eff
            stamped.append(((eff, priority, seq), item))
    stamped.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in stamped]


def _collect_candidates(
    document: Path,
    metadata_files: list[Path],
    *,
    include_git: bool = True,
    project_root: Path | None = None,
    id_prefix: str = "",
) -> tuple[list[_Candidate], dict[str, object]]:
    """Collect lightweight version candidates without reading backup or commit bodies."""
    options = _backup_options(document, metadata_files)
    try:
        template = backups.backup_template(options["format"])
    except UsageError:        # a wrong setting: the names pdfmd knows by itself are listed
        template = backups.backup_template(record.DEFAULT_BACKUP_OPTIONS["format"])

    # 1. Read .hst entries, names and failed builds (and BUILD NOTES from current document if readable UTF-8).
    hst_path = _history_path(document, metadata_files, options)
    doc_tag = backups.automatic_tag(document, hst_path.parent).lstrip(".")
    if project_root is None or _is_inside(hst_path, project_root):
        recorded, other_lines = hst.read_file(hst_path)
    else:
        recorded, other_lines = [], []
    names = hst.parse_names(other_lines, doc_tag=doc_tag)
    failed_builds = hst.parse_failed_builds(other_lines, doc_tag=doc_tag, doc_name=document.name)
    try:
        doc_bytes = document.read_bytes()
        in_notes = _notes_entries(doc_bytes.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        in_notes = []
    # Keep newest-first file order for same-second or clock-backwards entries.
    seen_keys: dict[tuple[str, str, str], hst.Entry] = {}
    ordered_entries: list[hst.Entry] = []
    for entry in (*recorded, *in_notes):
        if entry.kind not in ("compiled", "partial"):
            continue
        old = seen_keys.get(entry.key)
        if old is None:
            seen_keys[entry.key] = entry
            ordered_entries.append(entry)
        elif entry.meta:
            joined = dict(old.meta)
            for key, value in entry.meta:
                joined.setdefault(key, value)
            updated = hst.Entry(old.when, old.kind, old.text, tuple(joined.items()))
            seen_keys[entry.key] = updated
            ordered_entries[ordered_entries.index(old)] = updated

    # 2. Discover backup files (metadata only; skip links escaping project_root).
    copy_paths: list[Path] = []
    seen_paths: set[Path] = set()
    for folder in backups.backup_folders(document, options):
        if project_root is not None and not _is_inside(folder, project_root):
            continue
        try:
            found, _ = backups.backup_snapshots(folder, document, template)
        except OSError:
            continue
        for path in found:
            if project_root is not None and not _is_inside(path, project_root):
                continue
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if path in seen_paths or resolved in seen_paths:
                continue
            seen_paths.add(path)
            seen_paths.add(resolved)
            copy_paths.append(path)

    copy_paths.sort(key=lambda item: (_backup_sort_key(item, document), item.name), reverse=True)
    copies = [
        _Candidate(
            ident=_copy_id(path, document, id_prefix),
            when=float(_backup_sort_key(path, document)[0]),
            source="copy",
            path=path,
            document=document,
        )
        for path in copy_paths
    ]

    # The versions kept on the git branch stand among the copies: they are the same thing in another place.
    is_git = include_git and not git._held(document.parent) and git.in_repository(document.parent)
    spot = branch.look(document.parent) if is_git else None
    kept_in_git = [
        _Candidate(ident=f"history:{id_prefix}{commit.full}", when=commit.when, source="history", commit=commit.full, document=document,
                   name=branch.name_in(spot, document))
        for commit in (branch.log(document, spot=spot) if spot is not None else [])
    ]
    copies = _merge_streams(copies, [], kept_in_git)

    # 3. Attach .hst builds to their backup copies; leave unmatched or later secondary builds as standalone build entries.
    #    Successful builds match by proximity; for failed builds targeting a copy, attach the earliest one so newer
    #    retries on the same copy remain strictly newest-first above it.
    copies_by_raw_id = {_unprefixed_id(copy.ident, id_prefix): copy for copy in copies}
    builds: list[_Candidate] = []
    for entry in ordered_entries:
        stamp = _parse_hst_timestamp(entry.when)
        if stamp is None:
            continue
        info = _build_info(entry)
        matched = None
        best_gap = _BUILD_PROXIMITY_SECONDS + 1.0
        for copy in copies:
            if copy.build is not None:
                continue
            gap = abs(stamp - copy.when)
            if gap <= _BUILD_PROXIMITY_SECONDS and gap < best_gap:
                best_gap = gap
                matched = copy
        if matched is not None:
            matched.build = info
            continue
        builds.append(
            _Candidate(
                ident=_build_id(entry, id_prefix),
                when=stamp,
                source="build",
                build=info,
                document=document,
            )
        )

    standalone_failed: list[_Candidate] = []
    failed_raw_ids = hst.assign_failed_ids(failed_builds)
    failed_full_ids = hst.assign_failed_ids(failed_builds, id_prefix)
    for fb, raw_fb_id, full_fb_id in reversed(list(zip(failed_builds, failed_raw_ids, failed_full_ids))):
        stamp = _parse_hst_timestamp(fb.when)
        if stamp is None:
            continue
        target_copy = copies_by_raw_id.get(fb.version) if fb.version else None
        version_ref = target_copy.ident if target_copy is not None else None
        info = _failed_build_info(fb, stamp, version_ref)
        # Never absorb a failed build that carries a name under its own id: its id must stay stable even if an earlier one is trimmed.
        if target_copy is not None and target_copy.build is None and raw_fb_id not in names:
            target_copy.build = info
            continue
        standalone_failed.append(
            _Candidate(
                ident=full_fb_id,
                when=stamp,
                source="build",
                build=info,
                document=document,
            )
        )
    standalone_failed.reverse()
    if standalone_failed:
        # Keep builds newest-first without reversing same-second order within either list.
        combined = [(item.when, 0, -i, item) for i, item in enumerate(builds)]
        combined += [(item.when, 1, -i, item) for i, item in enumerate(standalone_failed)]
        combined.sort(key=lambda triple: (triple[0], triple[1], triple[2]), reverse=True)
        builds = [item for _, _, _, item in combined]

    # 4. Discover git commits (only when enabled, not held, and inside a repository).
    commits: list[_Candidate] = []
    if is_git:
        for commit in git.log(document):
            commits.append(
                _Candidate(
                    ident=f"commit:{id_prefix}{commit.full}",
                    when=commit.when,
                    source="commit",
                    title=commit.subject,
                    commit=commit.full,
                    document=document,
                )
            )

    # 5. Apply custom version names from `.hst` (overrides commit subjects; names whose version is gone are ignored).
    if names:
        for stream in (copies, builds, commits):
            for cand in stream:
                custom = names.get(_unprefixed_id(cand.ident, id_prefix))
                if custom:
                    cand.title = custom

    minutes, before_build = history_keep.history_settings()
    keeps = {
        "copies": bool(options["enabled"] and options["keep"] != 0 and not options.get("_backup_dir_refused")),
        "keep": options["keep"],
        "git": is_git,
        "branch": spot.branch if spot is not None and history_keep.history_git() and spot.free and branch.name_in(spot, document) and not branch.programs(spot) else None,
        "minutes": minutes,
        "beforeBuild": before_build,
        "automatic": history_keep.automatic_state(document, backups.backup_directory(document, options), project_root=project_root),
        "failed": None,
    }
    merged = _merge_streams(copies, builds, commits)
    # Guarantee every version in the list has an id of its own (even from hand-edited files).
    used_ids: set[str] = set()
    for cand in merged:
        if cand.ident not in used_ids:
            used_ids.add(cand.ident)
            continue
        suffix = 2
        while f"{cand.ident}-{suffix}" in used_ids:
            suffix += 1
        cand.ident = f"{cand.ident}-{suffix}"
        used_ids.add(cand.ident)
    return merged, keeps


def _read_normalized(candidate: _Candidate, contents: git.Contents) -> str | None:
    """Read and decode a candidate's text as UTF-8 normalized to LF, or None if unavailable."""
    if candidate.source == "copy" and candidate.path is not None:
        try:
            raw = candidate.path.read_bytes()
        except OSError:
            return None
        try:
            return normalize_text(raw.decode("utf-8-sig"))
        except UnicodeDecodeError:
            return None
    if candidate.source in ("commit", "history") and candidate.document is not None and candidate.commit:
        raw = contents.read(candidate.document, candidate.commit, candidate.name)
        if raw is None:
            return None
        try:
            return normalize_text(raw.decode("utf-8-sig"))
        except UnicodeDecodeError:
            return None
    return None


def _load_meta(
    candidate: _Candidate,
    cache: HistoryCache,
    window: dict[str, str],
    contents: git.Contents,
) -> _TextMeta:
    """Return cached or freshly computed `_TextMeta` for `candidate`, keeping its text in `window` if read."""
    if candidate.source == "build":
        return _TextMeta(readable=False)

    if candidate.source == "copy" and candidate.path is not None:
        try:
            st = candidate.path.stat()
        except OSError:
            return _TextMeta(readable=False)
        key = (candidate.ident, st.st_mtime_ns, st.st_size)
        cached = cache.get_file(key)
        if cached is not None:
            return cached
        text = _read_normalized(candidate, contents)
        if text is None:
            meta = _TextMeta(readable=False)
        else:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            note_build = None
            if candidate.build is None and "BUILD NOTES" in text:
                entries = [item for item in _notes_entries(text) if item.kind in ("compiled", "partial")]
                if entries:
                    newest = max(entries, key=lambda item: item.when)
                    note_build = _build_info(newest)
            meta = _TextMeta(readable=True, content_hash=digest, note_build=note_build)
            window[candidate.ident] = text
        cache.put_file(key, meta)
        return meta

    if candidate.source in ("commit", "history") and candidate.document is not None and candidate.commit:
        key = (candidate.commit, str(candidate.document))
        cached = cache.get_commit(key)
        if cached is not None:
            return cached
        text = _read_normalized(candidate, contents)
        if text is None:
            meta = _TextMeta(readable=False)
        else:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            meta = _TextMeta(readable=True, content_hash=digest)
            window[candidate.ident] = text
        cache.put_commit(key, meta)
        return meta

    return _TextMeta(readable=False)


def _trim_window(window: dict[str, str], keep_ids: set[str]) -> None:
    for key in list(window):
        if key not in keep_ids:
            del window[key]


def _serialize_candidates(
    candidates: list[_Candidate],
    *,
    limit: int | None,
    before: str | None,
    cache: HistoryCache,
) -> tuple[list[dict], bool]:
    """Paginate, deduplicate and compute `change` lazily over `candidates`."""
    with git.Contents() as contents:
        return _page(candidates, limit, before, cache, contents)


def _page(candidates: list[_Candidate], limit: int | None, before: str | None, cache: HistoryCache, contents: git.Contents) -> tuple[list[dict], bool]:
    start = 0
    if before:
        found = next((idx for idx, item in enumerate(candidates) if item.ident == before), None)
        if found is None:
            raise KeyError(before)
        start = found + 1

    if limit == 0:
        return [], False

    results: list[dict] = []
    window: dict[str, str] = {}
    metas: dict[int, _TextMeta] = {}

    def meta_at(index: int) -> _TextMeta:
        meta = metas.get(index)
        if meta is None:
            meta = _load_meta(candidates[index], cache, window, contents)
            metas[index] = meta
        return meta

    def next_readable_after(index: int) -> int | None:
        for probe in range(index + 1, len(candidates)):
            if meta_at(probe).readable:
                return probe
        return None

    def text_at(index: int) -> str | None:
        ident = candidates[index].ident
        if ident in window:
            return window[ident]
        text = _read_normalized(candidates[index], contents)
        if text is not None:
            window[ident] = text
        return text

    more = False
    index = start
    while index < len(candidates):
        candidate = candidates[index]
        meta = meta_at(index)
        effective_build = candidate.build if candidate.build is not None else meta.note_build

        if not meta.readable:
            item = {
                "id": candidate.ident,
                "when": _format_when(candidate.when),
                "source": candidate.source,
                "title": candidate.title,
                "text": False,
                "build": effective_build,
                "change": None,
            }
            if limit is not None and len(results) >= limit:
                more = True
                break
            results.append(item)
            index += 1
            continue

        older_index = next_readable_after(index)
        older = candidates[older_index] if older_index is not None else None
        older_meta = meta_at(older_index) if older_index is not None else None

        same_text = (older_meta is not None and meta.content_hash == older_meta.content_hash)
        if same_text and candidate.source in ("copy", "history") and effective_build is None and candidate.title is None:
            index += 1
            continue

        if limit is not None and len(results) >= limit:
            more = True
            break

        if older is None or older_meta is None:
            change: dict[str, str | None] = {"what": "first", "heading": None}
        elif same_text:
            change = {"what": "same", "heading": None}
        else:
            change_key = (candidate.ident, meta.content_hash or "", older.ident, older_meta.content_hash)
            cached_change = cache.get_change(change_key)
            if cached_change is not None:
                change = cached_change
            else:
                curr_text = text_at(index)
                prev_text = text_at(older_index)
                if curr_text is None:
                    change = {"what": "same", "heading": None}
                else:
                    change = summarize_change(prev_text, curr_text)
                    cache.put_change(change_key, change)

        results.append({
            "id": candidate.ident,
            "when": _format_when(candidate.when),
            "source": candidate.source,
            "title": candidate.title,
            "text": True,
            "build": effective_build,
            "change": change,
        })
        # Keep only the older version's text in the sliding window for the very next iteration.
        _trim_window(window, {older.ident} if older is not None else set())
        index += 1

    return results, more


def list_history(
    document: Path,
    metadata_files: list[Path],
    *,
    limit: int | None = None,
    before: str | None = None,
    include_git: bool = True,
    project_root: Path | None = None,
    cache: HistoryCache | None = None,
) -> tuple[list[dict], dict[str, object], bool]:
    """Return `(versions, keeps, more)` for `document`."""
    candidates, keeps = _collect_candidates(
        document,
        metadata_files,
        include_git=include_git,
        project_root=project_root,
    )
    versions, more = _serialize_candidates(
        candidates,
        limit=limit,
        before=before,
        cache=cache if cache is not None else HistoryCache(),
    )
    return versions, keeps, more


def read_version_text(
    document: Path,
    metadata_files: list[Path],
    version_id: str,
    *,
    include_git: bool = True,
    project_root: Path | None = None,
    max_bytes: int | None = None,
) -> str:
    """Read the UTF-8 text (LF line endings) of the version named by `version_id`."""
    candidates, _ = _collect_candidates(
        document,
        metadata_files,
        include_git=include_git,
        project_root=project_root,
    )
    candidate = next((item for item in candidates if item.ident == version_id), None)
    if candidate is None:
        raise VersionNotFound(version_id)
    if candidate.source == "build":
        raise VersionTextUnavailable("Only the build was recorded for this version; its text is not kept.")
    if candidate.source == "copy" and candidate.path is not None:
        if project_root is not None and not _is_inside(candidate.path, project_root):
            raise VersionNotFound(version_id)
        try:
            size = candidate.path.stat().st_size
        except OSError as error:
            raise VersionTextUnavailable("The copy for this version cannot be read.") from error
        if max_bytes is not None and size > max_bytes:
            raise VersionTooLarge(
                f"This version is {size} bytes, over the limit of {max_bytes} (the setting serve-max-file-mb)."
            )
        try:
            raw = candidate.path.read_bytes()
        except OSError as error:
            raise VersionTextUnavailable("The copy for this version cannot be read.") from error
        try:
            return normalize_text(raw.decode("utf-8-sig"))
        except UnicodeDecodeError as error:
            raise VersionTextUnavailable("The text of this version is not UTF-8 and cannot be read.") from error
    if candidate.source in ("commit", "history") and candidate.commit:
        raw = (git if candidate.source == "commit" else branch).show_bytes(document, candidate.commit)
        if raw is None:
            raise VersionTextUnavailable("The text of this commit cannot be read.")
        if max_bytes is not None and len(raw) > max_bytes:
            raise VersionTooLarge(
                f"This version is {len(raw)} bytes, over the limit of {max_bytes} (the setting serve-max-file-mb)."
            )
        try:
            return normalize_text(raw.decode("utf-8-sig"))
        except UnicodeDecodeError as error:
            raise VersionTextUnavailable("The text of this version is not UTF-8 and cannot be read.") from error
    raise VersionTextUnavailable("This version has no readable text.")


def describe_version(
    document: Path,
    metadata_files: list[Path],
    version_id: str,
    *,
    include_git: bool = True,
    project_root: Path | None = None,
    cache: HistoryCache | None = None,
) -> dict:
    """Serialize one version by `version_id` with the exact item schema of `list_history`."""
    candidates, _ = _collect_candidates(
        document,
        metadata_files,
        include_git=include_git,
        project_root=project_root,
    )
    index = next((idx for idx, item in enumerate(candidates) if item.ident == version_id), None)
    if index is None:
        raise VersionNotFound(version_id)
    cache = cache if cache is not None else HistoryCache()
    window: dict[str, str] = {}
    with git.Contents() as contents:
        candidate = candidates[index]
        meta = _load_meta(candidate, cache, window, contents)
        effective_build = candidate.build if candidate.build is not None else meta.note_build
        if not meta.readable:
            return {
                "id": candidate.ident,
                "when": _format_when(candidate.when),
                "source": candidate.source,
                "title": candidate.title,
                "text": False,
                "build": effective_build,
                "change": None,
            }
        older_index = None
        older_meta = None
        for probe in range(index + 1, len(candidates)):
            probe_meta = _load_meta(candidates[probe], cache, window, contents)
            if probe_meta.readable:
                older_index = probe
                older_meta = probe_meta
                break
        if older_index is None or older_meta is None:
            change: dict[str, str | None] = {"what": "first", "heading": None}
        elif meta.content_hash == older_meta.content_hash:
            change = {"what": "same", "heading": None}
        else:
            older = candidates[older_index]
            change_key = (candidate.ident, meta.content_hash or "", older.ident, older_meta.content_hash)
            cached_change = cache.get_change(change_key)
            if cached_change is not None:
                change = cached_change
            else:
                curr_text = window.get(candidate.ident) or _read_normalized(candidate, contents)
                prev_text = window.get(older.ident) or _read_normalized(older, contents)
                change = {"what": "same", "heading": None} if curr_text is None else summarize_change(prev_text, curr_text)
                cache.put_change(change_key, change)
        return {
            "id": candidate.ident,
            "when": _format_when(candidate.when),
            "source": candidate.source,
            "title": candidate.title,
            "text": True,
            "build": effective_build,
            "change": change,
        }


def describe_copy(
    document: Path,
    target: Path,
    previous: Path | None = None,
    *,
    cache: HistoryCache | None = None,
    title: str | None = None,
) -> dict:
    """Serialize one backup copy `target` with the exact item schema of `list_history` without running git."""
    cache = cache if cache is not None else HistoryCache()
    candidate = _Candidate(
        ident=_copy_id(target, document),
        when=float(_backup_sort_key(target, document)[0]),
        source="copy",
        title=title,
        path=target,
        document=document,
    )
    window: dict[str, str] = {}
    with git.Contents() as contents:
        meta = _load_meta(candidate, cache, window, contents)
        if not meta.readable:
            return {
                "id": candidate.ident,
                "when": _format_when(candidate.when),
                "source": "copy",
                "title": candidate.title,
                "text": False,
                "build": meta.note_build,
                "change": None,
            }
        prev_cand = None
        prev_meta = None
        if previous is not None:
            prev_cand = _Candidate(
                ident=_copy_id(previous, document),
                when=float(_backup_sort_key(previous, document)[0]),
                source="copy",
                path=previous,
                document=document,
            )
            prev_meta = _load_meta(prev_cand, cache, window, contents)
            if not prev_meta.readable:
                prev_cand = None
                prev_meta = None
        if prev_cand is None or prev_meta is None:
            change: dict[str, str | None] = {"what": "first", "heading": None}
        elif meta.content_hash == prev_meta.content_hash:
            change = {"what": "same", "heading": None}
        else:
            change_key = (candidate.ident, meta.content_hash or "", prev_cand.ident, prev_meta.content_hash)
            cached = cache.get_change(change_key)
            if cached is not None:
                change = cached
            else:
                curr_text = window.get(candidate.ident) or _read_normalized(candidate, contents)
                prev_text = window.get(prev_cand.ident) or _read_normalized(prev_cand, contents)
                change = {"what": "same", "heading": None} if curr_text is None else summarize_change(prev_text, curr_text)
                cache.put_change(change_key, change)
        return {
            "id": candidate.ident,
            "when": _format_when(candidate.when),
            "source": "copy",
            "title": candidate.title,
            "text": True,
            "build": meta.note_build,
            "change": change,
        }


def _relative_display(document: Path, base: Path) -> str:
    """Relative POSIX path within `base` or the filename alone: never an absolute path."""
    try:
        return document.resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        return document.name


def cli_history_report(
    documents: list[Path],
    requested_metadata,
    *,
    history_all: bool = False,
) -> dict[str, object]:
    """Build the `pdfmd --history FILE --json` report."""
    from pdfmd_base import core

    cwd = Path.cwd()
    limit = None if history_all else backups.HISTORY_SHOWN
    main_doc = documents[0]
    main_path = _relative_display(main_doc, cwd)
    cache = HistoryCache()

    if len(documents) == 1:
        metadata = backups.linked_metadata(main_doc, requested_metadata)
        versions, keeps, more = list_history(main_doc, metadata, limit=limit, cache=cache)
    else:
        # Parts document: collect per-file versions (each with its own change and dedupe), then merge newest-first.
        merged_items: list[tuple[float, int, dict]] = []

        minutes, before_build = history_keep.history_settings()
        keeps = {
            "copies": False,
            "keep": -1,
            "git": False,
            "branch": None,
            "minutes": minutes,
            "beforeBuild": before_build,
            "automatic": {"count": 0, "limit": history_keep.history_limits()[0], "near": False},
            "failed": None,
        }
        for idx, doc in enumerate(documents):
            metadata = backups.linked_metadata(doc, requested_metadata)
            doc_rel = _relative_display(doc, main_doc.parent)
            prefix = f"{doc_rel}::" if idx > 0 else ""
            cands, doc_keeps = _collect_candidates(doc, metadata, id_prefix=prefix)
            if idx == 0:
                keeps = doc_keeps
            doc_versions, _ = _serialize_candidates(cands, limit=None, before=None, cache=cache)
            by_id = {cand.ident: cand.when for cand in cands}
            for order, item in enumerate(doc_versions):
                item["document"] = doc_rel
                merged_items.append((by_id.get(item["id"], 0.0), -order, item))
        merged_items.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
        all_versions = [item for _, _, item in merged_items]
        if limit is not None and len(all_versions) > limit:
            versions, more = all_versions[:limit], True
        else:
            versions, more = all_versions, False

    return {
        "format": "pdfmd-history",
        "version": 1,
        "pdfmd": core.PDFMD_VERSION,
        "path": main_path,
        "versions": versions,
        "keeps": keeps,
        "more": more,
    }
