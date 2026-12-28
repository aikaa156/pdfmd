"""MDZip specification v1.2.2 archive-creation glob filters (`create-filter-cases.json`).

Pure standard-library module with zero `pdfmd` core imports.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

DEFAULT_MDZIP_FILTERS: tuple[str, ...] = (
    "**/*.md",
    "**/*.markdown",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.gif",
    "**/*.webp",
    "**/*.svg",
    "**/*.avif",
)


def compile_glob(pattern: str) -> re.Pattern[str]:
    """Compile an MDZip glob pattern to an anchored regular expression.

    - ``**/`` matches zero or more directory prefixes (``(?:.*/)?``)
    - ``/**`` matches the directory or anything beneath it (``(?:/.*)?``)
    - standalone ``**`` matches any sequence including slashes (``.*``)
    - ``*`` matches any sequence excluding slashes (``[^/]*``)
    - ``?`` matches any single character excluding slashes (``[^/]``)
    """
    parts: list[str] = ["^"]
    index = 0
    length = len(pattern)
    while index < length:
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("/**", index) and (index + 3 == length or pattern[index + 3] == "/"):
            parts.append("(?:/.*)?")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    parts.append("$")
    return re.compile("".join(parts))


def match_filter(path: str, pattern: str) -> bool:
    """Return True if POSIX-relative ``path`` matches ``pattern``."""
    return compile_glob(pattern).match(path) is not None


def filter_paths(paths: Iterable[str], filters: Sequence[str]) -> tuple[list[str], list[str]]:
    """Partition ``paths`` into ``(included, excluded)`` preserving order."""
    compiled = [compile_glob(pattern) for pattern in filters]
    included: list[str] = []
    excluded: list[str] = []
    for path in paths:
        if any(regex.match(path) is not None for regex in compiled):
            included.append(path)
        else:
            excluded.append(path)
    return included, excluded
