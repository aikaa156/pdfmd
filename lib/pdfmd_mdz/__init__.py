"""`.mdz`: a whole project in one file, read (docs/design/mdz.md).

`container` checks and unpacks the ZIP, `manifest` reads `manifest.json` and finds the first file; neither knows pdfmd. `route` is the seam: `pdfmd x.mdz`,
`--list`, `--unpack` and `--check` for one, the settings, and what the manifest says as the lowest layer of metadata. It reads `core.DISPLAY_ALIAS`,
`core.FORMAT_EXTENSION`, `core.yaml`, `core.display_path` and `core.option_flag_number`. `holds`, `checking` and `really` are what the Lua check and the
search for trusted folders ask; they load nothing else. `named` finds what a document names as code.
`save` writes an unpacked folder back, `workspace` is the folder of an archive that Colophon has open."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

SUFFIX = ".mdz"
FOREIGN = "PDFMD_MDZ_FOREIGN"                       # where an archive by somebody else is unpacked, with what lies beside the project, whether its code may run or not
HELD = "PDFMD_MDZ_HELD"                             # the same for an archive whose code was not allowed, for this process and those it starts
ALLOWED = "allowed-code.json"                       # in the folder that FOREIGN names: which code the person allowed, by its bytes; without it, all of it
CHECKED = "PDFMD_MDZ_CHECKED"                       # set for the two builds of the check of a copy for sharing (`checking`)


def checking() -> dict | None:
    """What a build of the check of a copy may do, or None in any other run. The build of the copy: `ran`, the SHA-256 of each file of code that ran for the
    document just before, which alone may run, and `tools`, whether a document may name a tool by its path. The build it is compared with: `folder`, where the
    project is laid out, and `real`, where it lies. Neither is remembered: known-lua.txt is about the person's own builds."""
    told = os.environ.get(CHECKED)
    if not told:
        return None
    try:
        found = json.loads(told)
    except ValueError:
        found = None
    return found if isinstance(found, dict) else {}


def really(path: Path) -> Path:
    """The file or folder that a laid out one stands for in the check of a copy; any other path as it is."""
    found = checking() or {}
    if "folder" not in found:
        return path
    try:
        return (Path(found["real"]) / path.resolve().relative_to(found["folder"])).resolve()
    except (OSError, ValueError):
        return path


def ran_before(path: Path) -> bool:
    """In the build of a copy that is checked: whether this very code ran for the document."""
    ran = (checking() or {}).get("ran")
    try:
        return bool(ran) and hashlib.sha256(path.read_bytes()).hexdigest() in ran
    except OSError:
        return False


def holds(path: Path) -> bool:
    """Whether a file of code came in an archive and may not run: none of it was allowed, or this file was not among the code that the person was shown."""
    top = os.environ.get(HELD) or os.environ.get(FOREIGN)
    if not top:
        return False
    folders = [folder for folder in (top, (checking() or {}).get("real")) if folder]
    try:
        if not any(Path(folder) in (path.resolve(), *path.resolve().parents) for folder in folders) or ran_before(path):
            return False
        return bool(os.environ.get(HELD)) or not may_run(Path(top), path)
    except OSError:
        return True


def allow_only(folder: Path, digests, came=None) -> None:
    """Of the archive that is unpacked in ``folder`` only the code with these SHA-256 may run. ``came``: those of the archive's other files, when files of the
    person's own may lie there too: these may run."""
    (folder / ALLOWED).write_text(json.dumps({"allowed": sorted(digests), "came": None if came is None else sorted(set(came) - set(digests))}), encoding="utf-8")


def allowed_in(folder: Path) -> tuple[set, set | None] | None:
    """What `allow_only` wrote: (the allowed, what came in the archive besides), or None when nothing limits the code of ``folder``."""
    try:
        found = json.loads((folder / ALLOWED).read_text(encoding="utf-8"))
        return set(found["allowed"]), None if found["came"] is None else set(found["came"])
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        return set(), None                          # it cannot be read: nothing was allowed


def limited_folder() -> Path | None:
    """Where an archive is unpacked of which only the code that the person was shown may run; None in any other run."""
    top = os.environ.get(FOREIGN)
    return Path(top) if top and allowed_in(Path(top)) is not None else None


def asks_no_git(folder: Path) -> bool:
    """Whether ``folder`` came in an archive whose code is held or was allowed file by file. The settings of a repository name programs that git starts by itself,
    and there are more ways to bring one (a `.git` file, a bare repository, an included file) than a question could list."""
    return holds(folder) or (top := limited_folder()) is not None and top.resolve() in (folder.resolve(), *folder.resolve().parents)


VOUCHED: set[Path] = set()                          # files of code that the person's own settings name, wherever they lie (`vouch`)


def vouch(path: Path) -> None:
    if os.environ.get(HELD) or os.environ.get(FOREIGN):
        VOUCHED.add(path.resolve())


def strange(path: Path) -> bool:
    """Whether code lies outside the archive whose code is held or was allowed file by file, and is not the person's own either: what their settings name, what lies
    in their configuration, in the folders of their kits or in their TeX tree, and pdfmd's own filters. An archive could name any file of this computer, and the question shows only
    what came in the archive."""
    if not os.environ.get(HELD) and limited_folder() is None:
        return False
    from pdfmd_base import core

    path = path.resolve()
    if path in VOUCHED:
        return False
    inside = (os.environ.get(HELD), os.environ.get(FOREIGN), (checking() or {}).get("real"))
    packages = Path(__file__).resolve().parents[1]              # the folder of every Python package when pdfmd was installed with pip
    if path.is_relative_to(packages) and path.relative_to(packages).parts[0].startswith("pdfmd_"):
        return False
    own = (core.config_root(), *(place.folder for place in core.kit_locations(project=False)))
    return not (any(path.is_relative_to(Path(folder).resolve()) for folder in (*filter(None, inside), *own))
                or core.deferred("pdfmd_office.build", "in_user_tex_tree")(path))


def may_run(folder: Path, path: Path) -> bool:
    limited = allowed_in(folder)
    if limited is None or not path.is_file():
        return True
    allowed, came = limited
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest in allowed or came is not None and digest not in came
