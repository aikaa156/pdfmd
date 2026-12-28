"""Project executable pins use the document permission and folder trust policy."""
from __future__ import annotations

import os
import re
import sys
from pathlib import PureWindowsPath

from pdfmd_base import core
from pdfmd_log import emit

from . import ISOLATED
from .limits import TOOL_PATHS, _first_report, granted, permission_advice, trusted_roots, trusted_source

# Tool locations and other options that accept a program or a Lua reader.
ENGINE_KEYS = ("pdf-engine", "engine")
COMMAND_KEYS = ("pager_command", "pager-command")   # a whole command, which `--view` starts
READER_KEYS = ("reader", "flavour", "flavor")


def has_directory(value: str) -> bool:
    path = os.path.expanduser(os.path.expandvars(value.strip()))
    return "/" in path or "\\" in path or bool(PureWindowsPath(path).drive) or path in (".", "..")


def names_another_program(tool: str, value: str) -> bool:
    """Whether a name without a folder is that of some other program, which a project may not start. The tool's own names count, with a version
    behind them (`pandoc-3.5`, `gs.exe`), and nothing else: Pandoc is another program under another name."""
    tools = core.load_package("pdfmd_engines.tools").FOUND_TOOLS
    names = next(programs for key, programs, *_ in tools.values() if key == tool)
    if tool == "chrome-path":
        browsers = core.load_package("pdfmd_direct.html").PATH_NAMES
        names = (*names, *browsers, *(name for group in browsers.values() for name in group))
    return not re.fullmatch(rf"(?:{'|'.join(map(re.escape, names))})(?:[-.@]?[0-9]+(?:\.[0-9]+)*)?(?:\.(?:exe|cmd|bat|com))?", value.strip(), re.I)


def reader_path(value) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r".+\.lua(?:[+-][a-z0-9_]+)*", value.strip(), re.I))


def project_pins(document, source, options):
    """Drop paths in a single option layer, keeping its bare names and other settings."""
    result = dict(options)
    removed, readers, others = [], [], set()
    isolated = ISOLATED.get()
    keys = core.load_package("pdfmd_engines.tools").TOOL_KEYS
    for key in COMMAND_KEYS:
        if key in result:
            result.pop(key)
            removed.append(key)
    for key in keys:
        value = result.get(key)
        if key in result and (isolated or isinstance(value, str) and value.strip() and (has_directory(value) or names_another_program(key, value))):
            if isinstance(value, str) and not has_directory(value):
                others.add(key)
            result.pop(key)
            removed.append(key)
    for key in ENGINE_KEYS:
        value = result.get(key)
        if value is None:
            continue
        words = value if isinstance(value, (list, tuple)) else str(value).split(",")
        kept = [word for word in words if not has_directory(str(word))]
        if len(kept) != len(words):
            removed.append(key)
            if kept:
                result[key] = kept
            else:
                result.pop(key)
    for key in READER_KEYS:
        if reader_path(result.get(key)):
            result.pop(key)
            readers.append(key)
    overrides = result.get("flavour-overrides")
    if isinstance(overrides, dict) and reader_path(overrides.get("reader")):
        result["flavour-overrides"] = {key: value for key, value in overrides.items() if key != "reader"}
        readers.append("flavour-overrides.reader")
    if not (removed or readers) or not isolated and (granted(TOOL_PATHS) or trusted_source(source, trusted_roots(document))):
        return options
    if readers and not isolated and granted(TOOL_PATHS, code_file=True):        # `holds` looks at the reader's bytes
        result.update({key.split(".")[0]: options[key.split(".")[0]] for key in readers})
        readers = []
    for key in (*removed, *readers):
        if _first_report(source, "tool-path", key):
            if isolated:
                message = f"{key} is ignored under the agent profile. Name tools on the command line, or use --profile off."
            else:
                reason = ("needs permission to select a Lua reader; ignored the Lua reader. "
                          if key in readers else "names another program than the tool; ignored the name. " if key in others
                          else "names a command to start; ignored it. " if key in COMMAND_KEYS
                          else "can name a tool only by name here; ignored the path. ")
                message = f"{key} {reason}" + permission_advice(document, source, TOOL_PATHS)
            emit("warning", "document-tool-path", f"WARN  {core.display_path(source)}: {message}",
                 file=sys.stderr, source=source)
    return result
