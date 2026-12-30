"""Moved out of pdfmd.py in phase 2 of the split. pdfmd's own helpers, settings and
state are read as `core.X` when the code runs (`core` is pdfmd: lib/pdfmd_base), never imported."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path

from pdfmd_base import UsageError, core
from pdfmd_log import emit


HISTORY_TIME_RE = re.compile(r"^(?P<text>.*?)\s+--\s+(?P<when>[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})\s*$")


def history_module():
    """pdfmd_history, or None in a lone pdfmd.py."""
    try:
        import pdfmd_history
        return pdfmd_history
    except ImportError:
        return None


def note_entry(line: str, meta: tuple = ()):
    """The .hst entry of a "Compiled ... -- WHEN" or "Restored ... -- WHEN" line of BUILD NOTES (a bullet's dash is
    allowed), or None."""
    history = history_module()
    found = HISTORY_TIME_RE.match(line.strip().removeprefix("- ").strip())
    if history is None or not found:
        return None
    for word, kind in (("Compiled", "compiled"), ("Restored", "restored")):
        if found.group("text").startswith(word):
            return history.Entry(found.group("when"), kind, found.group("text")[len(word):].strip(), meta)
    return None


compile_entry = note_entry


def history_file(md_path: Path, metadata_files: list[Path] = (), existing: bool = False, *, cli_directory=None) -> Path:
    """Where md_path's NAME.hst is: in its backup folder (see backup_directory), or -- reading only -- in the
    NAME.unpacked/ folder --unpack made, when there is none in the backup folder."""
    options = core.resolve_backup_options(md_path, list(metadata_files), None, cli_directory=cli_directory)
    path = core.backup_directory(md_path, options) / f"{md_path.stem}.hst"
    if existing and not path.is_file():
        folder = md_path.with_name(f"{md_path.stem}{core.UNPACKED_SUFFIX}")
        found = [item for item in sorted(folder.glob("*.hst"))] if folder.is_dir() else []
        if (folder / path.name).is_file():
            return folder / path.name
        if len(found) == 1:
            return found[0]
    return path


def record_history(md_path: Path, metadata_files: list[Path], line: str, output: Path, verbose: bool) -> bool:
    """Add a compile to NAME.hst; False when this pdfmd cannot (no pdfmd_history package)."""
    history = history_module()
    entry = compile_entry(line)
    if history is None or entry is None:
        return history is not None
    try:
        digest = core.sha256_text(core.normalized_source(md_path.read_text(encoding="utf-8-sig")))[:12]
    except (OSError, UnicodeDecodeError):
        digest = ""
    where = history.git.state(md_path)
    parts = core.part_digests([Path(item) for item in core.BUILD["sources"][1:]], core.BUILD.get("root"))     # so a later partial entry can say what changed
    entry = history.Entry(entry.when, entry.kind, entry.text, tuple(item for item in (
        ("sha", digest), ("out", output.name), ("git", (where[0] + ("+" if where[1] else "")) if where else ""),
        ("took", f"{core.BUILD['timer'].elapsed():.1f}" if core.BUILD.get("timer") is not None else ""),
        ("shas", ",".join(f"{name}:{part}" for name, part in parts if part)),
        ("reader", core.BUILD.get("history-reader", {}).get("name", ""))) if item[1]))
    path = history_file(md_path, metadata_files)
    pending = core.BUILD.get("history-pending")
    if pending is not None:
        # Output provenance may embed this history before the final --strict result is known.
        # Keep it available there, but restore the previous bytes if the build ultimately fails.
        snapshot: list[tuple[bytes | None, bytes]] = []
        if write_history(path, entry, md_path, metadata_files, verbose, _capture=snapshot):
            before, after = snapshot[0]
            pending.append((path, entry, md_path, core.BUILD.get("history-reader", {}), before, after))
        return True
    write_history(path, entry, md_path, metadata_files, verbose)
    return True


def write_history(path, entry, md_path, metadata_files, verbose, *, _capture: list | None = None) -> bool:
    history = history_module()
    hst_mod = history.hst
    try:
        hst_mod.check_hst_target(path, document=md_path, write=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with hst_mod.locked(path):
            hst_mod.check_hst_target(path, document=md_path, write=True)
            target = hst_mod.resolve_write_target(path, document=md_path)
            before = target.read_bytes() if target.exists() else None
            seed = hst_mod.unpacked_history_file(md_path, path)
            existed, has_bom, lines = hst_mod.read_raw_strict(path, document=md_path, seed=seed)
            if not existed:
                lines = [(hst_mod._header_line(md_path.name), "\n")]
            eol = hst_mod._default_eol(lines)
            updated, changed = hst_mod.insert_entry_lines(
                lines,
                entry,
                default_eol=eol,
                refresh_reader=bool(entry.meta_dict().get("reader")),
            )
            if changed:
                after = hst_mod._join_raw_lines(has_bom, updated).encode("utf-8")
                hst_mod.write_bytes_atomic(path, after, document=md_path)
            else:
                after = before if before is not None else b""
            if _capture is not None:
                _capture.append((before, after))
    except (OSError, hst_mod.HstDamaged, hst_mod.HstLockTimeout, hst_mod.HstOutsideProject) as error:
        reason = getattr(error, "strerror", None) or str(error)
        emit("warning", "history-write", f"WARN  {core.display_path(md_path)}: cannot write {core.display_path(path)} ({reason}); history not recorded",
             file=sys.stderr, source=md_path, degraded="step-failed:stamp")
        return False
    backup_notice(path.parent, core.resolve_backup_options(md_path, list(metadata_files), None))
    emit("verbose", "HISTORY", f"AUTO HISTORY  {core.display_path(path)}: {entry.when} compiled", shown=verbose)
    return True


def begin_history() -> None:
    core.BUILD.pop("history-reader", None)
    core.BUILD["history-pending"] = []


def set_reader(md_path: Path, reader: str | None, cli_from: str | None,
               metadata_files: list[Path], no_auto, reason: str | None) -> None:
    """Keep the reader actually passed to Pandoc, including an implicit Markdown default."""
    if reader is None and md_path.suffix.lower() not in (".md", ".markdown"):
        return
    name, named_reader = core.flavour_setting(md_path, metadata_files)
    preset = core.effective_preset(md_path, metadata_files, name)
    fixed = named_reader or (preset is not None and preset.reader != "auto")
    explicit = bool(cli_from or fixed
                    or core.auto_disabled(no_auto, "reader"))
    if reason:
        reason = reason.removeprefix(f"{md_path}: ")
    elif core.has_yaml_frontmatter(core.read_text_best_effort(md_path)) and (reader or "markdown").startswith("markdown"):
        reason = "YAML front matter selects Pandoc's Markdown"
    core.BUILD["history-reader"] = {"name": reader or "markdown", "explicit": explicit, "reason": reason}


def reader_warnings() -> list[str]:
    """Compare each queued successful full build with its latest compiled entry, never past a legacy entry."""
    history = history_module()
    warnings = []
    for _, entry, md_path, state, before, _ in core.BUILD.get("history-pending", []):
        if not state or state["explicit"]:
            continue
        try:
            entries, _ = history.parse(before.decode("utf-8-sig")) if before is not None else ([], [])
        except UnicodeDecodeError:
            entries = []
        old = next((old for old in history.merge(entries) if old.kind == "compiled"), None)
        previous = old.meta_dict().get("reader") if old else None
        current = entry.meta_dict().get("reader")
        if previous and current and previous != current:
            reason = f" ({state['reason']})" if state.get("reason") else ""
            warning = f"WARN  {core.display_path(md_path)}: reader changed from {previous} to {current}{reason}"
            warning = " ".join(warning.splitlines())
            emit("warning", "history-rollback", warning, file=sys.stderr)
            warnings.append(warning)
    return warnings


def finish_history(success: bool) -> None:
    pending = core.BUILD.pop("history-pending", [])
    core.BUILD.pop("history-reader", None)
    if not success:
        history = history_module()
        hst_mod = history.hst if history is not None else None
        for path, _, md_path, _, before, after in reversed(pending):
            try:
                if hst_mod is None:
                    continue
                with hst_mod.locked(path):
                    target = hst_mod.resolve_write_target(path, document=md_path)
                    # Do not overwrite a history another build or the author has changed meanwhile.
                    if not target.exists() or target.read_bytes() != after:
                        continue
                    if before is None:
                        target.unlink()
                    else:
                        hst_mod.write_bytes_atomic(path, before, document=md_path)
            except (OSError, hst_mod.HstLockTimeout, hst_mod.HstOutsideProject) as error:
                reason = getattr(error, "strerror", None) or str(error)
                emit("warning", "history-restore", f"WARN  {core.display_path(md_path)}: cannot restore {core.display_path(path)} ({reason})", file=sys.stderr)


DEFAULT_BACKUP_OPTIONS = {
    "enabled": False,
    # Relative to the document's own directory (absolute also accepted). Empty is the default
    # place, see backup_directory(): ".backups", or a folder of the older spellings that is already there.
    "dir": "",
    # Newest N plain-timestamp snapshots of this one file kept; 0 keeps none (no copy is made, nothing already there is
    # deleted); a negative number keeps every one (the default; v3.32.43: 0 used to mean all, now it means what it says).
    # Never counts or deletes tagged ones -- see backup_snapshots().
    "keep": -1,
    "format": "typed",
    # The built PDFs kept beside the sources (v3.32.42): the newest n; 0 keeps none (the default: a build keeps what it always
    # kept, the source); a negative number keeps every one. Same meaning as `keep`.
    "pdfs": 0,
}


DEFAULT_BACKUP_DIR = ".backups"


def backup_notice_once(name: str, text: str) -> None:
    """Say `text` the first time only (a marker file in pdfmd's config folder); never in a pipe or from the API."""
    path = core.config_root() / f"notice-{name}"
    if os.environ.get("PDFMD_NO_PROMPT") or path.exists():
        return
    emit("note", "backup-folder", text)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("shown\n", encoding="utf-8")
    except OSError:
        pass


def backup_notice(backup_dir: Path, options: dict) -> None:
    """The first time a backup lands in the default hidden folder, say where it is."""
    if not options.get("dir") and backup_dir.name == DEFAULT_BACKUP_DIR:
        backup_notice_once("backup-folder", f"NOTE  backups go to {DEFAULT_BACKUP_DIR}/ beside the document by default. It is a "
                    "hidden folder (ls -a shows it), so don't worry if you don't see it; "
                    "`pdfmd --setup` or `pdfmd-options: {backup: {dir: ...}}` changes the place.")


def _dated(now, template: str) -> str:
    """The template with its strftime codes filled in, one by one: strftime() of Python 3.9 and 3.10 on Windows refuses a text with letters
    that the system's code page lacks, such as a Cyrillic file name."""
    return re.sub(r"%[-_^#:0EO]*[A-Za-z%]", lambda code: now.strftime(code[0]), template)


def backup_target(backup_dir: Path, template: str, md_path: Path, *, options=None,
                  format_cli=True, now: datetime | None = None, start_counter: int = 1) -> Path:
    """First free snapshot path for `template` right now."""
    now = now or datetime.now()
    rendered = _dated(now, core.fill_backup_template(template, md_path))
    target = backup_dir / rendered
    origin = (options or {}).get("_project_backup_format")
    if origin is not None:
        from pdfmd_config.limits import trusted_source

        source, roots = origin
        if not trusted_source(target, (*roots, backup_dir)):
            _backup_path_note(md_path, source, "format", options["format"], "Using the default name format.",
                              format_cli=format_cli)
            rendered = _dated(now, core.fill_backup_template(core.backup_template(DEFAULT_BACKUP_OPTIONS["format"]), md_path))
            target = backup_dir / rendered
    head, tail = rendered, ""
    for candidate in core.backup_tails(md_path):
        if candidate and rendered.endswith(candidate):
            head, tail = rendered[:-len(candidate)], candidate
            break
    counter = max(1, start_counter)
    if counter > 1:
        target = backup_dir / f"{head}-{counter}{tail}"
    while target.exists() or target.is_symlink():
        counter += 1
        target = backup_dir / f"{head}-{counter}{tail}"
    return target


def _write_exclusive(target: Path, data: bytes, mode: int = 0o666) -> None:
    """Create `target` exclusively (never overwriting an existing file) and write `data`."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(target), flags, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
    except BaseException:
        try:
            target.unlink()
        except OSError:
            pass
        raise


def _take_over(md_path: Path, target: Path, whole: bool) -> None:
    """Gives a new copy the document's permissions, with `whole` also its times and what else `shutil.copy2` carries. Until then only the
    person can read it. An automatic copy stays writable, so that it can be cleared on Windows too."""
    try:
        if whole:
            shutil.copystat(md_path, target)
        else:
            os.chmod(target, stat.S_IMODE(md_path.stat().st_mode) | stat.S_IWUSR)
    except OSError:
        pass


def write_snapshot(backup_dir: Path, template: str, md_path: Path, data: bytes, *, options=None,
                   format_cli: bool = False, now: datetime | None = None,
                   like_copy2: bool = True) -> Path:
    """Write `data` byte-for-byte into a fresh snapshot in `backup_dir` without ever overwriting an existing copy.

    Writes to a hidden temporary file in `backup_dir` first and atomically links it to the first free `backup_target`
    name (retrying with the next collision counter on `FileExistsError`), falling back to `O_CREAT | O_EXCL` on
    filesystems without hard links.
    """
    stamp_now = now or datetime.now()
    resolved_dir = backup_dir.resolve()
    tmp = backup_dir / f".pdfmd-snap-{os.getpid()}-{secrets.token_hex(6)}.tmp"
    use_link, made = True, None
    try:
        _write_exclusive(tmp, data, 0o600)
        counter = 1
        while True:
            target = backup_target(backup_dir, template, md_path, options=options, format_cli=format_cli,
                                   now=stamp_now, start_counter=counter)
            try:
                target.resolve().relative_to(resolved_dir)
            except (OSError, ValueError):
                raise PermissionError(f"backup target escapes {backup_dir}") from None
            if use_link:
                try:
                    os.link(tmp, target)
                    made = target
                    return target
                except FileExistsError:
                    counter += 1
                    continue
                except OSError:        # no hard links here (each system says it differently); a real fault shows again below
                    use_link = False
            try:
                _write_exclusive(target, data, 0o600)
                made = target
                return target
            except FileExistsError:
                counter += 1
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
        if made is not None:        # after the temporary name is gone: Windows removes no read-only file
            _take_over(md_path, made, like_copy2)


_FULL_STAMP_RE = re.compile(r"(?<![0-9])([0-9]{8})-?([0-9]{6})(?:-([0-9]{1,10}))?(?![0-9])")
_SHORT_STAMP_RE = re.compile(r"(?<![0-9])([0-9]{2})-([0-9]{2})_([0-9]{2})-([0-9]{2})-([0-9]{2})(?:-([0-9]{1,10}))?(?![0-9])")


def backup_sort_key_from_parts(name: str, mtime: float, document: Path | None = None) -> tuple:
    """`backup_sort_key` when `mtime` is already known from `os.DirEntry.stat()`."""
    if document is not None and name.startswith(document.stem):        # a date in the document's own name says nothing about the copy
        name = name[len(document.stem):]
    full = _FULL_STAMP_RE.search(name)
    if full:
        try:
            d, t = full.group(1), full.group(2)
            counter = int(full.group(3)) if full.group(3) else 1
            return (datetime(int(d[:4]), int(d[4:6]), int(d[6:8]), int(t[:2]), int(t[2:4]), int(t[4:6])).timestamp(), counter, mtime)
        except (ValueError, OSError, OverflowError):
            pass
    short = _SHORT_STAMP_RE.search(name)
    if short:
        try:
            year = datetime.fromtimestamp(mtime).year
            counter = int(short.group(6)) if short.group(6) else 1
            return (datetime(year, *map(int, short.groups()[:5])).timestamp(), counter, mtime)
        except (ValueError, OSError, OverflowError):
            pass
    return (mtime, 0, mtime)


def backup_sort_key(path: Path, document: Path | None = None) -> tuple:
    """When a snapshot was taken: a full date+time in its name wins
    (20260924-091500 / 20260924091500 / 09-24_09-15-00 with the year from
    mtime), else its mtime. Mixed conventions in one folder still order
    correctly this way. A collision counter (`-2`, `-3`, ...) and then mtime
    break same-second ties even if the clock moved backwards."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return backup_sort_key_from_parts(path.name, mtime, document)


def backup_fields(value, implied_on: bool = True) -> dict:
    """The fields a pdfmd-options.backup value sets: a bare bool, a directory name
    (shorthand for enabling it with that directory), or a full dict of
    {enabled, dir, format} (the shared limit reader handles counts). A dict with no explicit ``enabled`` counts
    as on, same as stamp_fields' rule, except in the config file (``implied_on`` False).
    """
    options: dict = {}
    if isinstance(value, bool):
        options["enabled"] = value
    elif isinstance(value, str):
        options["enabled"] = True
        options["dir"] = value
    elif isinstance(value, dict):
        if "enabled" in value or implied_on:
            options["enabled"] = bool(value.get("enabled", True))
        if value.get("dir"):
            options["dir"] = str(value["dir"])
        if value.get("format"):
            options["format"] = str(value["format"])
    return options


def backup_count(name: str, given) -> int:
    """How many copies `backup: {keep}` (sources) or `{pdfs}` (built PDFs) keeps: a whole number, the newest N; 0 none; negative
    every one (v3.32.43: the two share this meaning). The words all/none/off/true/false are taken too."""
    words = {"all": -1, "none": 0, "off": 0, "true": -1, "false": 0}
    word = str(given).strip().lower()
    try:
        return words[word] if word in words else int(given)
    except (TypeError, ValueError):
        raise UsageError(f"pdfmd-options.backup.{name} must be a whole number (negative: all, 0: none) or all/none, got {given!r}")


def _backup_path_note(document, source, field, value, result, *, format_cli=False, degraded=None):
    from pdfmd_config.limits import _first_report, trust_advice

    if _first_report(document, "backup-path", field):
        cli = "Use --backup-format for this run. " if format_cli else ""
        emit("note", "backup-path-ignored",
             f"NOTE  {core.display_path(source)}: ignored backup.{field} {value!r} because it points outside "
             f"the document folder and the configured backup folders. {result} "
             f"{cli}Set backup.{field} in the user config or --setup, or use {trust_advice(document, source)}.",
             file=sys.stderr, source=document, degraded=degraded)


def resolve_backup_options(md_path: Path, metadata_files: list[Path], cli_enabled: bool | None,
                           cli_format: str | None = None, *, cli_directory=None, automatic=False) -> dict:
    """Document front matter first, then each metadata file in order (same
    cascade as frontmatter_stamp), then --backup/--no-backup and
    --backup-format on top.
    """
    from pdfmd_config import ISOLATED, option_layers
    from pdfmd_config.limits import MISSING, option_value, resolve, trusted_roots, trusted_source

    merged, origins, user_folders = {}, {}, []
    try:
        layers = option_layers(md_path, metadata_files)
    except UnicodeDecodeError:
        layers = option_layers(md_path, metadata_files, include_metadata=False)
    for where, source, own, user_layer in layers:                  # field by field since v3.27.1
        for name in ("backup", "backups"):                           # both spellings (v3.32.43); `backup` first where both are set
            if name in own:
                for key, value in backup_fields(own[name], implied_on=not core.is_setup_layer(where)).items():
                    merged.setdefault(key, value)
                    origins.setdefault(key, None if user_layer else source)
                    # Only an explicit path can approve a root. An empty
                    # shorthand enables backups with ordinary discovery.
                    if user_layer and key == "dir" and value:
                        user_folders.append(core.backup_directory(md_path, {"dir": value}))

    def count(layer, name):
        for key in (name, f"backups.{name.split('.')[1]}"):
            value = option_value(layer, key)
            if value is not MISSING and value is not None:
                return value
        return MISSING

    options = {**DEFAULT_BACKUP_OPTIONS, **merged}
    if cli_enabled is not None:
        options["enabled"] = cli_enabled
    roots = (md_path.parent, *user_folders)
    trust = trusted_roots(md_path) if any(origins.get(key) is not None for key in ("dir", "format")) and not ISOLATED.get() else ()
    if cli_directory:
        options["dir"] = cli_directory
    elif (options["enabled"] or not automatic) and (not options["dir"] or origins.get("dir") is not None):
        source = origins.get("dir")
        wanted = core.backup_directory(md_path, options)
        if not trusted_source(wanted, roots) and not (
            trusted_source(source, trust) if source is not None else
            not ISOLATED.get() and trusted_roots(md_path)
        ):
            refused = not trusted_source(md_path.parent / DEFAULT_BACKUP_DIR, roots)
            result = "Skipping the snapshot." if refused else f"Using {DEFAULT_BACKUP_DIR}/ beside the document."
            if refused and wanted != md_path.parent / DEFAULT_BACKUP_DIR:
                result = f"The fallback {DEFAULT_BACKUP_DIR}/ also points outside those folders. {result}"
            _backup_path_note(md_path, source or md_path, "dir", options["dir"] or wanted.name, result,
                              degraded="step-failed:backups" if refused and automatic else None)
            options["dir"] = DEFAULT_BACKUP_DIR
            options["_backup_dir_refused"] = refused
    alternatives = {}
    options["keep"] = resolve(md_path, metadata_files, "backup.keep", DEFAULT_BACKUP_OPTIONS["keep"],
                              lambda value: backup_count("keep", value),
                              rank=lambda count: float("inf") if count < 0 else count, value=count, layers=layers,
                              smallest_global=True, global_alternative=alternatives if automatic else None)
    # With no setting, PDF copies are opt-in. An explicit user zero is a ceiling.
    pdfs = resolve(md_path, metadata_files, "backup.pdfs", None,
                   lambda value: backup_count("pdfs", value),
                   rank=lambda count: float("inf") if count is None or count < 0 else count, value=count, layers=layers,
                   smallest_global=True, global_alternative=alternatives if automatic else None)
    options["pdfs"] = DEFAULT_BACKUP_OPTIONS["pdfs"] if pdfs is None else pdfs
    if alternatives:
        options["_retention_alternatives"] = alternatives
    if cli_format:
        options["format"] = cli_format
    elif (source := origins.get("format")) is not None and not trusted_source(source, trust):
        options["_project_backup_format"] = source, roots
    return options


def backup_before_edit(md_path: Path, metadata_files: list[Path] | None = None, *, cli_directory=None) -> Path | None:
    """A snapshot of md_path before pdfmd rewrites it (`--extract-tables`...): in the backup folder, named by the
    configured format, whether or not backups are switched on for compiles. The path, or None if it failed."""
    options = core.resolve_backup_options(md_path, metadata_files or [], True, cli_directory=cli_directory)
    if options.get("_backup_dir_refused"):
        return None
    backup_dir = core.backup_directory(md_path, options)
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_notice(backup_dir, options)
        data = md_path.read_bytes()
        return write_snapshot(backup_dir, core.backup_template(options["format"]), md_path, data,
                              options=options, format_cli=False)
    except OSError as error:
        emit("warning", "backup-failed", f"WARN  {core.display_path(md_path)}: backup failed: {error}", file=sys.stderr)
        return None
