"""A kit that travels in a copy for sharing (docs/design/mdz.md, "A kit goes along").

The sender's side (`outside_kits`): which files of a chosen kit are its own published ones, the licences above it, and what to say of it. The reader's side: which of
the packed kits the reader has (`own_ones`; theirs is used, unless `mdz-kits` says "packed"), where the others are unpacked (`unpack_kits`), and the kit that
`find_kit` gets for a name or a path of the document (`packed_kit`, `packed_name`). Nothing here knows a kit by its name. Reads `core.active_kits` and
`core.display_path`."""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pdfmd_base import core
from pdfmd_kits.licences import above, beside
from pdfmd_log import emit

from . import checking
from .container import Archive, MdzError, read_file

FOLDER = "pdfmd/kits/"                      # in the archive: one folder for each kit
LICENCES = "pdfmd/licences/"                # the licence and notice files that lie above a kit or package where it comes from, in a folder with its name
UNPACKED = "PDFMD_MDZ_KITS"                 # where an opened archive's kits are, for this process and those it starts
RECORD = "packed.json"                      # there: what came, and whose is used
OPTION = "mdz-kits"
CHOICES = ("own", "packed")
NAMES_FILES = (".yaml", ".yml", ".kit")
TEXT_LIMIT = 4 << 20

asked: str | None = None                    # --mdz-kits of this run


# ---- the sender ---------------------------------------------------------------------------------------------------------------------------------------------

@dataclass
class PackedKit:
    name: str
    version: str
    mode: str
    root: Path                              # the kit's folder, or its package's when the kit lies in a folder of that
    files: dict[str, Path]                  # by their names from `root`
    licences: dict[str, Path]               # by their names, from the folders above
    brought: bool                           # it came in the archive that is open
    reference: str = ""                     # how the document names it, when that is a path
    aliases: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    filters: tuple[str, ...] = ()           # the code that the kit names
    dependencies: tuple[str, ...] = ()

    @property
    def folder(self) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "-", self.name).strip(".-") or "kit"

    @property
    def title(self) -> str:
        return f"{self.name} {self.version}".rstrip()

    def licence_names(self) -> list[str]:
        return sorted({*(name for name in beside(self.root) if name in self.files), *self.licences})

    def holds(self, path: Path) -> bool:
        return path.resolve().is_relative_to(self.root.resolve())

    def entries(self, taken: dict[Path, bytes]) -> dict[str, bytes]:
        """What goes into the archive; ``taken`` gets each file's bytes as they were read."""
        found = {}
        for start, files in ((f"{FOLDER}{self.folder}/", self.files), (f"{LICENCES}{self.folder}/", self.licences)):
            for name, path in files.items():
                found[start + name] = taken[path] = path.read_bytes()
        return found

    def told(self) -> dict:
        """What the manifest says of it."""
        said = {"version": self.version, "mode": self.mode, "reference": self.reference, "aliases": self.aliases}
        return {"folder": self.folder, **{key: value for key, value in said.items() if value}}


def _travels(name: str) -> bool:
    """Not what a repository or a program keeps for itself, nor what a program would start by itself."""
    from .route import runs_by_itself
    from .writer import SKIP_DIRS, SKIP_NAMES, is_working_file

    parts = name.split("/")
    hidden = any(part.startswith(".") and part not in (".kit", ".pdfmd") for part in parts)
    return not (hidden or parts[-1].casefold() in SKIP_NAMES or SKIP_DIRS.intersection(parts) or any(map(is_working_file, parts)) or runs_by_itself(name))


def _all_below(folder: Path) -> list[Path]:
    return [path for path in sorted(folder.rglob("*")) if path.is_file()]


def _named_below(root: Path, kit) -> set[Path]:
    """The files of a folder that no repository vouches for: those that the kit names, and those that they name. Anything may lie beside them."""
    import pdfmd_attach
    from pdfmd_yaml_support import safe_load_settings

    found: set[Path] = set()
    waiting = [kit.path, *(root / (kit.package + ending) for ending in (".sty", ".cls") if kit.package),
               *(folder / f"{kit.package}-pdfmd.yaml" for folder in core.package_places(root) if kit.package), *beside(root).values()]
    while waiting:
        path = waiting.pop()
        if path in found or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            continue
        found.add(path)
        suffix = path.suffix.casefold()
        if path.name == ".kit" or suffix in NAMES_FILES:
            try:
                values = [safe_load_settings(core.yaml, path.read_text(encoding="utf-8-sig"))]
            except (OSError, UnicodeDecodeError, core.yaml.YAMLError):
                continue
            while values:
                value = values.pop()
                if isinstance(value, (dict, list)):
                    values += value.values() if isinstance(value, dict) else value
                elif isinstance(value, str) and 0 < len(value) < 300 and "\n" not in value and "\0" not in value:
                    for folder in dict.fromkeys((path.parent, kit.folder, root, *kit.resources)):
                        named = folder / value
                        if named.is_dir() and named.resolve() != root.resolve() and named.resolve().is_relative_to(root.resolve()):
                            waiting += _all_below(named)
                        else:
                            waiting.append(named)
        elif suffix in (".sty", ".cls"):
            waiting += [dep["path"] for dep in pdfmd_attach.tex_tree_dependencies([path], [], root, include_local=True) if dep.get("local")]
            waiting += pdfmd_attach.graphics_named_in(path.read_text(encoding="utf-8-sig", errors="replace"), (root,))
    return found


def _few(names) -> str:
    names = sorted(names)
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def _files_of(item, root: Path, brought: bool) -> tuple[dict[str, Path], dict[str, Path], list[str]]:
    """(the files that go along, the licences above them, what to say): what a repository publishes, what pdfmd installed, else what the kit names."""
    from pdfmd_history.git import published
    from pdfmd_kits.install import RECORD as INSTALLED

    name, warnings = item.kit.name, []
    installed = root / INSTALLED
    licences: dict[str, Path] = {}
    if brought or installed.is_file():
        names = {path.relative_to(root).as_posix() for path in _all_below(root)}
        if installed.is_file():
            since = installed.stat().st_mtime + 2
            if edited := [file for file in names if (root / file).stat().st_mtime > since and _travels(file)]:
                warnings.append(f"The kit {name} was changed after it was installed, and goes in as it is now: {_few(edited)}")
    elif (found := published(root)) is not None and item.kit.path.resolve().relative_to(root.resolve()).as_posix() in found.files:
        names, licences = set(found.files), above(root.resolve(), found.top.resolve())
        if changed := [file for file in found.changed if file in names and (root / file).is_file()]:
            warnings.append(f"The kit {name} has changes that are not committed, and goes in with them: {_few(changed)}")
        if new := [file for file in found.untracked if _travels(file)]:
            warnings.append(f"The kit {name} has files that git does not track, and they stay out: {_few(new)}")
    else:
        names = {path.resolve().relative_to(root.resolve()).as_posix() for path in _named_below(root, item.kit)}
        warnings.append(f"The kit {name} lies in no repository, so only the files that it names go in")
    files: dict[str, Path] = {}
    for file in sorted(names):
        path = root / file
        if not path.is_file() or not _travels(file):
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            warnings.append(f"The kit {name}: {file} is a link to a file outside the kit and stays out")
            continue
        files[file] = path
    return files, licences, warnings


def _names_this_computer(paths: dict[str, Path]) -> list[str]:
    """Those files of text in which the person's home folder is written out."""
    home = str(Path.home())
    if len(Path(home).parts) < 3:
        return []                           # `/root`, which says nothing about anybody
    forms = {form.encode("utf-8") for form in (home, home.replace("\\", "/"), home.replace("\\", "\\\\"))}
    found = []
    for name, path in paths.items():
        if path.stat().st_size <= TEXT_LIMIT:
            raw = path.read_bytes()
            if any(form in raw for form in forms):
                found.append(name)
    return found


def outside_kits(source: Path, base: Path, metadata_files, no_auto, *, leave_out=lambda name: False) -> list[PackedKit]:
    """The kits chosen for the document that lie outside its folder ``base`` and are no part of the TeX distribution."""
    import pdfmd_attach

    try:
        active = core.active_kits(source, metadata_files, no_auto)
    except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
        return []
    came, found = _record(), []
    for item in active:
        root = item.package_folder if item.kit.folder.resolve().is_relative_to(item.package_folder.resolve()) else item.kit.folder
        real = root.resolve()
        if real.is_relative_to(base.resolve()) or any(real.is_relative_to(tree) for tree in pdfmd_attach.tex_distribution_roots()) or any(kit.root == root for kit in found):
            continue
        packed = _packed_root()
        brought = item.kit.name in came.get("kits", {})
        files, licences, warnings = _files_of(item, root, packed is not None and real.is_relative_to(packed))
        if brought:
            licences = {**beside(packed.parent / "licences" / came["kits"][item.kit.name]["folder"]), **licences}
        files = {name: path for name, path in files.items() if name in beside(root) or not leave_out(name)}
        if private := _names_this_computer({**files, **licences}):
            warnings.append(f"The kit {item.kit.name} has your home folder written in {_few(private)}")
        reference = item.selection.ref if item.selection.layer == "document" and core.deferred("pdfmd_kitset", "kit_path_like")(item.selection.ref) else ""
        mode, called = item.mode.name if item.mode else "", item.selection.mode
        given = (item.found.aliases or {}).get(mode)
        aliases = {mode: [called]} if called and called in (given if isinstance(given, list) else [given]) else {}         # a name of the sender's own that the document uses
        found.append(PackedKit(item.kit.name, item.kit.version, mode, root, files, licences, brought, reference, aliases, warnings,
                               tuple(path.name for path in item.kit.lua), tuple(item.kit.dependencies)))
    return found


def licences_of(package: Path) -> dict[str, Path]:
    """The licence files of a TeX package: those beside it, and those above it up to its repository's folder."""
    folder = package.resolve().parent
    top = next((place for place in (folder, *folder.parents) if (place / ".git").exists()), folder)
    return {**above(folder, top), **beside(folder)}


# ---- the reader ---------------------------------------------------------------------------------------------------------------------------------------------

def choice() -> str:
    """Whose kit is used when the reader has one of the same name."""
    from pdfmd_config.limits import user_option

    said = asked or user_option(OPTION) or CHOICES[0]
    if said not in CHOICES:
        emit("warning", "mdz-kits-invalid", f"WARN  {OPTION}: {said!r} is not one of {', '.join(CHOICES)}; {CHOICES[0]} is used", file=sys.stderr)
        return CHOICES[0]
    return said


def _manifest_of(found: Archive) -> dict:
    """What the manifest says of the packed kits, by folder; nothing of it is taken on trust."""
    from .manifest import NAME, parse

    try:
        said = parse(read_file(found, NAME)).data.get("pdfmd", {}).get("packedKits") if NAME in found.files else None
    except (MdzError, AttributeError):
        return {}
    return {entry["folder"]: entry for entry in said.values() if isinstance(entry, dict) and isinstance(entry.get("folder"), str)} if isinstance(said, dict) else {}


def _came(found: Archive) -> dict[str, tuple[str, str]]:
    """{folder in the archive: (the kit's name, its `.kit` file from there)}."""
    from pdfmd_yaml_support import safe_load_settings

    from .trust import visible

    kits: dict[str, tuple[str, str]] = {}
    for name in sorted(found.files, key=lambda name: (name.count("/"), name)):
        if not name.startswith(FOLDER) or not name.endswith(".kit"):
            continue
        folder, _, file = name[len(FOLDER):].partition("/")
        if folder in kits or file.count("/") > 1 or "/" in file and not file.startswith(("pdfmd/", ".pdfmd/")) or not file:
            continue
        try:
            called = str(safe_load_settings(core.yaml, read_file(found, name).decode("utf-8-sig"))["name"])
            if visible(called) == called:
                kits[folder] = (called, file)
        except (MdzError, UnicodeDecodeError, KeyError, TypeError, ValueError, RecursionError, core.yaml.YAMLError):
            continue
    return kits


def own_ones(found: Archive) -> dict[str, dict]:
    """The packed kits whose place the reader's own take, by folder: {"name", "root", "version", "same"}. They are neither asked about nor unpacked. None in the check of a
    copy, which is there to try what travels."""
    came = _came(found) if any(name.startswith(FOLDER) for name in found.files) else {}
    if not came or checking() is not None or choice() == "packed":
        return {}
    own = {}
    for folder, (name, file) in came.items():
        have = core.deferred("pdfmd_kitset", "installed_kit")(name)
        if have is None:
            continue
        root = have.path.parents[file.count("/")]
        start = f"{FOLDER}{folder}/"
        same = all((root / item[len(start):]).is_file() and (root / item[len(start):]).stat().st_size == info.file_size
                   and (root / item[len(start):]).read_bytes() == read_file(found, item) for item, info in found.files.items() if item.startswith(start))
        own[folder] = {"name": name, "version": _version(have), "same": same}
    return own


def _version(have) -> str:
    from pdfmd_kits import KitError, load_kit

    try:
        return load_kit(have.path, have.aliases, package_folder=have.package_folder).version
    except KitError:
        return ""


def belongs_to(name: str, folders) -> bool:
    return any(name.startswith((f"{FOLDER}{folder}/", f"{LICENCES}{folder}/")) for folder in folders)


def unpack_kits(found: Archive, scratch: Path) -> Path | None:
    """The packed kits that are used, in ``scratch/kits``, with a record of all that came; None when none did."""
    from .route import place
    from .trust import visible

    came = _came(found)
    if not came:
        return None
    own, said = own_ones(found), _manifest_of(found)
    top = scratch / "kits"
    top.mkdir(parents=True, exist_ok=True)
    for start, target in ((FOLDER, top), (LICENCES, scratch / "licences")):
        for name in found.files:
            if name.startswith(start) and not belongs_to(name, own):
                try:
                    path = place(target, name[len(start):])
                except (OSError, ValueError) as error:
                    emit("warning", "mdz-not-unpacked", f"WARN  {core.display_path(found.path)}: {name} stays in the archive: {error}", file=sys.stderr, source=found.path)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(read_file(found, name))
    record: dict = {"kits": {}, "references": {}}
    for folder, (name, _file) in came.items():
        entry = said.get(folder, {})
        aliases = entry.get("aliases")
        aliases = {str(mode): [str(word) for word in words] for mode, words in aliases.items() if isinstance(words, list)} if isinstance(aliases, dict) else {}
        version = visible(str(entry.get("version") or ""))[:40]
        record["kits"][name] = {"folder": folder, "version": version, "aliases": aliases, **({"own": own[folder]} if folder in own else {})}
        if isinstance(entry.get("reference"), str):
            record["references"][entry["reference"]] = name
    (top / RECORD).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return top


def enter(top: Path | None) -> None:
    """This process, and every run it starts, finds the kits of the opened archive there; None: it has none."""
    if top is not None and (top / RECORD).is_file():
        os.environ[UNPACKED] = str(top)
    else:
        os.environ.pop(UNPACKED, None)


def _packed_root() -> Path | None:
    told = os.environ.get(UNPACKED)
    return Path(told).resolve() if told else None


def _record() -> dict:
    top = _packed_root()
    try:
        return json.loads((top / RECORD).read_text(encoding="utf-8")) if top is not None else {}
    except (OSError, ValueError):
        return {}


def packed_name(reference: str) -> str | None:
    """The kit that the sender's document named by a path, which leads nowhere here."""
    return _record().get("references", {}).get(reference)


def packed_kit(reference: str):
    """`pdfmd_kits.Found` for a kit that came in the opened archive and takes no second place to the reader's own; None without one. That the reader's own is used and is
    another is said."""
    from pdfmd_kits import Found, normalise
    from pdfmd_kits.discovery import package_kit_files

    top, kits = _packed_root(), _record().get("kits", {})
    name = next((name for name in kits if normalise(name) == normalise(reference)), None)
    if name is None:
        return None
    entry = kits[name]
    if have := entry.get("own"):
        if not have["same"]:
            here, came = have["version"], entry["version"]
            which = f"version {here or 'unknown'}, and the .mdz brought {came or 'an unknown one'}" if here != came else "the .mdz brought another state of the same version"
            emit("note", "mdz-kit-own", f"NOTE  your own kit {name} is used ({which}), so pages may look different from the sender's. "
                 f"--mdz-kits packed, or `options: {{{OPTION}: packed}}` in your config, uses the one from the .mdz")
        return None
    folder = top / entry["folder"]
    files = package_kit_files(folder)
    return Found(files[0], "the .mdz", aliases=entry["aliases"], package_folder=folder) if files else None


def kit_of(path: Path) -> str | None:
    """The packed kit in whose folder ``path`` lies."""
    top = _packed_root()
    try:
        folder = path.resolve().relative_to(top).parts[0] if top is not None else None
    except ValueError:
        return None
    return next((name for name, entry in _record().get("kits", {}).items() if entry["folder"] == folder), None)


def in_short(names) -> list[str]:
    """Names of files in an archive for a sentence: those of a packed kit counted together."""
    plain, kits = [], {}
    for name in names:
        if name.startswith(FOLDER):
            folder = name[len(FOLDER):].partition("/")[0]
            kits[folder] = kits.get(folder, 0) + 1
        else:
            plain.append(name)
    return [*plain, *(f"{count} {'file' if count == 1 else 'files'} of the kit {folder}" for folder, count in sorted(kits.items()))]
