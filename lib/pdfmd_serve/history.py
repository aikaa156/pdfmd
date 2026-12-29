"""History routes of `pdfmd --serve` and `pdfmd --api`: `GET /api/history` and `GET /api/history/text`.

Reading only: lists copies, commits and `.hst` builds for one file of the project with pagination (`limit`, `before`),
in-memory caching (never written to disk), and fetches the text of one version by its stable id."""

from __future__ import annotations

import re
from pathlib import Path

from .core import ApiError

# Default of the setting `serve-history-page`: how many versions `GET /api/history` returns per page.
# 0 returns none; a negative number returns all in one page.
HISTORY_PAGE = 50

_POSITIVE_INT_RE = re.compile(r"^[1-9]\d*$")


def _metadata_for(path: Path) -> list[Path]:
    from pdfmd_base import bound
    from pdfmd_history import backups

    if bound() is None:
        return []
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
    return 200, {"path": name, "versions": versions, "keeps": keeps, "more": more}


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
