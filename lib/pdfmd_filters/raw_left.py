"""The warning about raw LaTeX that an HTML, slide or EPUB output leaves out (pdfmd_lua/raw_left.lua). Reads `core.LATEX_ENGINES`,
`core.display_path`, `core.read_text_best_effort` and `core.pdfmd_lua_missing`."""

from __future__ import annotations

import json
import re

from pdfmd_base import core

# A command, an environment or a raw attribute: without one Pandoc finds no raw LaTeX. A quick look that saves the filter's time.
MAY_BE_RAW_RE = re.compile(r"\\[A-Za-z]|\{=(?:la)?tex\}")
KEEPS_OR_NAMES_IT = frozenset({"latex", "beamer", "context", "typst", "docx", "odt", "opendocument", "json", "native", "gfm", "plain", "txt"})


def arguments(files, writer: str) -> list[str]:
    """The Pandoc arguments for a build of ``files`` by ``writer`` (a format or a PDF engine), after every other filter."""
    if writer in core.LATEX_ENGINES or writer in KEEPS_OR_NAMES_IT:
        return []
    if not any(MAY_BE_RAW_RE.search(core.read_text_best_effort(file)) for file in files):
        return []
    try:
        import pdfmd_lua
    except ImportError:
        core.pdfmd_lua_missing()
        return []
    path = pdfmd_lua.path("raw_left")
    if not path:
        return []
    places = [{"path": str(file.resolve()), "name": core.display_path(file)} for file in files]
    return ["-V", "pdfmd-raw-left=" + json.dumps(places), "--lua-filter", str(path)]
