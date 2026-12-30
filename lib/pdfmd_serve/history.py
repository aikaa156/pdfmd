"""History routes, version naming, failed-build recording and automatic `.backups/` version keeping of
`pdfmd --serve` and `pdfmd --api`.

Handles `GET /api/history`, `POST /api/history`, `PUT /api/history/name`, `POST /api/history/git` and `GET /api/history/text`, plus
pre-save (`history-minutes`), pre-build (`history-before-build`) snapshot keeping and studio failed-build
recording (`history-keep-failed`)."""

from __future__ import annotations

import functools
import math
import re
import secrets
import time
from pathlib import Path

from .core import ApiError, filesystem_error, is_binary, kind_of, restore_line_endings

# Default of the setting `serve-history-page`: how many versions `GET /api/history` returns per page.
# 0 returns none; a negative number returns all in one page.
HISTORY_PAGE = 50

_POSITIVE_INT_RE = re.compile(r"^[1-9][0-9]{0,9}$")

_FAILURE_STATUS = {
    "permission": 403,
    "outside": 403,
    "no_space": 507,
    "not_a_folder": 409,
    "not_a_file": 409,
    "damaged": 422,
    "locked": 503,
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


def _versions_in_git(studio) -> bool:
    """Not for an opened .mdz, the person's own neither: its working folder has a new name each time, and the copies in it go into the archive."""
    return studio.archive is None


def _cache(studio):
    from pdfmd_history.listing import HistoryCache

    if studio.history_cache is None:
        studio.history_cache = HistoryCache()
    return studio.history_cache


def _blocked(studio) -> bool:
    """Places where the studio server never keeps versions, names or failed builds."""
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


def _effective_keep_failed(studio) -> int:
    from pdfmd_history.keep import history_keep_failed

    if studio.history_keep_failed is ...:
        return history_keep_failed()
    return int(studio.history_keep_failed)


def _hst_location(studio, path: Path, metadata: list[Path]) -> tuple[Path, str]:
    """Return `(hst_path, doc_tag)` for `path`, checking backup-dir containment against `studio.root`."""
    from pdfmd_history import backups
    from pdfmd_history.keep import _OutsideProject, _resolve_options, backup_dir_allowed

    options = _resolve_options(path, metadata)
    allowed, backup_dir = backup_dir_allowed(path, options, studio.root)
    if not allowed:
        raise _OutsideProject()
    hst_path = backup_dir / f"{path.stem}.hst"
    doc_tag = backups.automatic_tag(path, backup_dir).lstrip(".")
    return hst_path, doc_tag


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
    last = studio.history_last_mono.get(name)
    young = minutes > 0 and last is not None and time.monotonic() - last < minutes * 60
    if young and name in studio.history_in_git:
        return {"failed": studio.history_failures.get(name), "warning": None}
    result = keep_version(
        path,
        _metadata_for(path, old_bytes),
        data=old_bytes,
        mode="save",
        minutes=minutes,
        project_root=studio.root,
        last_monotonic=last,
        git=not young and _versions_in_git(studio),          # the last one was a copy a moment ago: git, which did not take it, is not asked again
    )
    (studio.history_in_git.add if result.ident is not None or result.age is not None else studio.history_in_git.discard)(name)
    if result.kept or result.age is not None:                # with the newest one's age known, the next saves need not ask git for it
        studio.history_last_mono[name] = time.monotonic() - (result.age or 0)
    if result.failure is not None:
        studio.history_failures[name] = result.failure
        return {"failed": result.failure, "warning": result.warning}
    if result.checked:
        studio.history_failures.pop(name, None)
    return {"failed": studio.history_failures.get(name), "warning": result.warning}


def _keeps_any(path: Path, metadata: list[Path]) -> bool:
    """Whether the document's own `backup: {keep: 0}` does not say that nothing of it is kept."""
    from pdfmd_history.keep import _resolve_options

    return _resolve_options(path, metadata)["keep"] != 0


def prepare_build(studio, source: Path) -> tuple[dict, str | None]:
    """Keep pre-build copies of `source` and its parts when `history-before-build` is on; never raises.

    Returns `(keeps, built_version_id)` where `built_version_id` is the copy id of `source` kept or matched
    before this build (or None if none was kept).
    """
    from pdfmd_base import UsageError

    keeps: dict = {"failed": None, "warning": None}
    built_version: str | None = None
    if _blocked(studio):
        return keeps, None
    try:
        _, before_build = effective_settings(studio)
        if not before_build:
            return keeps, None
        from pdfmd_history.keep import keep_in_git, keep_version

        if kind_of(source.name) == "markdown":
            _, raw_files = studio.pdf_of(source)
        else:
            raw_files = [source]
        targets: list[tuple[Path, str]] = []
        seen: set[str] = set()
        source_name = studio._project_name(source)
        for candidate in (source, *raw_files):
            name = studio._project_name(candidate)
            if name is None or name in seen:
                continue
            seen.add(name)
            targets.append((studio.root / name, name))

        texts: dict[Path, bytes] = {}
        for file_path, _ in targets:
            try:
                raw = file_path.read_bytes()
            except OSError:
                continue
            if not is_binary(raw):
                texts[file_path] = raw
        # In a git repository the document and its parts are one version; what git does not take (a file it ignores) is copied below.
        main = studio.root / source_name if source_name is not None else None
        apart = set(texts)
        if main in texts:
            found, together = {}, {}
            for file_path, raw in texts.items():
                try:
                    found[file_path] = _metadata_for(file_path, raw)
                    if _keeps_any(file_path, found[file_path]):
                        together[file_path] = raw
                except UsageError:                               # a wrong setting costs this one file its version, and is said below
                    pass
            settings = dict.fromkeys(file for path in together for file in found[path])
            in_git = keep_in_git(main, together, list(settings), "build") if main in together and _versions_in_git(studio) else None
            if in_git is not None:
                result, left = in_git
                apart = set(left) | (set(texts) - set(together))
                built_version, keeps["warning"] = result.ident, result.warning
                for file_path, file_name in targets:
                    if file_path in texts and file_path not in apart:
                        studio.history_failures.pop(file_name, None)
                        studio.history_in_git.add(file_name)
                        studio.history_last_mono[file_name] = time.monotonic()

        for file_path, file_name in targets:
            if file_path not in apart:
                continue
            raw = texts[file_path]
            result = keep_version(
                file_path,
                _metadata_for(file_path, raw),
                data=raw,
                mode="build",
                before_build=True,
                project_root=studio.root,
                git=False,
            )
            if result.kept:
                studio.history_last_mono[file_name] = time.monotonic()
            if file_name == source_name:
                built_version = result.version_id(file_path)
            if result.failure is not None:
                studio.history_failures[file_name] = result.failure
                keeps["failed"] = keeps["failed"] or result.failure
            else:
                if result.checked:
                    studio.history_failures.pop(file_name, None)
                keeps["warning"] = keeps["warning"] or result.warning
        return keeps, built_version
    except (Exception, UsageError) as error:
        from pdfmd_history.keep import classify_failure

        failure = classify_failure(error)
        keeps["failed"] = keeps["failed"] or failure
        return keeps, built_version


def keep_before_build(studio, source: Path) -> dict:
    """Keep pre-build copies of `source` and its parts when `history-before-build` is on; never raises. Answers `keeps` for the build."""
    return prepare_build(studio, source)[0]


def _extract_engine(answer: dict, requested: str) -> str | None:
    result = answer.get("result")
    if isinstance(result, dict):
        eng = result.get("engine")
        if isinstance(eng, dict):
            for key in ("used", "chosen", "requested"):
                value = eng.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        elif isinstance(eng, str) and eng.strip():
            return eng.strip()
    return requested.strip() or None


def _extract_seconds(answer: dict, elapsed: float) -> float:
    result = answer.get("result")
    if isinstance(result, dict):
        timings = result.get("timings")
        if isinstance(timings, dict):
            total = timings.get("total_s")
            if isinstance(total, (int, float)) and not isinstance(total, bool) and math.isfinite(total) and total >= 0:
                return round(float(total), 1)
    return round(max(0.0, float(elapsed)), 1)


def _extract_error(answer: dict) -> str:
    from pdfmd_history.hst import sanitize_error_sentence

    err = answer.get("error")
    if isinstance(err, dict):
        for key in ("summary", "message"):
            value = err.get(key)
            if isinstance(value, str) and value.strip():
                return sanitize_error_sentence(value)
    return "The build failed."


def _extract_line(answer: dict, doc_name: str) -> int | None:
    place = answer.get("place")
    if isinstance(place, dict):
        line = place.get("line")
        if isinstance(line, int) and not isinstance(line, bool) and line > 0:
            if place.get("file") in (None, doc_name):
                return line
    return None


def record_failed_build(
    studio,
    source: Path,
    answer: dict,
    *,
    elapsed: float,
    engine: str = "",
    version_id: str | None = None,
    keeps: dict | None = None,
) -> dict:
    """Record a failed studio build in `source`'s `.hst`; never raises and never records a stopped build."""
    from pdfmd_base import UsageError
    from pdfmd_history import hst
    from pdfmd_history.keep import _now, classify_failure

    current_keeps = dict(keeps) if keeps is not None else {"failed": None, "warning": None}
    if _blocked(studio) or answer.get("ok") or answer.get("stopped"):
        return current_keeps
    name = studio._project_name(source)
    if name is None:
        return current_keeps
    source_path = studio.root / name
    try:
        limit = _effective_keep_failed(studio)
        if limit == 0:
            return current_keeps
        hst_path, doc_tag = _hst_location(studio, source_path, _metadata_for(source_path))
        item = hst.FailedBuild(
            when=_now().strftime("%Y-%m-%d %H:%M:%S"),
            error=_extract_error(answer),
            bid=secrets.token_hex(4),
            seconds=_extract_seconds(answer, elapsed),
            engine=_extract_engine(answer, engine),
            version=version_id,
            line=_extract_line(answer, name),
            doc_tag=doc_tag,
            file=source_path.name,
        )
        hst.record_failed_build(
            hst_path,
            item,
            source_path.name,
            keep=limit,
            document=source_path,
            project_root=studio.root,
        )
        if current_keeps.get("failed") is None:
            studio.history_failures.pop(name, None)
    except (Exception, UsageError) as error:
        failure = classify_failure(error, for_hst=True)
        studio.history_failures[name] = failure
        current_keeps["failed"] = current_keeps.get("failed") or failure
    return current_keeps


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
    if not _versions_in_git(studio):
        keeps["branch"] = None
    return 200, {"path": name, "versions": versions, "keeps": {**_studio_keeps(studio, path, name, keeps), "offerGit": _offers_git(studio)}, "more": more}


def keep_now(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`POST /api/history {"path": NAME[, "text": TEXT]}`: keeps the file as it is on disk now, or TEXT, the text of an open window that is
    not saved yet (with the BOM and the line endings of the file; nothing but the copy is written), and returns the version."""
    from pdfmd_base import UsageError
    from pdfmd_history import hst
    from pdfmd_history.keep import copy_id, keep_version
    from pdfmd_history.listing import describe_copy, describe_version

    if body.keys() - {"path", "text"}:
        raise ApiError(400, "body", "`POST /api/history` takes `path` and an optional `text`")
    text = body.get("text")
    if text is not None and not isinstance(text, str):
        raise ApiError(400, "text", "`text` must be a string")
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
        if text is not None:
            bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
            try:
                raw = bom + restore_line_endings(raw[len(bom):], text.replace("\r\n", "\n").encode("utf-8"))
            except UnicodeEncodeError as error:
                raise ApiError(400, "text", "`text` holds half a character") from error
        metadata = _metadata_for(path, raw)
        result = keep_version(
            path,
            metadata,
            data=raw,
            mode="explicit",
            project_root=studio.root,
            git=_versions_in_git(studio),
        )
        if result.failure is not None:
            studio.history_failures[name] = result.failure
            status = _FAILURE_STATUS.get(result.failure["code"], 500)
            raise ApiError(status, result.failure["code"], result.failure["message"], keeps={"failed": result.failure})
        studio.history_failures.pop(name, None)
        if result.kept:
            studio.history_last_mono[name] = time.monotonic()
        if result.ident is not None:
            studio.history_in_git.add(name)
            version = describe_version(path, metadata, result.ident, project_root=studio.root, cache=_cache(studio))
            return 200, {"path": name, "kept": result.kept, "version": version, "keeps": {"failed": None, "warning": result.warning}}
        title = None
        try:
            hst_path, doc_tag = _hst_location(studio, path, metadata)
            seed = hst.unpacked_history_file(path, hst_path, project_root=studio.root)
            read_path = seed if seed is not None else hst_path
            read_tag = doc_tag if seed is None else ""
            names, _ = hst.read_names_checked(read_path, doc_tag=read_tag, project_root=studio.root)
            title = names.get(copy_id(result.path, path))
        except (Exception, UsageError):
            pass
        version = describe_copy(path, result.path, result.previous, cache=_cache(studio), title=title)
        return 200, {"path": name, "kept": result.kept, "version": version, "keeps": {"failed": None, "warning": result.warning}}


def name_version(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`PUT /api/history/name {"path": NAME, "id": ID, "name": TEXT}`: gives a version a name or clears it.

    `id: "now"` keeps the file as it is on disk first (the way of `POST /api/history`) and names that version.
    Returns `{"path": NAME, "version": ...}` where `version` has the exact schema of `GET /api/history`.
    """
    from pdfmd_base import UsageError
    from pdfmd_history import hst
    from pdfmd_history.keep import being_named, classify_failure, keep_version
    from pdfmd_history.listing import VersionNotFound, _collect_candidates, describe_version

    if body.keys() - {"path", "id", "name"}:
        raise ApiError(400, "body", "`PUT /api/history/name` takes `path`, `id` and `name`")
    path, name = studio.resolve(body.get("path"))
    if not path.is_file():
        raise ApiError(404, "no_file", f"{name} is not a file of this project")
    if studio.unsaved is not None:
        raise ApiError(403, "unsaved", "An unsaved text keeps no versions until it is saved to a folder of its own.")
    ident = body.get("id")
    if not isinstance(ident, str) or not ident:
        raise ApiError(400, "id", "a version `id` is needed")
    try:
        title = hst.validate_name(body.get("name"))
    except ValueError as error:
        raise ApiError(400, "name", str(error)) from None

    with studio.lock:
        try:
            raw = path.read_bytes() if ident == "now" else None
        except OSError as error:
            raise filesystem_error(error) from error
        if raw is not None and is_binary(raw):
            raise ApiError(415, "binary", f"{name} is not a text file")
        metadata = _metadata_for(path, raw)

        # Verify `.hst` target before keeping a new snapshot for `id: "now"` so broken `.hst` never leaves an orphan copy.
        try:
            hst_path, doc_tag = _hst_location(studio, path, metadata)
            hst.check_hst_target(hst_path, project_root=studio.root, write=True)
            seed = hst.unpacked_history_file(path, hst_path, project_root=studio.root)
            hst.read_raw_strict(hst_path, project_root=studio.root, seed=seed)
        except (Exception, UsageError) as error:
            failure = classify_failure(error, for_hst=True)
            studio.history_failures[name] = failure
            status = _FAILURE_STATUS.get(failure["code"], 500)
            raise ApiError(status, failure["code"], failure["message"], keeps={"failed": failure}) from None

        if ident == "now":
            result = keep_version(
                path,
                metadata,
                data=raw,
                mode="explicit",
                project_root=studio.root,
                git=_versions_in_git(studio),
            )
            if result.failure is not None:
                studio.history_failures[name] = result.failure
                status = _FAILURE_STATUS.get(result.failure["code"], 500)
                raise ApiError(status, result.failure["code"], result.failure["message"], keeps={"failed": result.failure})
            if result.kept:
                studio.history_last_mono[name] = time.monotonic()
            target_id = result.version_id(path)
        else:
            candidates, _ = _collect_candidates(
                path,
                metadata,
                include_git=_include_git(studio),
                project_root=studio.root,
            )
            if not any(item.ident == ident for item in candidates):
                raise ApiError(404, "no_version", "No version matches that id.")
            target_id = ident
        held = being_named(path, target_id)
        held.__enter__()

    # Do not hold `studio.lock` while waiting for the `.hst` lock so saves of project files are never blocked.
    try:
        hst.set_version_name(
            hst_path,
            target_id,
            title,
            path.name,
            doc_tag=doc_tag,
            document=path,
            project_root=studio.root,
        )
    except (Exception, UsageError) as error:
        failure = classify_failure(error, for_hst=True)
        studio.history_failures[name] = failure
        status = _FAILURE_STATUS.get(failure["code"], 500)
        raise ApiError(status, failure["code"], failure["message"], keeps={"failed": failure}) from None
    finally:
        held.__exit__(None, None, None)

    studio.history_failures.pop(name, None)
    try:
        version = describe_version(
            path,
            metadata,
            target_id,
            include_git=_include_git(studio),
            project_root=studio.root,
            cache=_cache(studio),
        )
    except VersionNotFound:
        raise ApiError(404, "no_version", "No version matches that id.") from None
    return 200, {"path": name, "version": version}


_NOT_BEGUN = {
    "held": (403, "This file came from somebody else: git is not started in it."),
    "there": (409, "There is a git repository here already."),
    "no_git": (501, "git is not installed."),
    "place": (403, "This folder holds too much for a repository: open a folder of its own for the text."),
    "cloud": (403, "Another program carries this folder to a cloud, which can spoil a git repository."),
}


def _offers_git(studio) -> bool:
    """Whether the History window may offer to start a repository in the project's folder."""
    from pdfmd_history import branch
    from pdfmd_history.keep import history_git

    return not _blocked(studio) and studio.archive is None and history_git() and branch.why_not_begin(studio.root) is None


def use_git(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`POST /api/history/git {"path": NAME}`: starts a git repository in the project's folder (the person asked for it) and keeps the first version of the
    text there. No file is added to the person's own branch, and no commit made on it."""
    from pdfmd_history import branch
    from pdfmd_history.keep import history_git

    if body.keys() - {"path"}:
        raise ApiError(400, "body", "`POST /api/history/git` takes `path`")
    path, name = studio.resolve(body.get("path"))
    if not path.is_file():
        raise ApiError(404, "no_file", f"{name} is not a file of this project")
    with studio.lock:
        if _blocked(studio) or studio.archive is not None:
            raise ApiError(403, "place", "The versions of this text do not go to git.")
        if not history_git():
            raise ApiError(409, "off", "The setting history-git is off.")
        reason = branch.why_not_begin(studio.root)
        if reason is not None:
            status, message = _NOT_BEGUN[reason]
            raise ApiError(status, reason, message)
        if not branch.begin(studio.root):
            raise ApiError(500, "git", "git could not start a repository in this folder.")
    return keep_now(studio, query, {"path": body["path"]})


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
