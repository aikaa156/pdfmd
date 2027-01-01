"""Which files of a project its documents and settings name as code, whatever the files are called (docs/design/mdz.md, "Opening a foreign file safely").

A Lua filter needs no `.lua`: `lua-filter: [notes.txt]` runs `notes.txt`. This reads every front matter and every YAML file for the keys that name one, at any
depth, and finds the files they mean. It is only there to ask about them: what it misses is held all the same (`pdfmd_mdz.holds`). Reads `core.yaml`."""

from __future__ import annotations

import posixpath
import re
import unicodedata
from typing import Callable, Iterable, Tuple

from pdfmd_base import core
from pdfmd_base.markdown import FRONT_MATTER_RE, METADATA_FENCE_RE
from pdfmd_yaml_support import safe_load_settings

FILTERS = ("lua-filter", "lua-filter-before-citeproc", "lua")      # the last in a `metadata:` group, a kit and a package's helper file
SETTINGS = ("yaml", "metadata", "defaults")                        # these name more files of settings, with any ending
YAML_SUFFIXES = (".yaml", ".yml", ".kit")
# YAML with none of these names no code; a backslash can write any letter in another way
WORTH_READING = re.compile(rb"lua|profile|yaml|metadata|defaults|\\")
FRONT = re.compile(rb"\A(?:\xef\xbb\xbf)?(?:[ \t\r\n]|\xc2\xa0)*---")
Names = Tuple[frozenset, frozenset]
NOTHING: Names = (frozenset(), frozenset())


def is_settings(name: str) -> bool:
    return name.casefold().endswith(YAML_SUFFIXES)


def front_and_body(name: str, text: str) -> tuple:
    """(what the front matter of a text says, the text below it); for a file of settings (what it says, "")."""
    settings = is_settings(name)
    found = (METADATA_FENCE_RE if settings else FRONT_MATTER_RE).match(text)
    if found is None and not settings:
        return None, text
    try:
        data = safe_load_settings(core.yaml, found.group("yaml") if found else text)
    except (ValueError, core.yaml.YAMLError):
        return None, text                           # Pandoc may read it in another way, so it counts as text
    return data, "" if settings else text[found.end():]


def names_in(name: str, raw: bytes, *, settings: bool) -> Names:
    """(what the file names as code, what it names as settings), as it writes them. ``settings``: it is YAML as a whole, not a text with front matter."""
    if not WORTH_READING.search(raw) or not (settings or FRONT.match(raw)):
        return NOTHING
    try:
        text = raw.decode("utf-8-sig")
        found = (METADATA_FENCE_RE if settings else FRONT_MATTER_RE).match(text)
        if found is None and not settings:
            return NOTHING
        data = safe_load_settings(core.yaml, found.group("yaml") if found else text)
    except (UnicodeDecodeError, ValueError, core.yaml.YAMLError):
        return NOTHING
    code: set[str] = set()
    more: set[str] = set()
    waiting = [(data, name.casefold().endswith(("office.yaml", "office.yml")))]
    seen = set()
    while waiting:
        value, office = waiting.pop()
        if not isinstance(value, (dict, list)) or (id(value), office) in seen:      # an alias may lead back to where it stands
            continue
        seen.add((id(value), office))
        if isinstance(value, list):
            waiting += [(item, office) for item in value]
            continue
        for key, held in value.items():
            word = str(key).rstrip("+=")
            if word in FILTERS or word == "office.profile" or office and word == "profile":
                into = code
            elif word in SETTINGS:
                into = more
            else:
                into = None
            if into is not None:
                into.update(str(item) for item in (held if isinstance(held, list) else [held]) if item is not None and not isinstance(item, (dict, list)))
            waiting.append((held, word == "office"))
    return frozenset(code), frozenset(more)


def _folded(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def named_code(files: Iterable[str], names_of: Callable[[str, bool], Names]) -> set[str]:
    """Those of ``files`` that one of them names as code. ``names_of(file, settings)`` is what `names_in` says of one."""
    by_path: dict[str, set[str]] = {}
    by_name: dict[str, set[str]] = {}
    waiting = []
    for name in files:
        by_path.setdefault(_folded(name), set()).add(name)
        by_name.setdefault(_folded(posixpath.basename(name)), set()).add(name)
        waiting.append((name, is_settings(name)))

    def meant(owner: str, text: str) -> set[str]:
        """The files that ``text`` can mean. A bare name may lie in a kit's folder, and a path that leads nowhere from here may start in another folder."""
        text = text.strip().replace("\\", "/")
        if not text:
            return set()
        there = by_path.get(_folded(posixpath.normpath(posixpath.join(posixpath.dirname(owner), text))), set())
        if there and "/" in text:
            return there
        return there | by_name.get(_folded(posixpath.basename(posixpath.normpath(text))), set())

    found: set[str] = set()
    done = set(waiting)
    while waiting:
        name, settings = waiting.pop()
        code, more = names_of(name, settings)
        for text in code:
            found |= meant(name, text)
        for text in more:
            new = {(other, True) for other in meant(name, text)} - done
            done |= new
            waiting += new
    return found
