"""`pdfmd x.mdz`, `--list`, `--unpack` and `--check` for one archive.

A build unpacks the archive into a scratch folder of its own, deeper than the folders that pdfmd looks up from a document, so nothing lies beside it that
is not its own; the settings written above it hold what the manifest says. An `.mdz` is made to be passed on, so without --trust-embedded no code that came
in it runs: `check_lua_filters` asks `pdfmd_mdz.holds`, a `.qmd` is refused, and the files that a tool would run by itself (`runs_by_itself`) are left out
of the scratch folder."""

from __future__ import annotations

import atexit
import hashlib
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import mkdtemp

from pdfmd_base import UsageError, core
from pdfmd_log import emit

from . import FOREIGN, HELD, SUFFIX, allow_only, checking, kits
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
    for name, (attr, unit, default) in SETTINGS.items():
        value = user_option(name)
        number = default if value is None else core.option_flag_number(value)
        if number is None or not 0 <= number < float("inf"):
            emit("warning", "mdz-limit-invalid", f"WARN  {name}: {value!r} is not a number of 0 or more; {default} is used", file=sys.stderr)
            number = default
        values[attr] = number * unit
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


BESIDE = ("pdfmd/used/", "pdfmd/tex/", "pdfmd/kits/")       # unpacked beside the project (`unpack_build_layout()`), where a document can name a file by its path


def is_sidecar(name: str) -> bool:
    """Whether ``name`` lies inside pdfmd's archive sidecar folder (`pdfmd/`)."""
    return name == "pdfmd" or name.startswith("pdfmd/")


def _filtered_archive(found: Archive, skip: set[str], *, skip_sidecar_dirs: bool = False) -> Archive:
    return Archive(
        path=found.path,
        files={name: info for name, info in found.files.items() if name not in skip},
        folders=[name for name in found.folders if not (skip_sidecar_dirs and is_sidecar(name))],
        links=list(found.links),
        left_out=list(found.left_out),
        notes=list(found.notes),
    )


def entry_of(found: Archive, manifest: Manifest, asked: str | None) -> str:
    """The first file, `pdfmd.main` for a pdfmd-written archive, or the one that --entry names (any file of the archive). `entryPoint` of pdfmd's own archives is
    the main document or its page of contents; where it names any other file, another program has chosen that one since, and it counts."""
    if asked:
        name = asked.replace("\\", "/")
        entry = found.find(name[2:] if name.startswith("./") else name)
        if entry is None:
            raise MdzError("ERR_ENTRYPOINT_MISSING", f"--entry {asked}: no such file in it", markdown_files(found))
        return entry
    if manifest.ours:
        own = manifest.data["pdfmd"]
        main, pages = own.get("main"), own.get("generated")
        if isinstance(main, str) and main.strip():
            plain = main[2:] if main.startswith("./") else main
            hit = found.find(plain)
            named = manifest.entry
            ours = named is None or named == own.get("contents") or isinstance(pages, dict) and named in pages or found.find(named) == hit
            if hit is not None and not is_sidecar(hit) and ours:
                return hit
    return first_file(found, manifest)


def refusal(path: Path, error: MdzError) -> int:
    advice = ""
    if error.code in ("ERR_ENTRYPOINT_UNRESOLVED", "ERR_ENTRYPOINT_MISSING", "ERR_ENTRYPOINT_INVALID") and error.candidates:
        advice = ". --entry NAME opens one: " + ", ".join(error.candidates)
    elif "--trust-embedded" in str(error):
        pass                                        # it says what to do itself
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
    folders, _, last = name.casefold().rpartition("/")
    above = folders.split("/")
    if last == "config" and above[-1] == ".git" or above[-2:] == [".git", "hooks"]:
        return True             # git starts what these name, also for a mere `git status`
    return last in RUN_NAMES or last.startswith(RUN_STARTS) or last.endswith(RUN_SUFFIXES)


def withhold(found: Archive, allowed=()) -> None:
    """Leave out of a build what a tool would run by itself; --unpack writes it like any other file. The check of a copy keeps what ran for the document, any other
    build what was ``allowed``, by its SHA-256."""
    check = checking()
    ran = (check or {}).get("ran") or allowed
    own = kits.own_ones(found)
    names = [name for name in found.files if runs_by_itself(name) and not kits.belongs_to(name, own) and not (ran and hashlib.sha256(read_file(found, name)).hexdigest() in ran)]
    for name in names:
        del found.files[name]
    if names:
        emit("warning" if check is None else "note", "mdz-code-held", f"WARN  {core.display_path(found.path)}: not used, since a program would run it: {', '.join(names)}. "
             "Read it first (--unpack), then add --trust-embedded", file=sys.stderr, source=found.path, degraded="code-not-run")


def write_out(found: Archive, folder: Path) -> None:
    for name, why in unpack(found, folder, place):
        emit("warning", "mdz-not-unpacked", f"WARN  {core.display_path(found.path)}: {name} stays in the archive: {why}", file=sys.stderr, source=found.path)


def title_from_text(manifest: dict) -> bool:
    """Whether pdfmd took the manifest's title from the text (`writer.title_of`). It stands there already, so a build doesn't put it above the text once more."""
    ours = manifest.get("pdfmd")
    return isinstance(ours, dict) and isinstance(ours.get("title"), str) and ours["title"] == manifest.get("title")


def below_everything(manifest: Manifest, folder: Path, *, used_dir: Path | None = None) -> dict:
    """What the manifest says as metadata, for the lowest layer: MDZip's own fields and `pandoc`, the field of mdzip-pandoc."""
    meta: dict = {}
    for key, name in (("title", "title"), ("language", "lang"), ("description", "description")):
        if manifest.text(key) and not (key == "title" and title_from_text(manifest.data)):
            meta[name] = manifest.text(key)
    author = manifest.data.get("author")
    if isinstance(author, dict) and isinstance(author.get("name"), str) and author["name"].strip():
        meta["author"] = author["name"]
    words = manifest.data.get("keywords")
    if isinstance(words, list) and words and all(isinstance(word, str) for word in words):
        meta["keywords"] = words
    pandoc = manifest.data.get("pandoc")
    if isinstance(pandoc, dict):
        def inside(value):
            """The file in the unpacked folder (or sibling ``used_dir`` for `pdfmd/used/`); None if absent or outside."""
            if not isinstance(value, str):
                return None
            if value.startswith("pdfmd/used/") and used_dir is not None:
                sub = value[len("pdfmd/used/"):]
                try:
                    target = place(used_dir, sub)
                except (OSError, ValueError):
                    return None
                return str(target) if target.is_file() else None
            try:
                target = place(folder, value)
            except (OSError, ValueError):
                return None
            return str(target) if target.is_file() else None

        named = pandoc.get("bibliography")
        books = [book for book in map(inside, named if isinstance(named, list) else [named]) if book]
        if books:
            meta["bibliography"] = books
        for key, name in (("csl", "csl"), ("referenceDoc", "reference-doc")):
            if inside(pandoc.get(key)):
                meta[name] = inside(pandoc.get(key))
    return meta


@dataclass
class BuildLayout:
    above_dir: Path
    project_dir: Path
    used_dir: Path | None = None
    tex_dir: Path | None = None
    kits_dir: Path | None = None
    aliases: dict[Path, str] = field(default_factory=dict)


def texinputs_with_dir(existing: str | None, tex_dir: Path) -> str:
    """Append ``tex_dir`` (and any subdirectories) to ``TEXINPUTS`` after the project folder, with a trailing separator."""
    dirs = [tex_dir, *sorted(item for item in tex_dir.rglob("*") if item.is_dir())]
    additions = os.pathsep.join(str(item) for item in dirs)
    current = existing or ""
    if current:
        base_val = current if current.endswith(os.pathsep) else current + os.pathsep
        return f"{base_val}{additions}{os.pathsep}"
    return f".{os.pathsep}{additions}{os.pathsep}"


def _write_sidecar_subdir(found: Archive, prefix: str, target_root: Path) -> Path | None:
    entries = [name for name in found.files if name.startswith(prefix)]
    if not entries:
        return None
    target_root.mkdir(parents=True, exist_ok=True)
    for name in entries:
        sub = name[len(prefix):]
        try:
            dest = place(target_root, sub)
        except (OSError, ValueError) as error:
            emit("warning", "mdz-not-unpacked", f"WARN  {core.display_path(found.path)}: {name} stays in the archive: {error}",
                 file=sys.stderr, source=found.path)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(read_file(found, name))
    return target_root


def unpack_build_layout(found: Archive, manifest: Manifest, scratch: Path, unpack_project=None) -> BuildLayout:
    """Unpack project files and sidecar folders (`pdfmd/above/`, `pdfmd/used/`, `pdfmd/tex/`, `pdfmd/kits/`) into separate scratch trees. ``unpack_project(folder)``
    puts the project there itself (Colophon's working folder, which keeps a record)."""
    above_root = scratch / "mdz" / "above"
    used_dir = _write_sidecar_subdir(found, "pdfmd/used/", scratch / "used")
    tex_dir = _write_sidecar_subdir(found, "pdfmd/tex/", scratch / "tex")
    kits_dir = kits.unpack_kits(found, scratch)

    aliases: dict[Path, str] = {}
    above_own = above_root / ".pdfmd"
    above_own.mkdir(parents=True, exist_ok=True)
    (above_own / "config.yaml").write_text(core.yaml.safe_dump({"inherit": False}), encoding="utf-8")
    aliases[above_own / "config.yaml"] = ""

    global_entry = found.find("pdfmd/above/global.yaml") if manifest.ours else None
    if global_entry is not None:
        from pdfmd_metadata import GLOBAL_OF_ARCHIVE

        (above_own / "metadata.yaml").write_bytes(read_file(found, global_entry))
        (above_own / GLOBAL_OF_ARCHIVE).touch()            # below a kit's defaults, as on the computer where the archive was made
        aliases[above_own / "metadata.yaml"] = global_entry

    # Mount manifest metadata above global.yaml (or as the lowest layer for third-party archives)
    # and below any ancestor pdfmd/above/<N>/ layers.
    current = above_root
    meta = below_everything(manifest, Path(), used_dir=used_dir)  # placeholder; rewritten once project_dir is known
    has_manifest_layer = bool(meta) or not manifest.ours
    manifest_dir: Path | None = None
    if has_manifest_layer:
        manifest_dir = current / "manifest"
        (manifest_dir / ".pdfmd").mkdir(parents=True, exist_ok=True)
        current = manifest_dir

    # Numbered ancestor layers: 0 is outermost, higher numbers are closer to the project.
    ancestor_indices: dict[int, dict[str, str]] = {}
    if manifest.ours:
        for name in found.files:
            if not name.startswith("pdfmd/above/"):
                continue
            rest = name[len("pdfmd/above/"):].split("/")
            if len(rest) == 2 and re.fullmatch(r"\d+", rest[0]) and rest[1] in ("config.yaml", "metadata.yaml"):
                ancestor_indices.setdefault(int(rest[0]), {})[rest[1]] = name
    for idx in sorted(ancestor_indices):
        layer_dir = current / str(idx)
        dot = layer_dir / ".pdfmd"
        dot.mkdir(parents=True, exist_ok=True)
        for fname, archive_name in ancestor_indices[idx].items():
            (dot / fname).write_bytes(read_file(found, archive_name))
            aliases[dot / fname] = archive_name
        current = layer_dir

    project_dir = current / "in" / "project"
    project_dir.mkdir(parents=True, exist_ok=True)

    if unpack_project is not None:
        unpack_project(project_dir)
    else:
        sidecars = {name for name in found.files if is_sidecar(name)}
        write_out(_filtered_archive(found, sidecars, skip_sidecar_dirs=True), project_dir)

    # Now write manifest metadata layer with paths resolved against the unpacked project_dir and used_dir.
    meta = below_everything(manifest, project_dir, used_dir=used_dir)
    if not manifest.ours:
        meta["pdfmd-options"] = {"flavour": "mdzip"}
    if manifest_dir is not None and meta:
        meta_path = manifest_dir / ".pdfmd" / "metadata.yaml"
        meta_path.write_text(core.yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8")
        aliases[meta_path] = NAME if manifest.present else ""
    elif global_entry is None and meta:
        meta_path = above_own / "metadata.yaml"
        meta_path.write_text(core.yaml.safe_dump(meta, allow_unicode=True, sort_keys=False), encoding="utf-8")
        aliases[meta_path] = NAME if manifest.present else ""

    return BuildLayout(above_dir=above_root, project_dir=project_dir, used_dir=used_dir, tex_dir=tex_dir, kits_dir=kits_dir, aliases=aliases)


def settings_above(folder: Path, manifest: Manifest, *, used_dir: Path | None = None) -> None:
    """The folder over the project says what the manifest says, below everything the project itself says. The search for settings ends there: what lies in
    the system's temporary folder is not this project's."""
    own = folder / ".pdfmd"
    own.mkdir(parents=True, exist_ok=True)
    (own / "config.yaml").write_text(core.yaml.safe_dump({"inherit": False}), encoding="utf-8")
    meta = below_everything(manifest, folder / "in" / "project", used_dir=used_dir)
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
    kits.asked = getattr(args, "mdz_kits", None)
    try:
        found, manifest = opened(path, args)
        if args.list_only or args.check:
            return listing(path, found, manifest, args)
        if args.unpack:
            return unpack_command(path, found, manifest, args)
        entry = entry_of(found, manifest, args.entry)
        from .confine import begin
        from .trust import decide_trust, is_foreign

        decision = decide_trust(path, found, manifest, entry, args)
        trust_allowed = decision.allowed
        if Path(entry).suffix.casefold() == ".qmd" and not trust_allowed:
            raise MdzError("ERR_ENTRYPOINT_INVALID", f"{entry} is a Quarto file, whose code would run. Read it first (--unpack), then add --trust-embedded")
        foreign = decision.reason != "flag" and is_foreign(path)[0]
        if Path(entry).suffix.casefold() in (".tex", ".ltx") and foreign and not trust_allowed and checking() is None:
            raise MdzError("ERR_ENTRYPOINT_INVALID", f"{entry} is a LaTeX document, which can read files of this computer. Read it first (--unpack), then add --trust-embedded")
        tell(path, found, manifest)
        scratch = Path(mkdtemp(prefix="pdfmd-mdz-")).resolve()
        atexit.register(shutil.rmtree, scratch, ignore_errors=True)
        check = checking()
        if trust_allowed:
            # a filter embedded in a text did not run for the document without the person's word, and the question about the code of the archive does not show it
            args.trust_embedded = check is None and decision.reason in ("flag", "saved-here")
            if args.trust_embedded or check is not None and check.get("tools") is True:
                core.ALLOW_DOCUMENT_LIMITS_CLI = (*core.ALLOW_DOCUMENT_LIMITS_CLI, ("tool-paths",))
        shown = {item.sha256 for item in decision.items} if trust_allowed and decision.reason not in ("flag", "saved-here") else None
        if not trust_allowed or check is not None or shown is not None:
            withhold(found, shown or ())
        layout = unpack_build_layout(found, manifest, scratch)
        folder = layout.project_dir
        if manifest.present:
            from .writer import manifest_beside

            manifest_beside(folder).write_bytes(read_file(found, NAME))         # for a copy that this run writes
        if not trust_allowed or check is not None:  # `holds()` knows what of a checked copy may run
            os.environ[HELD] = str(scratch)         # with what lies beside the project; a second pdfmd that this run starts (for a Word file) holds it back too
        else:
            os.environ.pop(HELD, None)
            if decision.reason != "saved-here":
                os.environ[FOREIGN] = str(scratch)  # what this run packs again is still somebody else's
                if shown is not None:
                    allow_only(scratch, shown)      # what the question did not show stays held, and so does an archive that changed since
        begin(scratch, folder, foreign, latex=trust_allowed)
        kits.enter(layout.kits_dir)
        if layout.tex_dir is not None:
            os.environ["TEXINPUTS"] = texinputs_with_dir(os.environ.get("TEXINPUTS"), layout.tex_dir)
    except MdzError as error:
        return refusal(path, error)
    except OSError as error:
        emit("error", "mdz-read", f"ERROR  {core.display_path(path)}: cannot be read ({error.strerror or error})", file=sys.stderr, source=path)
        return 1
    document = folder / entry
    texts = [name for name in markdown_files(found) if not is_sidecar(name)]
    target = args.to.casefold() if args.to else "pdf"
    if args.out is None or args.out.is_dir():
        args.out = (args.out or path.parent) / (path.stem + core.FORMAT_EXTENSION.get(target, f".{target}"))
    if args.self_contained is None:
        args.self_contained = True                  # the page's pictures lie in a folder that is gone after the run
    project_files = [name for name in found.files if not is_sidecar(name)]
    if manifest.mode == "project" and len(texts) > 1:
        emit("note", "mdz-project", f"NOTE  {core.display_path(path)} holds separate documents; {entry} is built (--entry NAME builds another, --list shows them)")
    if args.out.suffix.lower() in NAMES_ITS_FILES and any(name.lower().endswith(PICTURES) for name in project_files):
        emit("note", "mdz-pictures-stay", f"NOTE  {core.display_path(args.out)} names pictures that stay in {core.display_path(path)}. "
             "To have them beside it, unpack the archive (--unpack) and build there")
    for name in texts:
        core.DISPLAY_ALIAS[folder / name] = path / name
    core.DISPLAY_ALIAS[document] = path
    for target_path, archive_name in layout.aliases.items():
        core.DISPLAY_ALIAS[target_path] = (path / archive_name) if archive_name else path
    emit("normal", None, f"ARCHIVE   {core.display_path(path)}: {entry}, {len(project_files)} files")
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
    to_unpack = found
    if manifest.ours:
        skip: set[str] = {name for name in found.files if is_sidecar(name)}
        generated = manifest.data.get("pdfmd", {}).get("generated")
        if isinstance(generated, dict):
            for gen_name, expected in generated.items():
                if not isinstance(expected, str):
                    continue
                stored = found.find(gen_name)
                if stored is None:
                    continue
                actual = hashlib.sha256(read_file(found, stored)).hexdigest()
                if actual == expected:
                    skip.add(stored)
        to_unpack = _filtered_archive(found, skip, skip_sidecar_dirs=True)
    write_out(to_unpack, folder)
    emit("result", None, f"OK    {core.display_path(path)} > {core.display_path(folder)}/ ({len(to_unpack.files)} files)")
    return 0
