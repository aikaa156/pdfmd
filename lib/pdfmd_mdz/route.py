"""`pdfmd x.mdz`, `--list`, `--unpack` and `--check` for one archive.

A build unpacks the archive into a scratch folder of its own, deeper than the folders that pdfmd looks up from a document, so nothing lies beside it that
is not its own; the settings written above it hold what the manifest says. An `.mdz` is made to be passed on, so without --trust-embedded no code that came
in it runs: `check_lua_filters` asks `pdfmd_mdz.holds`, a `.qmd` is refused, and the files that a tool would run by itself (`runs_by_itself`) are left out
of the scratch folder."""

from __future__ import annotations

import atexit
import os
import shutil
import sys
from pathlib import Path
from tempfile import mkdtemp

from pdfmd_base import UsageError, core
from pdfmd_log import emit

from . import HELD, SUFFIX
from .container import Archive, Limits, MdzError, read, read_file, readable, unpack
from .manifest import NAME, Manifest, first_file, markdown_files, parse

MIB = 1 << 20
# the user setting -> (field of Limits, its unit, its default); 0 is no limit
SETTINGS = {
    "mdz-max-files": ("files", 1, 100000), "mdz-max-file-mb": ("file_bytes", MIB, 1024), "mdz-max-total-mb": ("total_bytes", MIB, 4096),
    "mdz-max-ratio": ("ratio", 1, 1000), "mdz-ratio-from-mb": ("ratio_from_bytes", MIB, 1), "mdz-max-manifest-mb": ("manifest_bytes", MIB, 16),
}
# Files that a tool of the build runs without being asked: latexmk's settings are Perl, those of Mermaid's browser JavaScript, and Windows looks for a
# program in the folder it works in before it looks at PATH.
RUN_NAMES = ("latexmkrc", ".latexmkrc")
RUN_STARTS = (".puppeteerrc", "puppeteer.config.")
RUN_SUFFIXES = (".exe", ".com", ".bat", ".cmd", ".dll", ".ps1", ".vbs", ".lnk")
# commands that read a document as it lies on the disk, or write into it: in an archive they would work on a copy that is thrown away
NOT_YET = ("check_docx", "init", "extract_tables", "expand_tables", "expand_calc", "extract_inline_csv", "fix_tables", "last_build", "history", "history_diff",
           "history_restore", "init_backups", "history_to_file", "history_to_notes", "merge_history", "check_fonts", "edit", "init_vscode", "split",
           "list_parts", "watch", "check_source", "excerpts", "which")
# Text formats that name their pictures. A page is made self-contained instead; the other formats hold them anyway.
NAMES_ITS_FILES = (".md", ".tex", ".typ", ".rst", ".org", ".adoc")
PICTURES = (".png", ".jpg", ".jpeg", ".svg", ".pdf", ".gif", ".webp", ".tif", ".tiff", ".bmp")


def given(args) -> bool:
    return any(Path(path).suffix.casefold() == SUFFIX for path in args.path or [])


def limits() -> Limits:
    from pdfmd_config.limits import user_option

    values = {}
    for name, (field, unit, default) in SETTINGS.items():
        value = user_option(name)
        number = default if value is None else core.option_flag_number(value)
        if number is None or not 0 <= number < float("inf"):
            emit("warning", "mdz-limit-invalid", f"WARN  {name}: {value!r} is not a number of 0 or more; {default} is used", file=sys.stderr)
            number = default
        values[field] = number * unit
    return Limits(**values)


def opened(path: Path, args) -> tuple[Archive, Manifest]:
    """The archive and its manifest. --mdz-lenient takes a manifest that cannot be read as none and leaves out names that are not allowed, each one named."""
    if not path.is_file():
        raise UsageError(f"{path}: no such file")
    allowed = limits()
    found = read(path, allowed, args.mdz_lenient)
    manifest = Manifest()
    if NAME in found.files:
        try:
            if allowed.over("manifest_bytes", found.files[NAME].file_size):
                raise MdzError("ERR_LIMIT_EXCEEDED", f"manifest.json is over the limit of {readable(allowed.manifest_bytes)} (mdz-max-manifest-mb)")
            manifest = parse(read_file(found, NAME))
        except MdzError as error:
            if not (args.mdz_lenient or args.entry):
                raise
            found.notes.append((error.code, f"{error}; read as if it had no manifest"))
    return found, manifest


def entry_of(found: Archive, manifest: Manifest, asked: str | None) -> str:
    """The first file, or the one that --entry names (any file of the archive)."""
    if not asked:
        return first_file(found, manifest)
    name = asked.replace("\\", "/")
    entry = found.find(name[2:] if name.startswith("./") else name)
    if entry is None:
        raise MdzError("ERR_ENTRYPOINT_MISSING", f"--entry {asked}: no such file in it", markdown_files(found))
    return entry


def refusal(path: Path, error: MdzError) -> int:
    advice = ""
    if error.code in ("ERR_ENTRYPOINT_UNRESOLVED", "ERR_ENTRYPOINT_MISSING", "ERR_ENTRYPOINT_INVALID") and error.candidates:
        advice = ". --entry NAME opens one: " + ", ".join(error.candidates)
    elif error.code in ("ERR_ENTRYPOINT_INVALID", "ERR_MODE_UNSUPPORTED", "ERR_VERSION_UNSUPPORTED", "ERR_MANIFEST_INVALID"):
        advice = ". --mdz-lenient reads it as if it had no manifest"
    elif error.code in ("ERR_PATH_INVALID", "ERR_DUPLICATE_PATH", "ERR_PATH_CONFLICT"):
        advice = ". --mdz-lenient leaves such files out"
    elif error.code == "ERR_LIMIT_EXCEEDED":
        advice = ". The limits are options of your own config; 0 is no limit"
    emit("error", "mdz-refused", f"ERROR  {core.display_path(path)}: {error}{advice} [{error.code}]", file=sys.stderr, source=path)
    return 1


def tell(path: Path, found: Archive, manifest: Manifest) -> None:
    for code, text in (*found.notes, *manifest.notes):
        kind = "warning" if code.startswith("ERR_") else "note"
        emit(kind, "mdz-irregular", f"{'WARN' if kind == 'warning' else 'NOTE'}  {core.display_path(path)}: {text}",
             **({"file": sys.stderr} if kind == "warning" else {}), source=path)
    for name, why in found.left_out:
        emit("warning", "mdz-left-out", f"WARN  {core.display_path(path)}: left out: {why}", file=sys.stderr, source=path)


def place(folder: Path, name: str) -> Path:
    from pdfmd_assemble.paths import check_portable_parts, confined_destination, relative_parts

    check_portable_parts(relative_parts(name))
    return confined_destination(folder, name)


def runs_by_itself(name: str) -> bool:
    last = name.rsplit("/", 1)[-1].casefold()
    return last in RUN_NAMES or last.startswith(RUN_STARTS) or last.endswith(RUN_SUFFIXES)


def withhold(found: Archive) -> None:
    """Leave out of a build what a tool would run by itself; --unpack writes it like any other file."""
    names = [name for name in found.files if runs_by_itself(name)]
    for name in names:
        del found.files[name]
    if names:
        emit("warning", "mdz-code-held", f"WARN  {core.display_path(found.path)}: not used, since a program would run it: {', '.join(names)}. "
             "Read it first (--unpack), then add --trust-embedded", file=sys.stderr, source=found.path, degraded="code-not-run")


def write_out(found: Archive, folder: Path) -> None:
    for name, why in unpack(found, folder, place):
        emit("warning", "mdz-not-unpacked", f"WARN  {core.display_path(found.path)}: {name} stays in the archive: {why}", file=sys.stderr, source=found.path)


def below_everything(manifest: Manifest, folder: Path) -> dict:
    """What the manifest says as metadata, for the lowest layer: MDZip's own fields and `pandoc`, the field of mdzip-pandoc."""
    meta: dict = {}
    for field, name in (("title", "title"), ("language", "lang"), ("description", "description")):
        if manifest.text(field):
            meta[name] = manifest.text(field)
    author = manifest.data.get("author")
    if isinstance(author, dict) and isinstance(author.get("name"), str) and author["name"].strip():
        meta["author"] = author["name"]
    words = manifest.data.get("keywords")
    if isinstance(words, list) and words and all(isinstance(word, str) for word in words):
        meta["keywords"] = words
    pandoc = manifest.data.get("pandoc")
    if isinstance(pandoc, dict):
        def inside(value):
            """The file in the unpacked folder; None for one that is not there or leads out."""
            try:
                target = place(folder, value) if isinstance(value, str) else None
            except (OSError, ValueError):
                return None
            return str(target) if target is not None and target.is_file() else None

        named = pandoc.get("bibliography")
        books = [book for book in map(inside, named if isinstance(named, list) else [named]) if book]
        if books:
            meta["bibliography"] = books
        for field, name in (("csl", "csl"), ("referenceDoc", "reference-doc")):
            if inside(pandoc.get(field)):
                meta[name] = inside(pandoc.get(field))
    return meta


def settings_above(folder: Path, manifest: Manifest) -> None:
    """The folder over the project says what the manifest says, below everything the project itself says. The search for settings ends there: what lies in
    the system's temporary folder is not this project's."""
    own = folder / ".pdfmd"
    own.mkdir()
    (own / "config.yaml").write_text(core.yaml.safe_dump({"inherit": False}), encoding="utf-8")
    meta = below_everything(manifest, folder / "in" / "project")
    if not manifest.ours:
        meta["pdfmd-options"] = {"flavour": "mdzip"}
    if meta:
        (own / "metadata.yaml").write_text(core.yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8")


def route(args) -> int | None:
    """A run on an `.mdz`: the exit status of --list, --unpack and --check, or None with the run pointed at the unpacked first file."""
    paths = [Path(path) for path in args.path or []]
    if len(paths) != 1 or args.batch or args.report:
        raise UsageError("an .mdz is read one at a time: pdfmd project.mdz (not with other files, -b or -r)")
    command = next((name for name in NOT_YET if getattr(args, name, None) not in (None, False)), None)
    if args.to_many and not (args.list_only or args.check or args.unpack):
        return core.multi_target_command(args)      # each format is a run of its own, which comes here again
    if command:
        raise UsageError(f"--{command.replace('_', '-')} does not work inside an .mdz. Unpack it first: pdfmd --unpack {paths[0]}")
    path = paths[0]
    try:
        found, manifest = opened(path, args)
        if args.list_only or args.check:
            return listing(path, found, manifest, args)
        if args.unpack:
            return unpack_command(path, found, manifest, args)
        entry = entry_of(found, manifest, args.entry)
        if Path(entry).suffix.casefold() == ".qmd" and not args.trust_embedded:
            raise MdzError("ERR_ENTRYPOINT_INVALID", f"{entry} is a Quarto file, whose code would run. Read it first (--unpack), then add --trust-embedded")
        tell(path, found, manifest)
        scratch = Path(mkdtemp(prefix="pdfmd-mdz-")).resolve()
        atexit.register(shutil.rmtree, scratch, ignore_errors=True)
        above = scratch / "mdz" / "above"
        folder = above / "in" / "project"
        folder.mkdir(parents=True)
        if not args.trust_embedded:
            withhold(found)
            os.environ[HELD] = str(folder)          # a second pdfmd that this run starts (for a Word file) holds it back as well
        else:
            core.ALLOW_DOCUMENT_LIMITS_CLI = (*core.ALLOW_DOCUMENT_LIMITS_CLI, ("tool-paths",))
        write_out(found, folder)
    except MdzError as error:
        return refusal(path, error)
    except OSError as error:
        emit("error", "mdz-read", f"ERROR  {core.display_path(path)}: cannot be read ({error.strerror or error})", file=sys.stderr, source=path)
        return 1
    settings_above(above, manifest)
    document = folder / entry
    texts = markdown_files(found)
    if manifest.mode == "project" and len(texts) > 1:
        emit("note", "mdz-project", f"NOTE  {core.display_path(path)} holds separate documents; {entry} is built (--entry NAME builds another, --list shows them)")
    target = args.to.casefold() if args.to else "pdf"
    if args.out is None or args.out.is_dir():
        args.out = (args.out or path.parent) / (path.stem + core.FORMAT_EXTENSION.get(target, f".{target}"))
    if args.self_contained is None:
        args.self_contained = True                  # the page's pictures lie in a folder that is gone after the run
    if args.out.suffix.lower() in NAMES_ITS_FILES and any(name.lower().endswith(PICTURES) for name in found.files):
        emit("note", "mdz-pictures-stay", f"NOTE  {core.display_path(args.out)} names pictures that stay in {core.display_path(path)}. "
             "To have them beside it, unpack the archive (--unpack) and build there")
    for name in texts:
        core.DISPLAY_ALIAS[folder / name] = path / name
    core.DISPLAY_ALIAS[document] = path
    core.DISPLAY_ALIAS[above / ".pdfmd" / "metadata.yaml"] = path / NAME if manifest.present else path     # where its contents come from
    core.DISPLAY_ALIAS[above / ".pdfmd" / "config.yaml"] = path
    emit("normal", None, f"ARCHIVE   {core.display_path(path)}: {entry}, {len(found.files)} files")
    args.path = [document]
    return None


def listing(path: Path, found: Archive, manifest: Manifest, args) -> int:
    """--list and --check: what is in it, which file opens first, and what is not as the specification asks."""
    tell(path, found, manifest)
    try:
        entry = entry_of(found, manifest, args.entry)
        problem = None
    except MdzError as error:
        entry, problem = None, error
    if args.list_only:
        for name, info in found.files.items():
            print(f"{readable(info.file_size):>10}  {name}" + ("  (opens first)" if name == entry else ""))
    size = sum(info.file_size for info in found.files.values())
    emit("result", None, f"ARCHIVE   {core.display_path(path)}: {len(found.files)} files, {readable(size)}, "
         + (f"opens {entry}" if entry else "no first file") + f", {manifest.mode}" + ("" if manifest.present else ", no manifest"))
    return refusal(path, problem) if problem is not None else 0


def unpack_command(path: Path, found: Archive, manifest: Manifest, args) -> int:
    folder = args.out if args.out is not None else path.with_suffix("")
    if folder.is_symlink() or folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        emit("error", "mdz-unpack-exists", f"ERROR  {core.display_path(folder)} is there already; nothing is written over. -o FOLDER names another one",
             file=sys.stderr, source=path)
        return 1
    tell(path, found, manifest)
    folder.mkdir(parents=True, exist_ok=True)
    write_out(found, folder)
    emit("result", None, f"OK    {core.display_path(path)} > {core.display_path(folder)}/ ({len(found.files)} files)")
    return 0
