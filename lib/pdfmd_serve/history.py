"""History routes and automatic `.backups/` version keeping of `pdfmd --serve` and `pdfmd --api`.

Handles `GET /api/history`, `POST /api/history` and `GET /api/history/text`, plus pre-save (`history-minutes`) and
pre-build (`history-before-build`) snapshot keeping for the studio server."""

from __future__ import annotations

import functools
import re
import time
from pathlib import Path

from .core import ApiError, filesystem_error, is_binary, kind_of

# Default of the setting `serve-history-page`: how many versions `GET /api/history` returns per page.
# 0 returns none; a negative number returns all in one page.
HISTORY_PAGE = 50

_POSITIVE_INT_RE = re.compile(r"^[1-9]\d*$")

_FAILURE_STATUS = {
    "permission": 403,
    "outside": 403,
    "no_space": 507,
    "not_a_folder": 409,
    "backup_setting": 400,
    "filesystem": 500,
}


def _metadata_for(path: Path, data: bytes | None = None) -> list[Path]:
    from pdfmd_base import bound, core
    from pdfmd_history import backups

    if bound() is None:
        return []
    # When we already hold the file's bytes in memory and they do not begin with YAML front matter,
    # avoid re-reading a large file just to look for front-matter `yaml:` keys.
    if data is not None:
        head = data[3:6] if data.startswith(b"\xef\xbb\xbf") else data[:3]
        if head != b"---":
            try:
                found = core.find_metadata(path.parent.resolve(), None, document_stem=path.stem, document=None)
            except (OSError, UnicodeDecodeError):
                return []
            return [] if found is core.AUTO_METADATA_DISABLED or found is None else (found if isinstance(found, list) else [found])
    return backups.linked_metadata(path, None)


def _include_git(studio) -> bool:
    """Never start git inside somebody else's opened .mdz archive."""
    if studio.archive is not None and studio.archive.record.foreign:
        return False
    return True


def _cache(studio):
    from pdfmd_history.listing import HistoryCache

    if studio.history_cache is None:
        studio.history_cache = HistoryCache()
    return studio.history_cache


def _blocked(studio) -> bool:
    """Places where the studio server never keeps version copies."""
    if studio.reader_file is not None:
        return True
    if studio.unsaved is not None:
        return True
    if studio.archive is not None and studio.archive.protected:
        return True
    return False


def effective_settings(studio) -> tuple[int | float, bool]:
    """Effective `(history-minutes, history-before-build)` for `studio` (user setup only unless overridden)."""
    from pdfmd_history.keep import history_settings

    cfg_minutes, cfg_before_build = history_settings()
    minutes = cfg_minutes if studio.history_minutes is ... else studio.history_minutes
    before_build = cfg_before_build if studio.history_before_build is ... else studio.history_before_build
    return minutes, bool(before_build)


def _studio_keeps(studio, path: Path, name: str, base_keeps: dict) -> dict:
    from pdfmd_history.keep import backup_dir_allowed
    from pdfmd_history.listing import _backup_options

    minutes, before_build = effective_settings(studio)
    failed = studio.history_failures.get(name)
    if _blocked(studio):
        copies = False
    else:
        options = _backup_options(path, _metadata_for(path))
        allowed, _ = backup_dir_allowed(path, options, studio.root)
        copies = bool(
            allowed
            and options["keep"] != 0
            and base_keeps["automatic"]["limit"] != 0
            and (minutes != 0 or before_build or options["enabled"])
        )
    return {
        **base_keeps,
        "copies": copies,
        "minutes": minutes,
        "beforeBuild": before_build,
        "failed": failed,
    }


def _never_stops(keep):
    """Whatever goes wrong with a copy, the save or build goes on. A wrong setting ends a command with UsageError, a SystemExit."""
    @functools.wraps(keep)
    def run(*args):
        from pdfmd_base import UsageError

        try:
            return keep(*args)
        except (Exception, UsageError) as error:
            from pdfmd_history.keep import classify_failure

            return {"failed": classify_failure(error), "warning": None}
    return run


@_never_stops
def keep_before_save(studio, path: Path, name: str, old_bytes: bytes) -> dict:
    """Keep a pre-save copy of `old_bytes` when `history-minutes` says to; never raises. Answers `keeps` for the save."""
    if _blocked(studio):
        return {"failed": None, "warning": None}
    from pdfmd_history.keep import keep_version

    minutes, _ = effective_settings(studio)
    result = keep_version(
        path,
        _metadata_for(path, old_bytes),
        data=old_bytes,
        mode="save",
        minutes=minutes,
        project_root=studio.root,
        last_monotonic=studio.history_last_mono.get(name),
    )
    if result.failure is not None:
        studio.history_failures[name] = result.failure
        return {"failed": result.failure, "warning": None}
    if result.checked:
        studio.history_failures.pop(name, None)
    if result.kept:
        studio.history_last_mono[name] = time.monotonic()
    return {"failed": studio.history_failures.get(name), "warning": result.warning}


@_never_stops
def keep_before_build(studio, source: Path) -> dict:
    """Keep pre-build copies of `source` and its parts when `history-before-build` is on; never raises. Answers `keeps` for the build."""
    keeps: dict = {"failed": None, "warning": None}
    if _blocked(studio):
        return keeps
    _, before_build = effective_settings(studio)
    if not before_build:
        return keeps
    from pdfmd_history.keep import keep_version

    if kind_of(source.name) == "markdown":
        _, raw_files = studio.pdf_of(source)
    else:
        raw_files = [source]
    targets: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for candidate in (source, *raw_files):
        name = studio._project_name(candidate)
        if name is None or name in seen:
            continue
        seen.add(name)
        targets.append((studio.root / name, name))

    for file_path, file_name in targets:
        try:
            raw = file_path.read_bytes()
        except OSError:
            continue
        if is_binary(raw):
            continue
        result = keep_version(
            file_path,
            _metadata_for(file_path, raw),
            data=raw,
            mode="build",
            before_build=True,
            project_root=studio.root,
        )
        if result.failure is not None:
            studio.history_failures[file_name] = result.failure
            keeps["failed"] = keeps["failed"] or result.failure
        else:
            if result.checked:
                studio.history_failures.pop(file_name, None)
            if result.kept:
                studio.history_last_mono[file_name] = time.monotonic()
            keeps["warning"] = keeps["warning"] or result.warning
    return keeps


def list_versions(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`GET /api/history?path=NAME[&limit=N][&before=ID]`."""
    from pdfmd_history.listing import list_history

    path, name = studio.resolve(query.get("path"))
    if not path.is_file():
        raise ApiError(404, "no_file", f"{name} is not a file of this project")
    raw_limit = query.get("limit")
    if raw_limit is not None and raw_limit != "":
        if not isinstance(raw_limit, str) or not _POSITIVE_INT_RE.fullmatch(raw_limit):
            raise ApiError(400, "limit", "`limit` must be a positive whole number")
        limit: int | None = int(raw_limit)
    else:
        limit = HISTORY_PAGE if studio.history_page is ... else studio.history_page
    before = query.get("before") or None
    if before is not None and not isinstance(before, str):
        raise ApiError(400, "before", "`before` must be a version id")
    try:
        versions, keeps, more = list_history(
            path,
            _metadata_for(path),
            limit=limit,
            before=before,
            include_git=_include_git(studio),
            project_root=studio.root,
            cache=_cache(studio),
        )
    except KeyError:
        raise ApiError(404, "no_version", "No version matches `before`.") from None
    return 200, {"path": name, "versions": versions, "keeps": _studio_keeps(studio, path, name, keeps), "more": more}


def keep_now(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`POST /api/history {"path": NAME}`: keeps the file as it is on disk now and returns the version."""
    from pdfmd_history.keep import keep_version
    from pdfmd_history.listing import describe_copy

    if body.keys() - {"path"}:
        raise ApiError(400, "body", "`POST /api/history` takes only `path`")
    path, name = studio.resolve(body.get("path"))
    if not path.is_file():
        raise ApiError(404, "no_file", f"{name} is not a file of this project")
    if studio.unsaved is not None:
        raise ApiError(403, "unsaved", "An unsaved text keeps no versions until it is saved to a folder of its own.")
    with studio.lock:
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise filesystem_error(error) from error
        if is_binary(raw):
            raise ApiError(415, "binary", f"{name} is not a text file")
        result = keep_version(
            path,
            _metadata_for(path, raw),
            data=raw,
            mode="explicit",
            project_root=studio.root,
        )
        if result.failure is not None:
            studio.history_failures[name] = result.failure
            status = _FAILURE_STATUS.get(result.failure["code"], 500)
            raise ApiError(status, result.failure["code"], result.failure["message"], keeps={"failed": result.failure})
        studio.history_failures.pop(name, None)
        if result.kept:
            studio.history_last_mono[name] = time.monotonic()
        version = describe_copy(path, result.path, result.previous, cache=_cache(studio))
        return 200, {"path": name, "kept": result.kept, "version": version, "keeps": {"failed": None, "warning": result.warning}}


def version_text(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`GET /api/history/text?path=NAME&id=ID`."""
    from pdfmd_history.listing import (
        VersionNotFound,
        VersionTextUnavailable,
        VersionTooLarge,
        read_version_text,
    )

    path, name = studio.resolve(query.get("path"))
    if not path.is_file():
        raise ApiError(404, "no_file", f"{name} is not a file of this project")
    ident = query.get("id")
    if not isinstance(ident, str) or not ident:
        raise ApiError(400, "id", "a version `id` is needed")
    try:
        text = read_version_text(
            path,
            _metadata_for(path),
            ident,
            include_git=_include_git(studio),
            project_root=studio.root,
            max_bytes=studio.max_file_bytes,
        )
    except VersionNotFound:
        raise ApiError(404, "no_version", "No version matches that id.") from None
    except VersionTextUnavailable as error:
        raise ApiError(410, "no_text", str(error)) from None
    except VersionTooLarge as error:
        raise ApiError(413, "file_too_large", str(error)) from None
    return 200, {"text": text}
