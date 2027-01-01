"""Write a pdfmd project into a single `.mdz` archive (docs/design/mdz.md, step 3a).

Packs the project folder byte-for-byte (including hidden `.pdfmd/` and `.backups/*.hst`),
skips OS/build junk and LaTeX leftovers, resolves symlinks while recording them in the
manifest, lifts the archive root up to two levels for referenced sibling folders
(`bundle_reach`), copies ancestor `.pdfmd/` layers and global metadata into `pdfmd/above/`,
external bibliography/CSL/reference-doc files into `pdfmd/used/`, and requested personal
TeX packages into `pdfmd/tex/`. Generates a page of contents (`index.md` / `contents.md`)
for multi-part projects and non-Markdown main files, writes atomically via a sibling temp
file, and verifies the archive by reading it back before replacing the target.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
import urllib.parse
import zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile

import pdfmd_attach
from pdfmd_base import UsageError, core
from pdfmd_log import emit

from . import SUFFIX
from .container import MdzError, open_zip, read, read_file
from .kits import UNPACKED, outside_kits
from .manifest import MARKDOWN, NAME, dump, first_file, merge_manifest, parse
from .route import is_sidecar, limits, title_from_text

SPEC_VERSION = "1.2.2"
SKIP_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__"})
STORED_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf",
    ".zip", ".xz", ".gz", ".bz2", ".mp4", ".mov",
    ".woff2", ".avif", ".heic",
})
DOC_SUFFIXES = (".md", ".markdown", ".tex", ".typ", ".qmd")
HEADING_RE = re.compile(r"^\s*#\s+(.+?)\s*$", re.MULTILINE)
DEFAULT_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


HOMEPAGE = "https://github.com/aliperdehan/pdfmd"


def link_target_of(link: Path) -> str:
    """Where a symbolic link leads, as it was typed: Windows puts `\\\\?\\` before a full path."""
    target = os.readlink(link)
    return target[4:] if target.startswith("\\\\?\\") and target[5:6] == ":" else target


def _zip_time(mtime: float | None = None) -> tuple[int, int, int, int, int, int]:
    if mtime is None:
        return DEFAULT_ZIP_TIME
    local = time.localtime(mtime)
    if local.tm_year < 1980:
        return DEFAULT_ZIP_TIME
    return (local.tm_year, local.tm_mon, local.tm_mday, local.tm_hour, local.tm_min, local.tm_sec)


def _compression_for(name: str) -> int:
    return zipfile.ZIP_STORED if Path(name).suffix.lower() in STORED_SUFFIXES else zipfile.ZIP_DEFLATED


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        try:
            Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(parent)))
            return True
        except ValueError:
            return False


def _same_path(first: Path, second: Path) -> bool:
    if os.path.abspath(first) == os.path.abspath(second):
        return True
    try:
        return first.exists() and second.exists() and first.samefile(second)
    except OSError:
        return False


# What pdfmd itself puts into a project's folder for a moment: the live view's copy of a text that is not saved yet, standard input, a text with its wikilinks turned,
# an old PDF while a cropped one is made, and every file that is written beside its place first.
_WORKING = re.compile(r"\.pdfmd-(?:live|stdin|wikilinks|uncropped|case)-.*|\.inkmd-stdin-.*|\.pdfmd-(?:mdz|office)-.*\.part|\..+\.pdfmd-defaults\.[^.]+"
                      r"|\..+\.[0-9]+(?:\.[0-9a-f]{8})?\.(?:tmp|part)|\..+\.edit\.tmp", re.S)


def is_working_file(name: str) -> bool:
    """A file or folder of pdfmd's own that is gone in a moment: no part of the project, whatever text it holds."""
    return _WORKING.fullmatch(name) is not None


def producer() -> dict:
    """What a new manifest says of the program that wrote it [5.3, 14.1]."""
    return {"application": {"name": "pdfmd", "version": core.PDFMD_VERSION, "url": HOMEPAGE}}


def title_of(text: str, name: str) -> str | None:
    """A title for a text that names none: its first heading, else the file's name. None for an empty one."""
    from pdfmd_check.lint import mask_code

    front = core.LEADING_FRONT_MATTER_RE.match(text)
    body = text[front.end():] if front else text
    if not body.strip():
        return None
    visible, _ = mask_code(re.sub(r"(?s)<!--.*?-->", lambda found: re.sub(r"[^\n]", " ", found[0]), body))
    found = re.search(r"(?m)^ {0,3}#{1,6}[ \t]+(\S.*?)[ \t]*$|^(?![ \t]*(?:[-+*>|:#]|\d+[.)][ \t]))[ \t]*(\S[^\n]*)\n(?:=+|-+)[ \t]*$", visible)
    if found:
        heading = body[slice(*found.span(1 if found[1] else 2))]
        heading = re.sub(r"[ \t]+#+$|[ \t]*\{[^{}]*\}$", "", re.sub(r"[ \t]*\{[^{}]*\}$", "", heading))
        heading = re.sub(r"!?\[([^\]]*)\](?:\([^)]*\)|\[[^\]]*\])", r"\1", heading)
        heading = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", re.sub(r"(?<![\\\w])([*_`~]{1,3})(\S(?:.*?\S)?)\1(?!\w)", r"\2", heading)).strip()
        if heading:
            return heading
    return Path(name).stem


def project_walk(base: Path):
    """`os.walk` of a project for packing, without what programs leave behind. A folder that is a link is walked as the folder that it leads to, unless it leads back to one
    that it lies in."""
    for folder, dirnames, filenames in os.walk(base, followlinks=True):
        folder_path, kept = Path(folder), []
        for dirname in sorted(dirnames):
            full = folder_path / dirname
            if dirname in SKIP_DIRS or is_working_file(dirname):
                continue
            if full.is_symlink():
                if not full.exists():
                    emit("warning", "mdz-dead-link", f"WARN  {core.display_path(full)}: symlink target {link_target_of(full)!r} cannot be read; skipped", file=sys.stderr, source=full)
                    continue
                target, above = full.resolve(), folder_path
                chain = [above.resolve()]
                while above != base:
                    above = above.parent
                    chain.append(above.resolve())
                if any(_is_relative_to(place, target) for place in chain):
                    emit("warning", "mdz-link-loop", f"WARN  {core.display_path(full)}: this folder is a link to one that it lies in; left out of the .mdz", file=sys.stderr, source=full)
                    continue
            kept.append(dirname)
        dirnames[:] = kept
        yield folder_path, kept, sorted(filenames)


def _load_existing_manifest(base: Path, output: Path | None) -> tuple[dict | None, dict[str, bytes]]:
    """Existing manifest dict (from `base/manifest.json`, the archive that ``base`` was unpacked from, or existing `output`), plus any TOC bytes from `output`."""
    archived_files: dict[str, bytes] = {}
    disk_manifest = base / NAME
    if disk_manifest.is_file():
        try:
            parsed = parse(disk_manifest.read_bytes())
            return parsed.data, archived_files
        except (MdzError, OSError):
            pass
    opened = opened_manifest(base)
    if opened is not None:
        return opened, archived_files
    if output is not None and output.is_file():
        try:
            with open_zip(output) as zf:
                if NAME in zf.namelist():
                    parsed = parse(zf.read(NAME))
                    generated = parsed.data.get("pdfmd", {}).get("generated")
                    if isinstance(generated, dict):
                        for gen_name in generated:
                            if gen_name in zf.namelist():
                                archived_files[gen_name] = zf.read(gen_name)
                    return parsed.data, archived_files
        except (MdzError, OSError, zipfile.BadZipFile):
            pass
    return None, archived_files


def opened_manifest(base: Path) -> dict | None:
    """What manifest.json says of the archive that is unpacked in ``base``, for a run (`route`) or in Colophon (`save`): it is kept beside the folder, not in it."""
    from .save import preserved_path_for

    for folder in (base, *base.parents):
        try:
            if (kept := manifest_beside(folder)).is_file():
                return parse(kept.read_bytes()).data
            if (kept := preserved_path_for(folder)).is_file():
                with open_zip(kept) as held:
                    return parse(held.read(NAME)).data if NAME in held.namelist() else None
        except (MdzError, OSError, zipfile.BadZipFile):
            return None
    return None


def manifest_beside(folder: Path) -> Path:
    return folder.parent / f".{folder.name}.mdz-manifest.json"


def _recorded_pages(manifest: dict | None) -> dict:
    """The SHA-256 of each page that an earlier archive says it made."""
    ours = manifest.get("pdfmd") if isinstance(manifest, dict) else None
    pages = ours.get("generated") if isinstance(ours, dict) else None
    return pages if isinstance(pages, dict) else {}


def _effective_metadata(source: Path, metadata_files: list[Path]) -> dict:
    """Merged metadata mapping across layers (lowest first, document front matter winning)."""
    merged: dict = {}
    ordered = core.pandoc_metadata_order(list(metadata_files)) if metadata_files else []
    for path in ordered:
        data = core.metadata_file_yaml(path)
        for key, value in data.items():
            if key == "pdfmd-options":
                continue
            merged[key] = value
    if source.suffix.lower() in (".md", ".markdown", ".qmd"):
        try:
            front = core.front_matter_dict(source.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            front = {}
        for key, value in front.items():
            if key == "pdfmd-options":
                continue
            merged[key] = value
    return merged


def _part_label(part: Path) -> str:
    try:
        text = part.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return part.stem
    front = core.front_matter_dict(text)
    title = front.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    body = core.LEADING_FRONT_MATTER_RE.sub("", text, count=1)
    match = HEADING_RE.search(body)
    if match:
        return match.group(1).strip()
    return part.stem


CONTENTS_PAGES = ("index.md", "contents.md", "pdfmd-contents.md")      # then contents-2.md and so on


def needs_contents(source: Path, parts: list[Path]) -> bool:
    """Whether the archive opens with a page of contents of its own: another program shows Markdown, and one file."""
    return bool(parts) or source.suffix.lower() not in MARKDOWN


def contents_page(source: Path, parts: list[Path], base: Path, meta: dict, prefixed, entries: dict[str, bytes], passed_over: set[str], recorded: dict,
                  archived: dict[str, bytes]) -> tuple[str, bytes, bool]:
    """The page of contents: its name in the archive, its text, and whether that is made now (else it is the page as the person changed it). ``entries`` is what
    goes in so far, ``passed_over`` the names of files that stay out, which the page never takes: it would look like the file itself. ``recorded`` and
    ``archived`` tell of the page that an earlier archive had."""
    title = meta.get("title") if isinstance(meta.get("title"), str) and meta.get("title").strip() else source.stem
    if parts:
        targets = [(_part_label(part), Path(os.path.relpath(part, base)).as_posix()) for part in parts]
    else:
        targets = [(source.name, Path(os.path.relpath(source, base)).as_posix())]
    page = _toc_content(title, targets)
    lowered = {name.casefold() for name in (*entries, *passed_over)}
    for name in map(prefixed, CONTENTS_PAGES):
        lying = entries.get(name) if name in entries else archived.get(name) if name.casefold() not in lowered else None
        known = recorded.get(name)
        if lying is not None and isinstance(known, str):
            return (name, page, True) if hashlib.sha256(lying).hexdigest() == known else (name, lying, False)
        if name.casefold() not in lowered:
            return name, page, True
    index = 2
    while prefixed(f"contents-{index}.md").casefold() in lowered:
        index += 1
    return prefixed(f"contents-{index}.md"), page, True


def _toc_content(title: str, targets: list[tuple[str, str]]) -> bytes:
    lines = [f"# {title}", ""]
    for label, rel_path in targets:
        link = urllib.parse.quote(rel_path, safe="/")
        lines.append(f"- [{label}]({link})")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _disambiguate_used_name(name: str, used_names: set[str]) -> str:
    if name not in used_names:
        return name
    stem = Path(name).stem
    suffix = Path(name).suffix
    index = 2
    while True:
        candidate = f"{stem}-{index}{suffix}"
        if candidate not in used_names:
            return candidate
        index += 1


def _collect_external_used(
    source: Path,
    base: Path,
    metadata_files: list[Path],
    pandoc_options: list[str] | tuple[str, ...],
    archive_paths_by_resolved: dict[Path, str],
    *,
    skip_used=None,
    taken: dict[Path, bytes] | None = None,
) -> tuple[dict, dict[str, bytes], dict[str, dict]]:
    """Collect bibliography, csl and reference-doc entries, copying external files into `pdfmd/used/`."""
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

    # Collect (kind, raw_value, origin_dir) in priority order
    candidates: list[tuple[str, str, Path]] = []

    def add_values(kind: str, value, origin: Path) -> None:
        if isinstance(value, str) and value.strip():
            candidates.append((kind, value.strip(), origin))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str) and item.strip():
                    candidates.append((kind, item.strip(), origin))

    # CLI Pandoc options
    for flag, kind in (("--bibliography", "bibliography"), ("--csl", "csl"), ("--reference-doc", "referenceDoc")):
        for value in option_values(list(pandoc_options), flag):
            add_values(kind, value, Path.cwd())

    # Metadata files (strongest first for csl/referenceDoc; all for bibliography)
    for path in (core.metadata_files_by_priority(list(metadata_files)) if metadata_files else []):
        meta = core.metadata_file_yaml(path)
        add_values("bibliography", meta.get("bibliography"), path.parent)
        add_values("csl", meta.get("csl"), path.parent)
        add_values("referenceDoc", meta.get("reference-doc"), path.parent)
        opts = meta.get("pdfmd-options")
        if isinstance(opts, dict) and isinstance(opts.get("office"), dict):
            add_values("referenceDoc", opts["office"].get("reference-doc"), path.parent)

    # Document front matter (highest priority for csl/referenceDoc)
    front: dict = {}
    if source.suffix.lower() in (".md", ".markdown", ".qmd"):
        try:
            front = core.front_matter_dict(source.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            front = {}
    doc_candidates: list[tuple[str, str, Path]] = []
    for key, kind in (("bibliography", "bibliography"), ("csl", "csl"), ("reference-doc", "referenceDoc")):
        val = front.get(key)
        items = val if isinstance(val, list) else ([val] if isinstance(val, str) else [])
        for item in items:
            if isinstance(item, str) and item.strip():
                doc_candidates.append((kind, item.strip(), base))
    front_opts = front.get("pdfmd-options")
    if isinstance(front_opts, dict) and isinstance(front_opts.get("office"), dict):
        ref = front_opts["office"].get("reference-doc")
        if isinstance(ref, str) and ref.strip():
            doc_candidates.append(("referenceDoc", ref.strip(), base))
    # Prepend document front matter before metadata files so it wins for singular fields
    candidates = doc_candidates + candidates

    def resolve_path(kind: str, raw: str, origin: Path) -> Path | None:
        if raw.startswith(("http://", "https://", "data:", "mailto:")):
            return None
        path = Path(raw).expanduser()
        names = [path]
        if kind == "csl" and not path.suffix:
            names.append(Path(raw + ".csl").expanduser())
        search_dirs = [origin, base, cwd]
        if data_dir is not None:
            if kind == "csl":
                search_dirs.extend((data_dir / "csl", data_dir))
            elif kind == "referenceDoc":
                search_dirs.extend((data_dir / "templates", data_dir))
            else:
                search_dirs.append(data_dir)
        for cand in names:
            if cand.is_absolute():
                if cand.is_file():
                    return cand.resolve()
            else:
                for folder in search_dirs:
                    hit = folder / cand
                    if hit.is_file():
                        return hit.resolve()
        return None

    used_entries: dict[str, bytes] = {}
    used_meta: dict[str, dict] = {}
    used_names: set[str] = set()
    resolved_to_archive: dict[Path, str] = dict(archive_paths_by_resolved)
    bib_paths: list[str] = []
    csl_path: str | None = None
    ref_doc_path: str | None = None
    decided: set[str] = set()

    for kind, raw, origin in candidates:
        if kind in decided:
            continue
        hit = resolve_path(kind, raw, origin)
        if hit is None:
            continue
        if kind != "bibliography":
            decided.add(kind)           # a style that is not written here, as one that comes with its kit, gives no place to a weaker one
        if hit in resolved_to_archive:
            arc_path = resolved_to_archive[hit]
        else:
            if skip_used is not None and skip_used(hit):
                continue
            name = _disambiguate_used_name(hit.name, used_names)
            used_names.add(name)
            arc_path = f"pdfmd/used/{name}"
            used_entries[arc_path] = hit.read_bytes()
            if taken is not None:
                taken[hit] = used_entries[arc_path]
            used_meta[arc_path] = {"kind": kind, "name": hit.name}
            resolved_to_archive[hit] = arc_path
        if kind == "bibliography":
            if arc_path not in bib_paths:
                bib_paths.append(arc_path)
        elif kind == "csl":
            csl_path = arc_path
        else:
            ref_doc_path = arc_path

    pandoc_block: dict = {}
    if bib_paths:
        pandoc_block["bibliography"] = bib_paths[0] if len(bib_paths) == 1 else bib_paths
    if csl_path is not None:
        pandoc_block["csl"] = csl_path
    if ref_doc_path is not None:
        pandoc_block["referenceDoc"] = ref_doc_path
    return pandoc_block, used_entries, used_meta


def _collect_above(base: Path, source: Path, metadata_files: list[Path]) -> dict[str, bytes]:
    """Copy participating ancestor `.pdfmd/` layers and active global metadata into `pdfmd/above/`."""
    above_entries: dict[str, bytes] = {}
    base_resolved = base.resolve()
    try:
        layers = core.folder_walk(str(base_resolved))
    except OSError:
        layers = ()
    ancestors = [entry for entry in layers if entry[0].parent.resolve() != base_resolved]
    for index, (pdfmd_dir, cfg, meta_path) in enumerate(reversed(ancestors)):
        cfg_file = pdfmd_dir / "config.yaml"
        if cfg is not None and cfg_file.is_file():
            above_entries[f"pdfmd/above/{index}/config.yaml"] = cfg_file.read_bytes()
        if meta_path is not None and meta_path.is_file():
            above_entries[f"pdfmd/above/{index}/metadata.yaml"] = meta_path.read_bytes()

    local_files = [path for path in metadata_files if not core.is_global_metadata(path)]
    global_file = None
    try:
        global_file = core.deferred("pdfmd_metadata", "chosen_global_metadata")(source, local_files)
    except (ImportError, OSError, UnicodeDecodeError, RuntimeError, ValueError):
        try:
            global_file = core.deferred("pdfmd_metadata", "global_metadata_file")()
        except (ImportError, OSError, RuntimeError):
            global_file = None
    if global_file is not None and global_file.is_file():
        above_entries["pdfmd/above/global.yaml"] = global_file.read_bytes()
    return above_entries


def _collect_tex_packages(
    source: Path,
    parts: list[Path],
    base: Path,
    metadata_files: list[Path],
    no_auto: list[str] | None,
    pandoc_options: list[str] | tuple[str, ...],
    meta: dict,
) -> tuple[dict[str, bytes], list[str]]:
    """Copy requested personal TeX packages (and companions/graphics) into `pdfmd/tex/`."""
    enabled, named = pdfmd_attach.bundle_package_names(source, metadata_files)
    if not enabled:
        return {}, []

    preambles: list[Path] = []
    try:
        preambles = core.document_preambles(source, list(pandoc_options), no_auto, metadata_files)
    except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
        preambles = []

    deps: list[dict] = []
    seen_paths: set[Path] = set()

    def record_dep(dep: dict) -> None:
        resolved = dep["path"].resolve()
        if resolved in seen_paths or _is_relative_to(resolved, base):
            return
        seen_paths.add(resolved)
        deps.append(dep)

    if named:
        seeds: list[Path] = []
        for pkg in named:
            candidates = (pkg,) if Path(pkg).suffix else (pkg, f"{pkg}.sty", f"{pkg}.cls", f"{pkg}.tex")
            hit = next((found for found in (pdfmd_attach.find_in_tex_tree(c) for c in candidates) if found is not None), None)
            if hit is None:
                continue
            kind = {".sty": "package", ".cls": "class"}.get(hit.suffix.lower(), "input")
            try:
                raw = hit.read_bytes()
            except OSError:
                continue
            record_dep({
                "name": hit.name,
                "kind": kind,
                "path": hit,
                "version": None,
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
            seeds.append(hit)
        if seeds:
            for dep in pdfmd_attach.tex_tree_dependencies(seeds, [], base, include_local=False):
                record_dep(dep)
            for seed in seeds:
                try:
                    content = seed.read_text(encoding="utf-8-sig", errors="replace")
                except OSError:
                    continue
                for graphic in pdfmd_attach.graphics_named_in(content):
                    record_dep({
                        "name": graphic.name,
                        "kind": "graphic",
                        "path": graphic,
                        "version": None,
                        "sha256": hashlib.sha256(graphic.read_bytes()).hexdigest(),
                    })
    else:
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
        for dep in pdfmd_attach.tex_tree_dependencies(scan_sources, extra_texts, base, include_local=False):
            record_dep(dep)

    for comp in pdfmd_attach.package_companions(deps, base):
        record_dep(comp)

    entries: dict[str, bytes] = {}
    used_names: set[str] = set()
    package_names: list[str] = []
    for dep in deps:
        name = _disambiguate_used_name(dep["path"].name, used_names)
        used_names.add(name)
        entries[f"pdfmd/tex/{name}"] = dep["path"].read_bytes()
        if dep["kind"] in ("package", "class"):
            stem = Path(name).stem
            if stem not in package_names:
                package_names.append(stem)
    package_names.sort()
    return entries, package_names


def levels_up(files: list[Path], base: Path) -> int:
    """How many folders above ``base`` the one lies that holds all ``files`` too; 0: none of the two above does, or there are no files."""
    return next((count for count in (1, 2) if count <= len(base.parents) and all(_is_relative_to(item, base.parents[count - 1]) for item in files)), 0) if files else 0


def _find_sibling_files(
    source: Path,
    parts: list[Path],
    base: Path,
    output: Path,
    metadata_files: list[Path],
    no_auto: list[str] | None,
    pandoc_options: list[str] | tuple[str, ...],
) -> tuple[list[Path], int]:
    """Referenced files in sibling folders within `bundle_reach(base)` (at most 2 levels up)."""
    reach = pdfmd_attach.bundle_reach(base)
    if reach is None:
        return [], 0
    preambles: list[Path] = []
    try:
        preambles = core.document_preambles(source, list(pandoc_options), no_auto, metadata_files)
    except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
        preambles = []
    found, outside = pdfmd_attach.bundle_files(
        source,
        parts,
        preambles,
        "referenced",
        set(),
        output,
        [],
        base=base,
        reach=reach,
        metadata_files=metadata_files,
    )
    siblings: list[Path] = [path for path in found if not _is_relative_to(path, base)]
    # bundle_files excludes referenced images outside `base` (for PDF --attach-source).
    # For .mdz lifting, include referenced sibling images/files within `reach` too.
    if outside:
        from pdfmd_excerpts.discovery import private_paths
        private = private_paths([source, *parts], metadata_files)
        seen = {Path(os.path.abspath(p)) for p in siblings}
        for raw in outside:
            candidate = Path(os.path.abspath(raw))
            if candidate in seen or _is_relative_to(candidate, base) or not candidate.is_file():
                continue
            if _is_relative_to(candidate, reach) and pdfmd_attach.bundle_member_allowed(candidate, reach) and not private.contains(candidate):
                siblings.append(candidate)
                seen.add(candidate)
    if not siblings:
        return [], 0
    up = levels_up(siblings, base)
    if not up:
        return [], 0
    return siblings, up


def verify_archive(path: Path) -> None:
    """Read back and verify an `.mdz` archive before replacing the destination."""
    found = read(path, limits())
    if NAME not in found.files:
        raise MdzError("ERR_MANIFEST_INVALID", "written archive has no manifest.json")
    parsed = parse(read_file(found, NAME))
    first_file(found, parsed)
    with open_zip(path) as check:
        bad = check.testzip()
    if bad is not None:
        raise MdzError("ERR_ZIP_INVALID", f"read-back CRC check failed on {bad}")


def write_mdz(
    source: Path,
    output: Path,
    *,
    parts: list[Path] | None = None,
    metadata_files: list[Path] | None = None,
    no_auto: list[str] | None = None,
    pandoc_options: list[str] | tuple[str, ...] = (),
    skip_file=None,
    skip_sibling=None,
    skip_used=None,
    transform_entry=None,
    tex_entries_override: tuple[dict[str, bytes], list[str]] | None = None,
    kits_override: tuple[dict[str, bytes], dict[str, dict]] | None = None,
    skip_toc: bool = False,
    override_main_bytes: bytes | None = None,
    skip_parts_files: bool = False,
    taken: dict[Path, bytes] | None = None,
) -> Path:
    """Write the project containing ``source`` into ``output`` atomically and verify it. ``taken`` is filled with the bytes of each file as they were read,
    before a transformation. ``kits_override``: the files of the kits that go in and what the manifest says of them; else only those that an opened archive brought."""
    source = Path(os.path.abspath(source))
    if not source.is_file():
        raise UsageError(f"{source}: no such file")
    output = Path(os.path.abspath(output))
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

    meta = _effective_metadata(source, metadata_files)
    existing_manifest, archived_toc_bytes = _load_existing_manifest(base, output)
    existing_generated = _recorded_pages(existing_manifest)

    siblings, _up = _find_sibling_files(source, parts, base, output, metadata_files, no_auto, pandoc_options)
    if skip_sibling is not None and siblings:
        siblings = [sib for sib in siblings if not skip_sibling(sib)]
    up = levels_up(siblings, base)
    archive_root = base.parents[up - 1] if up else base
    root_prefix = base.relative_to(archive_root).as_posix() if up else ""
    skipped_part_paths = {Path(os.path.abspath(p)) for p in parts} if skip_parts_files and parts else set()

    def prefixed(rel: str) -> str:
        return f"{root_prefix}/{rel}" if root_prefix else rel

    # Pack project folder byte-for-byte (including hidden files, skipping junk & target archive).
    archive_entries: dict[str, tuple[bytes, tuple[int, int, int, int, int, int]]] = {}
    passed_over: set[str] = set()
    symlinks: dict[str, str] = {}
    archive_paths_by_resolved: dict[Path, str] = {}

    for folder_path, _folders, filenames in project_walk(base):
        for filename in filenames:
            if filename.casefold() in SKIP_NAMES or is_working_file(filename):
                continue
            if filename.lower().endswith(pdfmd_attach.BUNDLE_SKIP_SUFFIXES):
                continue
            full = folder_path / filename
            if _same_path(full, output):
                continue
            if skipped_part_paths and Path(os.path.abspath(full)) in skipped_part_paths:
                continue
            rel = Path(os.path.relpath(full, base)).as_posix()
            arc_path = prefixed(rel)
            if skip_file is not None and skip_file(rel, full):
                passed_over.add(arc_path)
                continue
            if arc_path == NAME:
                continue  # manifest.json is written fresh (merging unknown fields from existing)
            if full.is_symlink():
                link_target = link_target_of(full)
                try:
                    payload = full.read_bytes()
                    stat_info = full.stat()
                except OSError:
                    emit("warning", "mdz-dead-link", f"WARN  {core.display_path(full)}: symlink target {link_target!r} cannot be read; skipped",
                         file=sys.stderr, source=full)
                    continue
                archive_entries[arc_path] = (payload, _zip_time(stat_info.st_mtime))
                if taken is not None:
                    taken[full] = payload
                symlinks[arc_path] = link_target
                try:
                    archive_paths_by_resolved[full.resolve()] = arc_path
                except OSError:
                    pass
                continue
            try:
                payload = full.read_bytes()
                stat_info = full.stat()
            except OSError:
                continue
            archive_entries[arc_path] = (payload, _zip_time(stat_info.st_mtime))
            if taken is not None:
                taken[full] = payload
            try:
                archive_paths_by_resolved[full.resolve()] = arc_path
            except OSError:
                pass

    # Include ONLY referenced sibling files within bundle_reach.
    for sib in siblings:
        try:
            arc_path = sib.relative_to(archive_root).as_posix()
            payload = sib.read_bytes()
            stat_info = sib.stat()
        except (OSError, ValueError):
            continue
        if arc_path not in archive_entries:
            archive_entries[arc_path] = (payload, _zip_time(stat_info.st_mtime))
            if taken is not None:
                taken[sib] = payload
            try:
                archive_paths_by_resolved[sib.resolve()] = arc_path
            except OSError:
                pass

    main_rel = Path(os.path.relpath(source, base)).as_posix()
    main_arc = prefixed(main_rel)
    if override_main_bytes is not None and main_arc in archive_entries:
        archive_entries[main_arc] = (override_main_bytes, archive_entries[main_arc][1])
    needs_toc = not skip_toc and needs_contents(source, parts)
    generated: dict[str, str] = {}
    entry_point, contents = main_arc, None

    if needs_toc:
        chosen_arc, page, made = contents_page(source, parts, base, meta, prefixed, {arc: held[0] for arc, held in archive_entries.items()}, passed_over,
                                               existing_generated, archived_toc_bytes)
        archive_entries[chosen_arc] = (page, DEFAULT_ZIP_TIME if made else archive_entries.get(chosen_arc, (b"", DEFAULT_ZIP_TIME))[1])
        if made:
            generated[chosen_arc] = hashlib.sha256(page).hexdigest()
        entry_point = contents = chosen_arc

    # Sidecar: pdfmd/above/, pdfmd/used/, pdfmd/tex/, pdfmd/kits/
    above_entries = _collect_above(base, source, metadata_files)
    for arc_path, payload in above_entries.items():
        archive_entries[arc_path] = (payload, DEFAULT_ZIP_TIME)

    pandoc_block, used_entries, used_meta = _collect_external_used(
        source, base, metadata_files, pandoc_options, archive_paths_by_resolved,
        skip_used=skip_used, taken=taken,
    )
    for arc_path, payload in used_entries.items():
        archive_entries[arc_path] = (payload, DEFAULT_ZIP_TIME)

    if tex_entries_override is not None:
        tex_entries, bundled_packages = tex_entries_override
    else:
        tex_entries, bundled_packages = _collect_tex_packages(
            source, parts, base, metadata_files, no_auto, pandoc_options, meta,
        )
    for arc_path, payload in tex_entries.items():
        archive_entries[arc_path] = (payload, DEFAULT_ZIP_TIME)

    if kits_override is None:
        brought = [kit for kit in outside_kits(source, base, metadata_files, no_auto) if kit.brought] if os.environ.get(UNPACKED) else []
        kits_override = {name: raw for kit in brought for name, raw in kit.entries({}).items()}, {kit.name: kit.told() for kit in brought}
    kit_entries, packed_kits = kits_override
    for arc_path, payload in kit_entries.items():
        archive_entries[arc_path] = (payload, DEFAULT_ZIP_TIME)

    if transform_entry is not None:
        transformed: dict[str, tuple[bytes, tuple[int, int, int, int, int, int]]] = {}
        for arc_path, (payload, ztime) in archive_entries.items():
            updated = transform_entry(arc_path, payload)
            if updated is not None:
                transformed[arc_path] = (updated, ztime)
        archive_entries = transformed

    for arc_path, (payload, _when) in sorted(archive_entries.items()):
        if arc_path.lower().endswith(MARKDOWN) and not is_sidecar(arc_path):
            try:
                payload.decode("utf-8")
            except UnicodeDecodeError:
                emit("warning", "mdz-not-utf8", f"WARN  {core.display_path(output)}: {arc_path} is not UTF-8 text, which every Markdown file of an .mdz has to be. Other programs may show it wrongly: "
                     "save it as UTF-8", file=sys.stderr, source=output)

    # Other top-level document candidates in base
    excluded_docs = {main_arc}
    if needs_toc:
        excluded_docs.add(entry_point)
    other_docs = sorted(
        prefixed(entry.name)
        for entry in base.iterdir()
        if entry.is_file()
        and entry.suffix.lower() in DOC_SUFFIXES
        and prefixed(entry.name) not in excluded_docs
        and not entry.name.casefold() in SKIP_NAMES
        and not is_working_file(entry.name)
        and not entry.name.lower().endswith(pdfmd_attach.BUNDLE_SKIP_SUFFIXES)
        and not _same_path(entry, output)
    )

    fonts: list[str] = []
    for key in pdfmd_attach.FONT_KEYS:
        val = meta.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in fonts:
            fonts.append(val.strip())

    kits: list[str] = []
    try:
        active = core.active_kits(source, metadata_files, no_auto)
        kits = [item.kit.name for item in active if getattr(item, "kit", None) is not None]
    except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
        kits = []

    pdfmd_block: dict = {
        "layout": 1,
        "main": main_arc,
        "documents": other_docs,
        "generated": generated,
        "pdfmdVersion": core.PDFMD_VERSION,
    }
    if contents:
        pdfmd_block["contents"] = contents      # also when the person changed the page, which `generated` does not name then
    if fonts:
        pdfmd_block["fonts"] = fonts
    if bundled_packages:
        pdfmd_block["packages"] = bundled_packages
    if kits:
        pdfmd_block["kits"] = kits
    if packed_kits:
        pdfmd_block["packedKits"] = packed_kits
    if symlinks:
        pdfmd_block["symlinks"] = symlinks
    if used_meta:
        pdfmd_block["used"] = used_meta
    if root_prefix:
        pdfmd_block["rootPrefix"] = root_prefix

    updates: dict = {
        "spec": {"version": SPEC_VERSION},
        "mode": existing_manifest.get("mode", "document") if isinstance(existing_manifest, dict) and existing_manifest.get("mode") in ("document", "project") else "document",
        "entryPoint": entry_point,
        "producer": producer(),
        "pdfmd": pdfmd_block,
    }
    if isinstance(meta.get("title"), str) and meta["title"].strip():
        updates["title"] = meta["title"].strip()
    author_val = meta.get("author")
    if isinstance(author_val, str) and author_val.strip():
        updates["author"] = {"name": author_val.strip()}
    elif isinstance(author_val, dict) and isinstance(author_val.get("name"), str) and author_val["name"].strip():
        updates["author"] = {"name": author_val["name"].strip()}
    elif isinstance(author_val, list) and author_val:
        names = [item["name"].strip() if isinstance(item, dict) and isinstance(item.get("name"), str) else str(item).strip() for item in author_val]
        names = [n for n in names if n]
        if names:
            updates["author"] = {"name": ", ".join(names)}
    lang_val = meta.get("lang") or meta.get("language")
    if isinstance(lang_val, str) and lang_val.strip():
        updates["language"] = lang_val.strip()
    if isinstance(meta.get("description"), str) and meta["description"].strip():
        updates["description"] = meta["description"].strip()
    kw_val = meta.get("keywords")
    if isinstance(kw_val, list) and kw_val and all(isinstance(w, str) for w in kw_val):
        updates["keywords"] = list(kw_val)
    if pandoc_block:
        updates["pandoc"] = pandoc_block

    earlier = {key: value for key, value in existing_manifest.items() if key != "producer"} if isinstance(existing_manifest, dict) else {}
    if title_from_text(earlier):
        del earlier["title"]
    if "title" not in updates and not earlier.get("title") and main_arc.lower().endswith(MARKDOWN) and main_arc in archive_entries:
        if title := title_of(archive_entries[main_arc][0].decode("utf-8-sig", errors="replace"), main_arc):
            updates["title"] = pdfmd_block["title"] = title         # said twice, for `title_from_text()`

    if isinstance(existing_manifest, dict):
        manifest_data = merge_manifest(earlier, updates)
        cover = manifest_data.get("cover")
        if isinstance(cover, str) and cover.removeprefix("./") not in archive_entries:
            del manifest_data["cover"]          # its file does not go into this copy
        # Replace freshly computed collections inside pdfmd rather than keeping stale deleted entries.
        for key in ("generated", "contents", "symlinks", "documents", "used", "packages", "fonts", "kits", "packedKits", "rootPrefix", "title"):
            if key in pdfmd_block:
                manifest_data["pdfmd"][key] = pdfmd_block[key]
            else:
                manifest_data["pdfmd"].pop(key, None)
    else:
        manifest_data = updates

    manifest_bytes = dump(manifest_data)
    archive_entries[NAME] = (manifest_bytes, DEFAULT_ZIP_TIME)

    # Atomic write to sibling temp file + read-back verification + replace.
    output.parent.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=output.parent, prefix=".pdfmd-mdz-", suffix=".part", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            with zipfile.ZipFile(handle, "w") as zf:
                for arc_path, (payload, ztime) in sorted(archive_entries.items()):
                    info = zipfile.ZipInfo(arc_path, date_time=ztime)
                    info.compress_type = _compression_for(arc_path)
                    info.flag_bits |= 0x800 if any(ord(ch) > 127 for ch in arc_path) else 0
                    zf.writestr(info, payload)
        verify_archive(temporary)
        if output.exists():
            from pdfmd_base.xattr import copy_xattrs

            copy_xattrs(output, temporary)
        temporary.replace(output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    try:
        from .trust import record_saved

        record_saved(output)
    except OSError:
        pass
    return output


def write_command(args) -> int:
    """CLI handler for `pdfmd report.md -o report.mdz` and `pdfmd report.md --to mdz`."""
    paths = [Path(p) for p in args.path or []]
    if len(paths) > 1 or args.batch or args.report:
        raise UsageError("writing an .mdz takes one project document: pdfmd report.md -o report.mdz")
    if not paths:
        candidates = sorted(Path.cwd().glob("*.md"), key=lambda p: p.name.casefold())
        if len(candidates) != 1:
            raise UsageError("name the main document to pack: pdfmd report.md -o report.mdz")
        source = candidates[0]
    else:
        source = paths[0]
    if not source.is_file():
        emit("error", "mdz-write-error", f"ERROR  {core.display_path(source)}: no such file", file=sys.stderr, source=source)
        return 1
    out = args.out
    if out is None:
        out = source.with_suffix(SUFFIX)
    elif out.is_dir():
        out = out / (source.stem + SUFFIX)
    elif not out.suffix:
        out = out.with_suffix(SUFFIX)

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

    try:
        write_mdz(
            source,
            out,
            metadata_files=metadata_files,
            no_auto=no_auto,
            pandoc_options=list(getattr(args, "pandoc_options", None) or ()),
        )
    except (MdzError, OSError, UsageError) as error:
        emit("error", "mdz-write-error", f"ERROR  {core.display_path(out)}: could not write .mdz ({error})",
             file=sys.stderr, source=source)
        return 1
    emit("result", None, f"OK    {core.display_path(source)} > {core.display_path(out)}")
    return 0
