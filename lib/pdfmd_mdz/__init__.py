"""`.mdz`: a whole project in one file, read (docs/design/mdz.md).

`container` checks and unpacks the ZIP, `manifest` reads `manifest.json` and finds the first file; neither knows pdfmd. `route` is the seam: `pdfmd x.mdz`,
`--list`, `--unpack` and `--check` for one, the settings, and what the manifest says as the lowest layer of metadata. It reads `core.DISPLAY_ALIAS`,
`core.FORMAT_EXTENSION`, `core.yaml`, `core.display_path` and `core.option_flag_number`. `holds` is what the Lua check asks; it loads nothing else.
`save` writes an unpacked folder back, `workspace` is the folder of an archive that Colophon has open."""

from __future__ import annotations

import os
from pathlib import Path

SUFFIX = ".mdz"
FOREIGN = "PDFMD_MDZ_FOREIGN"                       # the folder of an unpacked archive by somebody else, whether its code may run or not
HELD = "PDFMD_MDZ_HELD"                             # the folder of an unpacked archive whose code was not allowed, for this process and those it starts


def holds(path: Path) -> bool:
    """Whether a file of code came in an archive that the person has not trusted."""
    folder = os.environ.get(HELD)
    if not folder:
        return False
    try:
        return Path(folder) in (path.resolve(), *path.resolve().parents)
    except OSError:
        return True
