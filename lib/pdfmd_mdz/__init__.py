"""`.mdz`: a whole project in one file, read (docs/design/mdz.md).

`container` checks and unpacks the ZIP, `manifest` reads `manifest.json` and finds the first file; neither knows pdfmd. `route` is the seam: `pdfmd x.mdz`,
`--list`, `--unpack` and `--check` for one, the settings, and what the manifest says as the lowest layer of metadata. It reads `core.DISPLAY_ALIAS`,
`core.FORMAT_EXTENSION`, `core.yaml`, `core.display_path` and `core.option_flag_number`. `holds`, `checking` and `really` are what the Lua check and the
search for trusted folders ask; they load nothing else.
`save` writes an unpacked folder back, `workspace` is the folder of an archive that Colophon has open."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

SUFFIX = ".mdz"
FOREIGN = "PDFMD_MDZ_FOREIGN"                       # where an archive by somebody else is unpacked, with what lies beside the project, whether its code may run or not
HELD = "PDFMD_MDZ_HELD"                             # the same for an archive whose code was not allowed, for this process and those it starts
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
    """Whether a file of code came in an archive that the person has not trusted."""
    folders = [folder for folder in (os.environ.get(HELD), (checking() or {}).get("real")) if folder]
    if not os.environ.get(HELD):
        return False
    try:
        return any(Path(folder) in (path.resolve(), *path.resolve().parents) for folder in folders) and not ran_before(path)
    except OSError:
        return True
