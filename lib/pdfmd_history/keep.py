"""Automatic and explicit versions for the studio server: commits of the branch `pdfmd/history` in a git repository (`branch.py`, the setting
`history-git`), copies in `.backups/` everywhere else and whenever git does not take one.

Uses the single writing, naming, containment and retention mechanism of `pdfmd_history` (`record.py` and
`backups.py`): never overwrites an existing snapshot, finds the newest version from directory metadata without
reading every copy, clears only its own copies (`history-keep`) and none when the list cannot be read, and turns
filesystem or containment errors into structured `keeps.failed` reports instead of stopping saves or builds.

Core seam: reads `core.config_options`, `core.option_flag`, `core.option_flag_number`,
`core.resolve_backup_options`, `core.backup_directory`, `core.backup_notice`.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import math
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pdfmd_base import UsageError, bound, core

from . import backups, branch, hst, record

# Defaults of the user-only settings `options.history-minutes` and `options.history-before-build`.
# `history-minutes`: 15 by default; 0 = none by time; negative = at every save.
# `history-before-build`: on by default.
# `history-keep`: the newest 50 automatic copies of a text stay; 0 = none are made, negative = all stay.
# `history-warn-percent`: say so once when 20 % of them are left; 0 or negative = never.
# `history-git`: in a git repository the versions are commits of a branch of their own; off = copies there too.
# `history-picture-mb`: a picture above this size stays out of them; 0 = no picture goes in, negative = every one.
# `history-keep-failed`: the newest 20 failed studio builds stay in `.hst`; 0 = none recorded, negative = all stay.
HISTORY_MINUTES = 15
HISTORY_BEFORE_BUILD = True
HISTORY_KEEP = 50
HISTORY_WARN_PERCENT = 20
HISTORY_KEEP_FAILED = 20
HISTORY_GIT = True
HISTORY_PICTURE_MB = 10


class _OutsideProject(Exception):
    """The backup folder or target escapes the project or trusted roots."""


@dataclass(frozen=True)
class KeepResult:
    kept: bool
    path: Path | None = None
    previous: Path | None = None
    failure: dict[str, str] | None = None
    checked: bool = False
    warning: dict | None = None
    ident: str | None = None         # the version's id where it is not a copy at `path`
    age: float | None = None         # seconds since the newest version, when that is why none was kept

    def version_id(self, document: Path) -> str | None:
        return self.ident or (copy_id(self.path, document) if self.path is not None else None)


def _now() -> datetime:
    return datetime.now()


def _monotonic() -> float:
    return time.monotonic()


def _clean_minutes(value: float) -> int | float:
    if value == int(value):
        return int(value)
    return value


def history_settings() -> tuple[int | float, bool]:
    """Read `(history-minutes, history-before-build)` from the person's own config only."""
    if bound() is None:
        return HISTORY_MINUTES, HISTORY_BEFORE_BUILD
    options = core.config_options()
    raw_minutes = options.get("history-minutes")
    parsed_minutes = core.option_flag_number(raw_minutes)
    if parsed_minutes is None or not math.isfinite(parsed_minutes):
        minutes: int | float = HISTORY_MINUTES
    else:
        minutes = _clean_minutes(parsed_minutes)
    raw_build = options.get("history-before-build")
    parsed_build = core.option_flag(raw_build) if raw_build is not None else None
    before_build = HISTORY_BEFORE_BUILD if parsed_build is None else parsed_build
    return minutes, before_build


def history_limits() -> tuple[int, float]:
    """Read `(history-keep, history-warn-percent)` from the person's own config only."""
    if bound() is None:
        return HISTORY_KEEP, HISTORY_WARN_PERCENT
    options = core.config_options()
    numbers = []
    for name, default in (("history-keep", HISTORY_KEEP), ("history-warn-percent", HISTORY_WARN_PERCENT)):
        number = core.option_flag_number(options.get(name))
        numbers.append(default if number is None or not math.isfinite(number) else number)
    return int(numbers[0]), min(numbers[1], 100)


def history_keep_failed() -> int:
    """Read `history-keep-failed` from the person's own config only (default 20; 0 = none, negative = all)."""
    if bound() is None:
        return HISTORY_KEEP_FAILED
    number = core.option_flag_number(core.config_options().get("history-keep-failed"))
    if number is None or not math.isfinite(number):
        return HISTORY_KEEP_FAILED
    return int(number)


def history_git() -> bool:
    """Read `history-git` from the person's own config only."""
    raw = core.config_options().get("history-git") if bound() is not None else None
    parsed = core.option_flag(raw) if raw is not None else None
    return HISTORY_GIT if parsed is None else parsed


def history_picture_bytes() -> float:
    """Read `history-picture-mb` from the person's own config only, as bytes (negative = no limit)."""
    number = core.option_flag_number(core.config_options().get("history-picture-mb")) if bound() is not None else None
    megabytes = HISTORY_PICTURE_MB if number is None or not math.isfinite(number) else number
    return megabytes * 1024 * 1024


def copy_id(path: Path, document: Path, prefix: str = "") -> str:
    """Stable identifier for a backup copy without exposing absolute paths."""
    try:
        resolved = path.resolve()
        home = document.parent.resolve()
    except OSError:
        resolved = path
        home = document.parent
    try:
        rel = resolved.relative_to(home).as_posix()
        return f"copy:{prefix}{rel}"
    except ValueError:
        try:
            way = os.path.relpath(str(resolved.parent), str(home)).replace(os.sep, "/")
        except ValueError:  # different drive on Windows
            way = str(resolved.parent).replace(os.sep, "/")
        folder_hash = hashlib.sha256(way.encode("utf-8", "surrogatepass")).hexdigest()[:12]
        return f"copy:{prefix}@{folder_hash}/{path.name}"


def _warns_from(limit: int, percent: float) -> int | None:
    """The number of automatic copies at which the person is told, or None."""
    return max(1, math.ceil(limit * (100 - percent) / 100)) if limit > 0 and percent > 0 else None


# The versions whose name is on its way into a `.hst`, as (document, id): the wait for that file's lock is outside the studio's, and a save in between must not clear them.
_BEING_NAMED: set[tuple[str, str]] = set()


@contextlib.contextmanager
def being_named(document: Path, ident: str):
    """Held from the look for the version (under the studio's lock) until its name is written."""
    item = (str(document.resolve()), ident)
    _BEING_NAMED.add(item)
    try:
        yield
    finally:
        _BEING_NAMED.discard(item)


def _effective_hst_for_read(document: Path, backup_dir: Path, project_root: Path | None) -> tuple[Path, str]:
    hst_path = backup_dir / f"{document.stem}.hst"
    if not os.path.lexists(hst_path):
        seed = hst.unpacked_history_file(document, hst_path, project_root=project_root)
        if seed is not None:
            hst_path = seed
    return hst_path, backups.automatic_tag(document, hst_path.parent).lstrip(".")


def automatic_state(document: Path, backup_dir: Path, *, project_root: Path | None = None) -> dict:
    """How many unnamed automatic copies of `document` lie in `backup_dir`, how many stay, and whether few are left."""
    limit, percent = history_limits()
    own = backups.automatic_name_regex(document, backup_dir)
    hst_path, doc_tag = _effective_hst_for_read(document, backup_dir, project_root)
    named, _ = hst.read_names_checked(hst_path, doc_tag=doc_tag, project_root=project_root)
    try:
        with os.scandir(backup_dir) as entries:
            count = sum(
                1 for entry in entries
                if own.match(entry.name)
                and entry.is_file(follow_symlinks=False)
                and copy_id(Path(entry.path), document) not in named
            )
    except OSError:
        count = 0
    first = _warns_from(limit, percent)
    return {"count": count, "limit": limit, "near": first is not None and count >= first}


def _leave_out_of_git(backup_dir: Path, document: Path) -> None:
    """A `.gitignore` in the backup folder for the automatic copies alone; the person's own copies there can still be committed.

    One that exists is the person's, and a folder that holds the document itself gets none."""
    if backup_dir.resolve() in document.resolve().parents:
        return
    lines = f"# written by pdfmd: automatic copies stay out of git\n*{backups.AUTOMATIC_TAIL}\n/.gitignore\n"
    with contextlib.suppress(OSError):
        record._write_exclusive(backup_dir / ".gitignore", lines.encode("utf-8"))


def _is_inside(path: Path, resolved_root: Path) -> bool:
    try:
        path.resolve().relative_to(resolved_root)
        return True
    except (OSError, ValueError):
        return False


def _resolve_options(document: Path, metadata_files: list[Path]) -> dict:
    if bound() is not None:
        return core.resolve_backup_options(document, metadata_files, True, automatic=False)
    return {**record.DEFAULT_BACKUP_OPTIONS, "enabled": True}


def _backup_directory(document: Path, options: dict) -> Path:
    if bound() is not None:
        return core.backup_directory(document, options)
    return backups.backup_directory(document, options)


def backup_dir_allowed(document: Path, options: dict, project_root: Path | None) -> tuple[bool, Path]:
    """Return `(allowed, backup_dir)` checking both pdfmd containment and `project_root`."""
    backup_dir = _backup_directory(document, options)
    if options.get("_backup_dir_refused"):
        return False, backup_dir
    if project_root is not None and not _is_inside(backup_dir, project_root.resolve()):
        return False, backup_dir
    return True, backup_dir


def classify_failure(error: BaseException, *, for_hst: bool = False) -> dict[str, str]:
    """Turn a snapshot or `.hst` failure into `{code, message}` suitable for `keeps.failed`."""
    lead = "Could not update the history file" if for_hst else "Could not keep a version"
    if isinstance(error, (_OutsideProject, hst.HstOutsideProject)):
        detail = "the history path points outside the project." if for_hst else "the backup folder points outside the project."
        return {"code": "outside", "message": f"{lead}: {detail}"}
    if isinstance(error, hst.HstDamaged):
        return {"code": "damaged", "message": f"{lead}: the history file is damaged and cannot be read as UTF-8."}
    if isinstance(error, hst.HstLockTimeout):
        waited = f" (waited {error.seconds:g} s)" if error.seconds is not None else ""
        return {"code": "locked", "message": f"{lead}: another program is writing the history file{waited}."}
    if isinstance(error, UsageError):
        return {"code": "backup_setting", "message": f"{lead}: {error}"}
    if isinstance(error, IsADirectoryError):
        return {"code": "not_a_file", "message": f"{lead}: the history path is a folder, not a file."}
    if isinstance(error, (NotADirectoryError, FileExistsError)):
        return {"code": "not_a_folder", "message": f"{lead}: the backup path is a file, not a folder."}
    if isinstance(error, PermissionError) or (isinstance(error, OSError) and error.errno == errno.EROFS):
        detail = "you may not write it." if for_hst else "you may not write in the backup folder."
        return {"code": "permission", "message": f"{lead}: {detail}"}
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", None)):
        return {"code": "no_space", "message": f"{lead}: the disk is full."}
    if isinstance(error, OSError):
        detail = error.strerror or str(error)
        return {"code": "filesystem", "message": f"{lead}: {detail}"}
    return {"code": "filesystem", "message": f"{lead}: {error}"}


def _scan_dir_snapshots(folder: Path, document: Path, resolved_root: Path | None) -> tuple[list, list, list, bool]:
    """The copies of `document` in `folder`, from names and times alone: `(sure, automatic, others, complete)`, each the oldest first.

    `sure` are the names that can only be a copy of this very text, taken at the time they say: the automatic ones, and pdfmd's own
    dated forms where the folder stands beside the document (a shared one may hold another text of the same name). Only these say how
    old the newest version is, and only the automatic ones are ever cleared. `others` begin with the document's name: they save a copy
    when they hold the very same bytes, and mean nothing otherwise. What is missed here costs one copy more, never one less."""
    automatic_name = backups.automatic_name_regex(document, folder)
    plain = [] if backups.automatic_tag(document, folder) else backups._plain_backup_patterns(document)
    prefix = document.name + "."
    sure, automatic, others, complete = [], [], [], True
    with os.scandir(folder) as entries:
        for entry in entries:
            name = entry.name
            if name.endswith(hst.HST_SUFFIX):
                continue
            own = bool(automatic_name.match(name))
            dated = own or any(pattern.match(name) for pattern in plain)
            if not dated and (not name.startswith(prefix) or name.endswith(backups.AUTOMATIC_TAIL) or backups._belongs_to_sibling(name, document)):
                continue
            try:
                if not entry.is_file():
                    continue
                path = Path(entry.path)
                if entry.is_symlink() and resolved_root is not None and not _is_inside(path, resolved_root):
                    continue
                item = (record.backup_sort_key_from_parts(name, entry.stat().st_mtime, document), path)
            except OSError:
                complete = False
                continue
            (sure if dated else others).append(item)
            if own and not entry.is_symlink():
                automatic.append(item)
    for found in (sure, automatic, others):
        found.sort(key=lambda item: item[0])
    return sure, automatic, others, complete


def _bytes_match(snapshot: Path, data: bytes) -> bool:
    """Fast check whether `snapshot` has the exact bytes `data` (reads nothing when sizes differ)."""
    try:
        if snapshot.stat().st_size != len(data):
            return False
        return snapshot.read_bytes() == data
    except OSError:
        return False


def _same_notice(backup_dir: Path, options: dict) -> None:
    """Emit the first-time `.backups/` notice without ever writing to stdout (JSON API / server)."""
    if bound() is None:
        return
    with contextlib.redirect_stdout(sys.stderr):
        core.backup_notice(backup_dir, options)


# The pictures that were named as too large, once each while pdfmd runs.
_NAMED: set[str] = set()
_REASON = {"save": "before a save", "build": "before a build", "explicit": "kept on request"}


def keep_in_git(document: Path, texts: dict[Path, bytes], metadata_files: list[Path], mode: str) -> tuple[KeepResult, tuple[Path, ...]] | None:
    """One version of `document` with `texts` (path -> bytes, the document among them) on the git branch, and those of `texts` that git did not take.

    None when the versions of this folder are copies, or git did not take this one."""
    if not history_git():
        return None
    limit = history_picture_bytes()
    kept = branch.keep(document, texts, metadata_files, f"{document.name}: {_REASON[mode]}", _now(), largest=limit)
    if kept is None:
        return None
    warning = None
    large = [path for path in kept.too_big if str(path) not in _NAMED] if limit > 0 else []
    if kept.begun:
        spot = branch.look(document.parent)
        name = spot.branch if spot is not None else ""
        warning = {"kind": "branch", "file": document.name, "branch": name,
                   "message": f"The versions of {document.name} are now commits of the git branch {name}. Your own branch and files are not touched; "
                              "`git push --all` would send this branch along."}
    elif large:
        _NAMED.add(str(large[0]))
        megabytes = f"{limit / 1024 / 1024:g}"
        warning = {"kind": "picture", "file": large[0].name, "limit": megabytes,
                   "message": f"{large[0].name} is larger than {megabytes} MB and stays out of the versions; to keep it, raise `history-picture-mb` (pdfmd --setup)."}
    return KeepResult(kept=kept.made, checked=True, ident=f"history:{kept.commit}", warning=warning), kept.left


def _young_in_git(document: Path, minutes: float, last_monotonic: float | None) -> float | None:
    """The age in seconds of the newest version that this working folder has on the git branch when it is younger than `minutes`, else None."""
    if minutes <= 0 or not history_git():
        return None
    newest = branch.log(document, 1, here=True)
    if not newest:
        return None
    age = _now().timestamp() - newest[0].when
    if age < 0:                      # it says it is from the future: a clock that was wrong
        age = _monotonic() - last_monotonic if last_monotonic is not None else math.inf
    return age if age < minutes * 60 else None


def keep_version(
    document: Path,
    metadata_files: list[Path],
    *,
    data: bytes | None = None,
    mode: str = "save",
    minutes: int | float | None = None,
    before_build: bool | None = None,
    project_root: Path | None = None,
    last_monotonic: float | None = None,
    git: bool = True,
) -> KeepResult:
    """Keep the bytes of `document` as a version, according to `mode`: on the branch of its git repository, else (or with `git` off) as a copy in its backup folder.

    `mode`:
      - `"save"`: pre-save periodic snapshot (`minutes`: 0 = none, negative = every save, >0 = when older than N min
        or no version exists yet).
      - `"build"`: pre-build snapshot (when `before_build` is on and disk differs from newest version).
      - `"explicit"`: `POST /api/history` (always keeps when disk differs from newest version, even if automatic
        settings or `backup.keep: 0` are off).
    """
    cfg_minutes, cfg_before_build = history_settings()
    eff_minutes = cfg_minutes if minutes is None else minutes
    eff_before_build = cfg_before_build if before_build is None else before_build

    if mode == "save" and eff_minutes == 0:
        return KeepResult(kept=False, checked=False)
    if mode == "build" and not eff_before_build:
        return KeepResult(kept=False, checked=False)

    try:
        options = _resolve_options(document, metadata_files)
        limit, percent = history_limits()
        if mode in ("save", "build") and options["keep"] == 0:
            return KeepResult(kept=False, checked=False)
        if git:
            age = _young_in_git(document, eff_minutes, last_monotonic) if mode == "save" else None
            if age is not None:
                return KeepResult(kept=False, age=age)
            in_git = keep_in_git(document, {document: document.read_bytes() if data is None else data}, metadata_files, mode)
            if in_git is not None:
                return in_git[0]
        if mode in ("save", "build") and limit == 0:         # it counts the copies alone
            return KeepResult(kept=False, checked=False)
        resolved_root = project_root.resolve() if project_root is not None else None
        allowed, backup_dir = backup_dir_allowed(document, options, resolved_root)
        if not allowed:
            raise _OutsideProject()
        if os.path.lexists(backup_dir):
            if backup_dir.is_symlink() and resolved_root is not None and not _is_inside(backup_dir, resolved_root):
                raise _OutsideProject()
            if not backup_dir.is_dir():
                raise NotADirectoryError(errno.ENOTDIR, "Not a directory", str(backup_dir))

        # Names and times only: no copy is read for this.
        sure: list[tuple[tuple, Path]] = []
        others: list[tuple[tuple, Path]] = []
        automatic: list[tuple[tuple, Path]] = []
        list_complete, seen_dirs = True, set()
        for folder in (backup_dir, *backups.backup_folders(document, options)):
            if not folder.is_dir():
                continue
            resolved = folder.resolve()
            if resolved in seen_dirs or (resolved_root is not None and not _is_inside(resolved, resolved_root)):
                continue
            try:
                found, own, rest, complete = _scan_dir_snapshots(folder, document, resolved_root)
            except OSError:
                if not seen_dirs:
                    raise            # the folder that is written to
                complete, found, own, rest = False, [], [], []
            if not seen_dirs:
                automatic = own
            seen_dirs.add(resolved)
            list_complete = list_complete and complete
            sure += found
            others += rest
        sure.sort(key=lambda item: item[0])
        others.sort(key=lambda item: item[0])
        newest_key, newest = sure[-1] if sure else (None, None)
        older = sure[-2][1] if len(sure) > 1 else None

        # Read named version ids from `.hst` for automatic modes so named automatic copies are never counted or pruned.
        # If `.hst` exists and is unreadable, damaged, a folder or leaves the project, skip pruning and report it without stopping the save.
        waiting = {ident for owner, ident in list(_BEING_NAMED) if owner == str(document.resolve())}        # read before the names: what leaves here later stands there
        named_ids: dict[str, str] = {}
        hst_failure: dict[str, str] | None = None
        if mode in ("save", "build"):
            hst_path, doc_tag = _effective_hst_for_read(document, backup_dir, resolved_root)
            named_ids, hst_error = hst.read_names_checked(hst_path, doc_tag=doc_tag, project_root=resolved_root)
            if hst_error is not None:
                list_complete = False
                hst_failure = classify_failure(hst_error, for_hst=True)

        now = _now()
        if mode == "save" and newest is not None and eff_minutes > 0:
            now_ts = now.timestamp()
            newest_ts = float(newest_key[0])
            if now_ts >= newest_ts:
                elapsed = now_ts - newest_ts
            elif last_monotonic is not None:
                elapsed = _monotonic() - last_monotonic
            else:            # the newest says it is from the future (a clock that was wrong): nothing is known, so one is kept
                elapsed = math.inf
            if elapsed < float(eff_minutes) * 60.0:
                return KeepResult(kept=False, path=newest, previous=older, failure=hst_failure, checked=hst_failure is not None)

        raw = document.read_bytes() if data is None else data
        if newest is not None and _bytes_match(newest, raw):
            return KeepResult(kept=False, path=newest, previous=older, failure=hst_failure, checked=True)
        if others and (newest_key is None or others[-1][0] > newest_key) and _bytes_match(others[-1][1], raw):
            return KeepResult(kept=False, path=others[-1][1], previous=newest, failure=hst_failure, checked=True)

        backup_dir.mkdir(parents=True, exist_ok=True)
        if resolved_root is not None and not _is_inside(backup_dir, resolved_root):
            raise _OutsideProject()
        _leave_out_of_git(backup_dir, document)
        _same_notice(backup_dir, options)

        stamp_now = now
        if newest_key is not None and float(newest_key[0]) > now.timestamp():
            try:
                stamp_now = datetime.fromtimestamp(float(newest_key[0]))
            except (OSError, OverflowError, ValueError):
                stamp_now = now

        if mode == "explicit":        # the person asked for it: named by their `backup.format`, and never cleared by `history-keep`
            target = record.write_snapshot(backup_dir, backups.backup_template(options["format"]), document, raw, options=options,
                                           now=stamp_now, like_copy2=False)
            return KeepResult(kept=True, path=target, previous=newest, checked=True)
        target = record.write_snapshot(backup_dir, backups.automatic_format(document, backup_dir), document, raw, now=stamp_now,
                                       like_copy2=False)

        # The oldest unnamed automatic copies go, never a named one, never the one just made, and none when the list was not read whole.
        warning = None
        if limit > 0 and list_complete:
            unnamed_automatic = [item for item in automatic if copy_id(item[1], document) not in named_ids and copy_id(item[1], document) not in waiting]
            count = len(unnamed_automatic) + 1
            for _, old in unnamed_automatic[:max(0, count - limit)]:
                with contextlib.suppress(OSError):
                    old.unlink()
            first = _warns_from(limit, percent)
            if first is not None and count - 1 < first <= count:        # once, by the copy that gets there
                warning = {"file": document.name, "count": count, "limit": limit,
                           "message": f"{count} of {limit} automatic versions of {document.name} are kept. After {limit} the oldest goes when "
                                      "a new one comes; to keep more, raise `history-keep` (pdfmd --setup)."}

        return KeepResult(kept=True, path=target, previous=newest, failure=hst_failure, checked=True, warning=warning)
    except (Exception, UsageError) as error:        # UsageError ends a command (SystemExit); a copy that fails never costs the save or the build
        return KeepResult(kept=False, failure=classify_failure(error), checked=True)
