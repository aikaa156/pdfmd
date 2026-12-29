"""What is at an output's place before a build writes there (docs/design/routes.md, "An output over a file of the project").

`guard()` is asked once per build, before anything is written. A file that the build reads (its settings, a preamble, bibliography,
style, template, filter or part), or a settings file of any project, is refused; `--allow-overwrite` passes that for one run. Any other file
that pdfmd did not write itself (a text, a Word file with somebody's corrections, a picture), a PDF with somebody's marks (or Skim notes,
or one that cannot be read to check for marks), and any file that `--allow-overwrite` gives up, is copied to the backup folder beside it
first. `keep-marked-pdf: false` switches the PDF marks check off.

pdfmd knows its own outputs by the build records (`written:`, the file and its contents). Without a record (`build-log: off`, a
record that is gone, a copied file) an output counts as somebody's work: that side loses nothing. Paths are compared as files, so
links and the letter case of a disk make no difference. Read through `core`: the look-ups of the settings and accessories."""

from __future__ import annotations

import errno
import filecmp
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from stat import S_ISREG

from pdfmd_base import UsageError, core
from pdfmd_yaml_support import safe_load_settings
from pdfmd_log import emit
from pdfmd_output import stale

SETTINGS_NAMES = ("metadata.yaml", "metadata.yml")
SKIM_XATTR_PREFIX = "net_sourceforge_skim-app_"
IGNORED_PDF_ANNOT_SUBTYPES = frozenset({"Link", "Widget"})
PDFMD_ATTACH_LINK_NM_PREFIX = "pdfmd-attach-link:"
SNIFF = 64 * 1024                # bytes read to tell text from other data; a file-format question, not a setting
# the keys, at any depth of a front matter, metadata or Pandoc defaults file, whose value names a file that a build reads
NAMING_KEYS = {
    **dict.fromkeys(("yaml", "metadata", "metadata-file", "metadata-files", "defaults", "constants", "calc-constants"), "settings file"),
    **dict.fromkeys(("preamble", "include-in-header", "include-before-body", "include-after-body"), "preamble"),
    **dict.fromkeys(("bibliography", "citation-abbreviations", "abbreviations"), "bibliography"),
    **dict.fromkeys(("csl", "css", "stylesheet", "stylesheets", "epub-stylesheet", "highlight-style", "syntax-definition",
                     "syntax-definitions"), "style"),
    **dict.fromkeys(("template", "reference-doc", "reference-docx", "reference-odt"), "template"),
    **dict.fromkeys(("filter", "filters", "lua-filter", "lua-filters", "lua"), "filter"),
    **dict.fromkeys(("parts", "input-files", "input-file"), "part"),
}
NO_NAMES_WITHIN = frozenset({"metadata", "abbreviations", "constants", "calc-constants"})    # a mapping there holds values (a title), not files
SHORT_OPTIONS = {"-H": "preamble", "-B": "preamble", "-A": "preamble", "-c": "style", "-L": "filter", "-F": "filter", "-d": "settings file"}
BLOCK_RE = re.compile(r"(?ms)^---[ \t]*\r?\n(.*?)^(?:---|\.\.\.)[ \t]*\r?$")


def _identity(path: Path) -> tuple[int, int] | None:
    """The file behind a path, whatever leads to it; None when there is none."""
    try:
        info = os.stat(path)
    except (OSError, ValueError, RuntimeError):
        return None
    return (info.st_dev, info.st_ino) if S_ISREG(info.st_mode) else None


def _start(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(SNIFF)
    except OSError:
        return b""


def is_text(path: Path) -> bool:
    """Text in any encoding: no NUL byte, or UTF-16 with its mark; a PDF is none."""
    start = _start(path)
    if start.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    return bool(start) and b"\0" not in start and not start.startswith(b"%PDF-")


def _key(name) -> str:
    return str(name).strip().rstrip("+=").replace("_", "-").casefold()


def _strings(value, _seen: set[int] | None = None):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, dict)):
        seen = set() if _seen is None else _seen
        marker = id(value)
        if marker in seen:
            return
        seen.add(marker)
        items = value.values() if isinstance(value, dict) else value
        for item in items:
            yield from _strings(item, seen)


def named_files(data, _seen: set[int] | None = None):
    """(kind, name) for every file that a mapping of settings names."""
    if not isinstance(data, (dict, list)):
        return
    seen = set() if _seen is None else _seen
    marker = id(data)
    if marker in seen:
        return
    seen.add(marker)
    if isinstance(data, dict):
        for key, value in data.items():
            kind = NAMING_KEYS.get(_key(key))
            if kind is not None and not (isinstance(value, dict) and _key(key) in NO_NAMES_WITHIN):
                yield from ((kind, name) for name in _strings(value))
            if isinstance(value, (dict, list)):
                yield from named_files(value, seen)
    else:
        for item in data:
            yield from named_files(item, seen)


def _text_settings(path: Path):
    """The mappings of a document: its front matter and the YAML blocks further down (Pandoc reads those too)."""
    if core.yaml is None or path.suffix.lower() in core.OFFICE_INPUT_EXTENSIONS or not is_text(path):
        return
    text = core.read_text_best_effort(path)
    yield core.front_matter_dict(text)
    for found in BLOCK_RE.finditer(text):
        try:
            yield safe_load_settings(core.yaml, found.group(1))
        except (core.yaml.YAMLError, ValueError, RecursionError):
            continue


def _command_files(options, variables):
    from pdfmd_config.pandoc_defaults import option_arguments

    pairs = [(key, value) for key, value in option_arguments(list(options)) if isinstance(value, str)]
    for key, value in [*pairs, *(("-V", item) for item in variables)]:
        if key in ("-M", "--metadata", "-V", "--variable"):
            name, _, value = value.replace(":", "=", 1).partition("=") if "=" not in value else value.partition("=")
            kind = NAMING_KEYS.get(_key(name))
        else:
            kind = SHORT_OPTIONS.get(key) or NAMING_KEYS.get(_key(key.lstrip("-")))
        if kind is not None and value:
            yield kind, value


def _found_by_name(suffixes, document: Path, folders: list[Path], sources, metadata_files):
    """(kind, file) of what pdfmd finds beside the document without being told, for outputs with these endings."""
    from pdfmd_config.project_styles import automatic_styles, style_folders, takes_the_text

    stem, places, lower = document.stem, [*style_folders(document, True)], {suffix.lower() for suffix in suffixes}
    if ".tex" in lower:
        try:
            yield from (("preamble", file) for file in core.find_preambles(document.parent, stem, []))
        except (OSError, UnicodeDecodeError):
            pass                                            # the search itself reports it to a build that uses preambles
    if ".csl" in lower:
        yield from (("style", folder / name) for folder in places for name in (f"{stem}.csl", "csl.csl"))
    if ".css" in lower:
        yield from (("style", folder / name) for folder in places for name in (f"{stem}.css", "pdfmd.css"))
    if ".lua" in lower:
        yield from (("filter", folder / f"{stem}.lua") for folder in folders)
    if lower & {".bib", ".bibtex", ".biblatex"}:
        from pdfmd_bibliography.discovery import candidates, cited_keys

        if cited_keys([file for file in sources if is_text(file)], []):
            found_bibs = list(candidates(sources, metadata_files))
            try:
                bibs = automatic_styles(found_bibs, (document.parent,))
            except (OSError, RuntimeError, ValueError):  # fail safe: damaged build record treats standing files as project files
                bibs = [file for file in found_bibs if file.is_file()]
            yield from (("bibliography", file) for file in bibs)
    named = [folder / f"{name}{suffix}" for folder in places for name in (stem, "template") for suffix in suffixes]
    try:
        templates = automatic_styles(named, places)
    except (OSError, RuntimeError, ValueError):
        templates = [file for file in named if file.is_file()]
    for file in templates:
        if is_text(file) and takes_the_text(file, []):
            yield "template", file


def is_settings_file(path: Path) -> bool:
    """A settings file of whatever project, by its name; also pdfmd's own for every document."""
    from pdfmd_config import FOLDER_DIR

    for spelling in (path, Path(os.path.realpath(path))):
        name, folder = spelling.name.casefold(), spelling.parent.name.casefold()
        if name in SETTINGS_NAMES or name == "config.yaml" and folder == FOLDER_DIR.casefold():
            return True
    here = _identity(path)
    return here is not None and any(own is not None and _identity(own) == here for own in (core.config_path(), core.global_metadata_file()))


def files_read(document: Path, suffixes, *, sources=(), metadata_files=(), preambles=(), parts=(), pandoc_options=(),
               variables=()) -> dict[tuple[int, int], str]:
    """The files that the build of ``document`` reads, by identity, with their kind. ``suffixes``: the endings of the outputs in
    question; a name written without its ending and what is found by name are looked for with those."""
    sources, metadata_files = list(dict.fromkeys([document, *sources])), list(metadata_files)
    folders = core.accessory_directories(document.parent, document.stem)
    read: dict[tuple[int, int], str] = {}

    def add(kind, *files):
        for file in files:
            if (identity := _identity(file)) is not None:
                read.setdefault(identity, kind)

    here = str(document.parent.resolve())
    add("settings file", *metadata_files, *(folder / name for folder in folders for name in SETTINGS_NAMES),
        *(folder / name for folder, _, _ in core.folder_walk(here) for name in ("config.yaml", "metadata.yaml")))
    add("preamble", *preambles)
    add("part", *parts)
    cwd = core.metadata_cwd(metadata_files, document.parent)
    places = [document.parent, *folders, document.parent / "templates", cwd, Path.cwd()]
    try:
        from pdfmd_bibliography.sources import resource_folders

        places += resource_folders(sources, metadata_files)
    except (OSError, ValueError):
        pass
    if (config := core.config_path()) is not None:
        places += [config.parent, config.parent / "templates"]

    def add_named(pairs, owner):
        for kind, name in pairs:
            if not name.strip() or "\n" in name or "\0" in name:
                continue
            try:
                given = Path(name.strip()).expanduser()
            except RuntimeError:                           # ~somebody without a home
                continue
            for folder in dict.fromkeys([owner, *places]):
                add(kind, folder / given, *(folder / f"{given}{suffix}" for suffix in suffixes if kind != "bibliography"))

    for file in sources:
        for settings in _text_settings(file):
            add_named(named_files(settings), file.parent)
    for file in metadata_files:
        add_named(named_files(core.metadata_file_yaml(file)), file.parent)
    for file, options in core.folder_layer_files(here):
        add_named(named_files(options), Path(file).parent)
    add_named(named_files(core.config_options()), document.parent)
    add_named(_command_files(pandoc_options, variables), Path.cwd())
    add_named((("style", str(item)) for item in core.CSS_CLI), Path.cwd())
    if pandoc_options:
        import subprocess
        from pdfmd_config.pandoc_defaults import defaults_value

        defaults: list[tuple[Path, dict]] = []
        try:
            defaults_value("metadata", list(pandoc_options), cwd, inspect=lambda file, data: defaults.append((file, data)))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass                                            # Pandoc reports a defaults file it cannot read
        for file, data in defaults:
            add("settings file", Path(file))
            add_named(named_files(data), Path(file).parent)
    for kind, file in _found_by_name(suffixes, document, folders, sources, metadata_files):
        add(kind, file)
    return read


def pdfmd_wrote(path: Path, document: Path) -> bool:
    """Whether a build record says so and the file is unchanged since. The document's own records are asked first."""
    from pdfmd_buildinfo.build import build_record_folders, record_module

    record = record_module()
    if record is None:
        return False
    local = core.LOCAL_CACHE_DIRNAME / "builds"
    try:
        roots = {core.cache_root() / "builds", core.load_package("pdfmd_profile").record_cache_root() / "builds",
                 *(folder / local for folder in (document.parent, path.parent, Path.cwd()))}
        return bool(record.output_sources([path], roots, first=build_record_folders(document)))
    except (OSError, RuntimeError, ValueError):  # fail safe: a damaged record or broken path never proves pdfmd wrote it
        return False


def _mdz_root(document: Path) -> Path | None:
    """The unpacked root of an `.mdz` archive holding ``document``, or ``None`` for an ordinary file."""
    try:
        doc = Path(document).resolve()
    except (OSError, RuntimeError):
        return None
    for env_name in ("PDFMD_MDZ_HELD", "PDFMD_MDZ_FOREIGN"):
        raw = os.environ.get(env_name)
        if not raw:
            continue
        try:
            root = Path(raw).resolve()
        except (OSError, RuntimeError):
            continue
        if doc == root or root in doc.parents:
            return root
    for above in doc.parents:
        if above.name == "above" and above.parent.name == "mdz" and (above / ".pdfmd" / "config.yaml").is_file():
            return above.parent.parent
    alias = core.DISPLAY_ALIAS.get(document) or core.DISPLAY_ALIAS.get(doc)
    if alias is not None and any(part.casefold().endswith(".mdz") for part in Path(alias).parts):
        return doc.parent
    return None


def keep_marked_pdf_wanted(document: Path, metadata_files) -> bool:
    """Whether to keep a copy of a marked PDF before a build replaces it (`keep-marked-pdf`, default on).

    A document unpacked from an `.mdz` archive cannot turn this protection off; the user's own
    settings (global/per-install config and global metadata) and CLI metadata files outside the
    archive still apply.
    """
    root = _mdz_root(document)
    if root is None:
        try:
            value = core.first_pdfmd_option(document, list(metadata_files), "keep-marked-pdf")
        except (OSError, ValueError, RuntimeError):  # fail safe: unreadable option source keeps marked PDFs protected
            return True
        parsed = core.option_flag(value) if value is not None else None
        return True if parsed is None else parsed
    from pdfmd_base import spelling
    from pdfmd_config import option_layers

    names = spelling.spellings("keep-marked-pdf")
    try:
        layers = option_layers(document, list(metadata_files))
    except (OSError, ValueError, RuntimeError):  # fail safe: keep marked PDFs protected
        return True
    for _where, origin, options, global_layer in layers:
        if not global_layer and origin is not None:
            try:
                resolved = Path(origin).resolve()
            except (OSError, RuntimeError):
                continue
            if resolved == root or root in resolved.parents:
                continue
        for name in names:
            if name in options:
                parsed = core.option_flag(options[name])
                if parsed is not None:
                    return parsed
                break
    return True


def skim_attributes(path: Path) -> dict[str, bytes]:
    """Return all Skim extended attributes (`net_sourceforge_skim-app_*`) on ``path`` (macOS only)."""
    if sys.platform != "darwin":
        return {}
    from pdfmd_base.xattr import get_xattr, list_xattrs

    found: dict[str, bytes] = {}
    for name in list_xattrs(path):
        if name.startswith(SKIM_XATTR_PREFIX):
            value = get_xattr(path, name)
            if value is not None:
                found[name] = value
    return found


def _is_pdfmd_link_attachment(annot: dict) -> bool:
    """Whether a `/FileAttachment` annotation was added by pdfmd's own `--attach-links`."""
    if any(key in annot for key in ("/T", "/Subj", "/RC")):         # somebody wrote on it
        return False
    named = str(annot.get("/NM", ""))
    if named.startswith(PDFMD_ATTACH_LINK_NM_PREFIX):
        return str(annot.get("/Contents", "")) == named[len(PDFMD_ATTACH_LINK_NM_PREFIX):]
    # Legacy fallback for PDFs created by earlier pdfmd versions without /NM.
    if str(annot.get("/Name", "")).lstrip("/") != "Paperclip" or annot.get("/F") != 4:
        return False
    contents = annot.get("/Contents")
    if not isinstance(contents, str) or not contents.startswith("linked/"):
        return False
    raw_fs = annot.get("/FS")
    fs = raw_fs.get_object() if hasattr(raw_fs, "get_object") else raw_fs
    return isinstance(fs, dict) and str(fs.get("/F", "")) == contents and str(fs.get("/UF", "")) == contents


def pdf_marks_status(path: Path) -> str:
    """Inspect embedded annotations of ``path``: ``"clean"``, ``"marked"``, or ``"unreadable"``."""
    pypdf = getattr(core, "pypdf", None)
    if pypdf is None:
        return "unreadable"
    import logging

    pypdf_logger = logging.getLogger("pypdf")
    previous_level = pypdf_logger.level
    pypdf_logger.setLevel(logging.ERROR)
    try:
        reader = pypdf.PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            return "unreadable"
        found_pages = False
        for page in reader.pages:
            found_pages = True
            raw_annots = page.get("/Annots")
            if raw_annots is None:
                continue
            annots = raw_annots.get_object() if hasattr(raw_annots, "get_object") else raw_annots
            if annots is None:
                continue
            if not isinstance(annots, list):
                return "unreadable"
            for ref in annots:
                annot = ref.get_object() if hasattr(ref, "get_object") else ref
                if not isinstance(annot, dict):
                    return "marked"
                subtype = str(annot.get("/Subtype", "")).lstrip("/")
                if subtype == "FileAttachment" and _is_pdfmd_link_attachment(annot):
                    continue
                if subtype not in IGNORED_PDF_ANNOT_SUBTYPES:
                    return "marked"
        return "clean" if found_pages else "unreadable"
    except Exception:  # noqa: BLE001 -- third-party pypdf raises PdfReadError, PdfStreamError, EmptyFileError, LimitReachedError, DependencyError, ValueError, KeyError, TypeError, AttributeError, NotImplementedError, zlib.error, RecursionError and OSError on damaged PDFs; fail safe ("unreadable" = keep a copy)
        return "unreadable"
    finally:
        pypdf_logger.setLevel(previous_level)


def copy_times_and_mode(source: Path, target: Path) -> None:
    """copystat() without the lock of a file locked in Finder: a locked copy could not be named, or removed, any more."""
    shutil.copystat(source, target)
    flags = getattr(target.stat(), "st_flags", 0)
    locks = stat.UF_IMMUTABLE | stat.UF_APPEND
    if flags & locks:
        os.chflags(target, flags & ~locks)


def _publish_exclusive(temp: Path, folder: Path, template: str, named: Path, options: dict) -> Path:
    """Publish ``temp`` to a free backup name without ever overwriting a concurrent build's copy."""
    last_target: Path | None = None
    while True:
        target = core.backup_target(folder, template, named, options=options)
        if target == last_target:
            raise FileExistsError(errno.EEXIST, "Backup target already exists", str(target))
        last_target = target
        if os.name == "nt":
            try:
                os.rename(temp, target)
                return target
            except FileExistsError:
                continue
        try:
            os.link(temp, target)
        except FileExistsError:
            continue
        except OSError:           # a disk without hard links (FAT, a cloud or network folder), whatever code it gives
            try:
                os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))      # the name is this build's now
            except FileExistsError:
                continue
            try:
                os.replace(temp, target)
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            return target
        temp.unlink(missing_ok=True)
        return target


def _write_kept_copy(path: Path, folder: Path, template: str, named: Path, options: dict,
                     source_skim: dict[str, bytes]) -> Path:
    """Write ``path`` and its Skim xattrs via a temporary file in ``folder``, then publish atomically."""
    fd, raw_temp = tempfile.mkstemp(prefix=f".{named.name}.", suffix=".part", dir=folder)
    temp = Path(raw_temp)
    try:
        try:
            dst = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with dst, path.open("rb") as src:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        if source_skim:
            from pdfmd_base.xattr import set_xattr

            for name, value in source_skim.items():
                set_xattr(temp, name, value)
        copy_times_and_mode(path, temp)
        return _publish_exclusive(temp, folder, template, named, options)
    except BaseException:
        try:
            if os.name == "nt" and temp.exists():
                os.chmod(temp, 0o600)
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def keep_copy(path: Path, document: Path, metadata_files, *, skim: dict[str, bytes] | None = None) -> Path:
    """The copy of ``path`` in its backup folder, an identical one that is there already or a new one. The folder and the names are
    those of `--backup`; `keep: 0`, `enabled: false` and the pruning are for a document's own history and do not count here.
    A kept PDF carries `.kept` before its suffix so `backup: {pdfs: N}` pruning does not match it in any naming format (but for a document itself named `NAME.kept.md`)."""
    options = core.resolve_backup_options(document, list(metadata_files), True)
    folder = core.backup_directory(path, options)
    if options.get("_backup_dir_refused"):
        raise OSError(f"{core.display_path(folder)} leads outside the project")
    source_skim = skim_attributes(path) if skim is None else skim
    named = path.with_name(f"{path.stem}.kept{path.suffix}") if path.suffix.casefold() == ".pdf" else path
    template = core.backup_template(options["format"])
    folder.mkdir(parents=True, exist_ok=True)
    kept, _ = core.deferred("pdfmd_history.backups", "backup_snapshots")(folder, named, template)
    for copy in reversed(kept):
        try:
            same = filecmp.cmp(copy, path, shallow=False)
        except OSError:
            with path.open("rb"):     # propagate if `path` itself is unreadable; skip unreadable/vanished older backup
                pass
            continue
        if same and skim_attributes(copy) == source_skim:
            return copy
    return _write_kept_copy(path, folder, template, named, options, source_skim)


def _forget_all(destinations) -> None:
    for item in destinations:
        stale.forget(item)


def standing(destinations) -> list[Path]:
    """Those of the destinations where a file is that a build could read or somebody could have typed: everything but a PDF."""
    return [path for path in dict.fromkeys(map(Path, destinations)) if path.is_file() and not _start(path).startswith(b"%PDF-")]


def refuse(destinations, document: Path, target: str | None, **project) -> set[Path]:
    """Stop when one of the ``destinations`` is a file of the project; with `--allow-overwrite` return those instead. Without a
    ``target`` its name comes from the file's ending."""
    all_destinations = list(dict.fromkeys(map(Path, destinations)))
    destinations = standing(all_destinations)
    if not destinations:
        return set()
    read = files_read(document, sorted({path.suffix for path in destinations if path.suffix}), **project)
    given_up = set()
    for path in destinations:
        kind = read.get(_identity(path))
        what = "a settings file of the project" if is_settings_file(path) else f"a {kind} that this build reads" if kind else None
        if what is None:
            continue
        if not core.ALLOW_OVERWRITE_CLI:
            _forget_all(all_destinations)
            raise UsageError(f"{core.display_path(path)} is {what}; the {target or core.format_from_output(path) or 'new'} output would "
                             "replace it. Give another name with -o, or another folder (--allow-overwrite writes over it in this run).")
        given_up.add(path)
    return given_up


def guard(destinations, document: Path, target: str, *, metadata_files=(), sources=(), **project) -> None:
    """Refuse a file of the project, then keep a copy of every other file that is about to be replaced and that pdfmd did not write,
    and of any PDF with marks, Skim notes, or that cannot be read to check for marks (unless `keep-marked-pdf` is off)."""
    destinations = [path for path in dict.fromkeys(map(Path, destinations)) if path.is_file()]
    source_ids = {identity for source in (document, *sources) if (identity := _identity(source)) is not None}
    for path in destinations:
        if (identity := _identity(path)) is not None and identity in source_ids:
            if target == core.ASSEMBLED_FORMAT:
                return                                      # refused with words of its own
            _forget_all(destinations)
            raise UsageError(f"{core.display_path(path)} is the source itself; the {target} output would replace it. "
                             "Give another name with -o, or another folder.")
    given_up = refuse(destinations, document, target, metadata_files=metadata_files, sources=sources, **project)
    for path in destinations:
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            continue
        if not size and not skim_attributes(path):
            continue
        if path not in given_up and _start(path).startswith(b"%PDF-"):
            if not keep_marked_pdf_wanted(document, metadata_files):
                continue
            skim = skim_attributes(path)
            written = pdfmd_wrote(path, document)
            if written and not skim:
                continue
            status = "clean" if written else pdf_marks_status(path)
            if status == "clean" and not skim:
                continue
            if status == "marked" and skim:
                reason = "has marks and Skim notes"
            elif status == "unreadable" and skim:
                reason = "could not be read to check for marks and has Skim notes"
            elif skim:
                reason = "has Skim notes"
            elif status == "marked":
                reason = "has marks in it"
            else:
                reason = "could not be read to check for marks"
            try:
                copy = keep_copy(path, document, metadata_files, skim=skim)
            except OSError as error:
                _forget_all(destinations)
                raise UsageError(f"{core.display_path(path)} {reason}, and pdfmd could not keep it before the {target} output "
                                 f"replaces it ({error}). Give another name with -o, or another folder.") from None
            emit("warning", "output-pdf-marked", f"WARN  {core.display_path(path)}: {reason}; "
                 f"the {target} output replaces it, and the old file is kept as {core.display_path(copy)} "
                 "(keep-marked-pdf: false turns this off)", file=sys.stderr, source=path)
            continue
        if pdfmd_wrote(path, document):
            continue
        try:
            copy = keep_copy(path, document, metadata_files)
        except OSError as error:
            _forget_all(destinations)
            raise UsageError(f"pdfmd has no record of writing {core.display_path(path)} as it is now, and could not keep it before the {target} output "
                             f"replaces it ({error}). Give another name with -o, or another folder.") from None
        emit("warning", "output-kept", f"WARN  {core.display_path(path)}: pdfmd has no record of writing this file as it is now; "
             f"the {target} output replaces it, and the old file is kept as {core.display_path(copy)}", file=sys.stderr, source=path)


def state(path: Path):
    """What tells whether a file was written since."""
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


def record_written(sources, outputs) -> None:
    """Leave a build record for files that another program wrote for pdfmd, so that the next run knows them."""
    from pdfmd_buildinfo.build import build_record

    for source, output in zip(sources, outputs):
        if output.is_file():
            with build_record(source, []) as recorder:
                if recorder is not None:
                    recorder.finish(core.Built((source, True, ""), output=output))
