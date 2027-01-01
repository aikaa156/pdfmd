"""The licence and notice files that belong to a folder of a repository: those in the folders above it. A kit is often one folder of a repository whose licence lies at
the top, and what a notice says of a single file (a logo that is not free) is only said there."""

from __future__ import annotations

import re
from pathlib import Path

NAMED = re.compile(r"(?i)(?:un)?licen[cs]e|copying|copyright|notice|third[-_ ]?party")
FOLDERS = ("licenses", "licences")
PROGRAMS = frozenset({".py", ".js", ".mjs", ".ts", ".lua", ".sh", ".c", ".h", ".swift", ".cs", ".sty", ".cls", ".tex", ".kit"})


def is_licence(name: str) -> bool:
    """Whether a file of this name says what may be done with the others: LICENSE, COPYING.LESSER, NOTICE.md, THIRD_PARTY.md."""
    return NAMED.match(name) is not None and Path(name).suffix.casefold() not in PROGRAMS


def beside(folder: Path) -> dict[str, Path]:
    """Those directly in ``folder``, and all of its `LICENSES/`, by their names from there."""
    found: dict[str, Path] = {}
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return found
    for entry in entries:
        if entry.is_symlink():
            continue
        if entry.is_file() and is_licence(entry.name):
            found[entry.name] = entry
        elif entry.is_dir() and entry.name.casefold() in FOLDERS:
            found.update({f"{entry.name}/{path.name}": path for path in sorted(entry.iterdir()) if path.is_file() and not path.is_symlink()})
    return found


def above(folder: Path, top: Path) -> dict[str, Path]:
    """Those of the folders over ``folder`` up to ``top``, which holds it; of two with one name the nearer."""
    found: dict[str, Path] = {}
    while folder != top and top in folder.parents:
        folder = folder.parent
        for name, path in beside(folder).items():
            found.setdefault(name, path)
    return found
