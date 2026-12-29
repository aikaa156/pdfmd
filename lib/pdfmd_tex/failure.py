"""Moved out of pdfmd.py in phase 2 of the split (SPLIT.md, `pdfmd_tex.failure`). pdfmd's own helpers, settings and
state are read as `core.X` when the code runs (`core` is pdfmd: lib/pdfmd_base), never imported."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from bisect import bisect_right
from pathlib import Path

from pdfmd_base import core, result_event
from pdfmd_log import CHATTER, emit


TEX_PROBE_DOCUMENT = "\\documentclass{article}\\usepackage{fontspec}\\begin{document}x\\end{document}\n"


TEX_PROBES: dict[str, tuple[str, str] | None] = {}


def probe_tex_cause(engine: str, timeout: int = 120) -> tuple[str, str] | None:
    """Pandoc reports a LuaTeX run that cannot start its font loader only as `Fatal error occurred, no output PDF file
    produced`; the cause (an unwritable cache, a corrupt font database) is in the engine's own console. Run a one-line page
    with the same engine, in the same environment, and read that. Asked once per engine in a run; None when it cannot tell."""
    if engine not in TEX_PROBES:
        TEX_PROBES[engine] = None
        executable = core.which(engine) if engine == "lualatex" else None
        if executable:
            with tempfile.TemporaryDirectory(prefix="pdfmd-texprobe-") as scratch:
                folder = Path(scratch)
                (folder / "probe.tex").write_text(TEX_PROBE_DOCUMENT, encoding="utf-8")
                try:
                    done = subprocess.run([executable, "-interaction=nonstopmode", "-halt-on-error", "probe.tex"], cwd=folder,
                                          capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                                          stdin=subprocess.DEVNULL)
                    text = done.stdout + done.stderr
                except (OSError, subprocess.TimeoutExpired):
                    text = ""
                log = folder / "probe.log"
                if log.is_file():
                    text += "\n" + log.read_text(encoding="utf-8", errors="replace")
            TEX_PROBES[engine] = core.tex_failure_cause(text)
    return TEX_PROBES[engine]


SHOWN_LOCATIONS: set[tuple[str, str]] = set()


LATEX_CONTEXT_RE = re.compile(r"(?m)^[ \t]*l\.(?P<line>\d+)[ \t]+(?P<context>.+)$")
TEMP_TYPST_RE = re.compile(r"(?:^|[/\\])toPdfViaTempFile[^:/\\]*\.typ$")
TYPST_BLOCK_RE = re.compile(
    r"(?m)^(?P<header>error:[ \t]+[^\n]+)\n"
    r"(?:(?P<note>[^\n]*)\n)?"
    r"(?P<indent>[ \t]*)┌─[ \t]+(?P<file>[^\n]+?):(?P<line>\d+):(?P<col>\d+)[ \t]*\n"
    r"(?P<body>(?:[ \t]*\d*[ \t]*│[^\n]*(?:\n|$))+)"
)
TYPST_TRACE_RE = re.compile(
    r"(?m)^(?P<indent>[ \t]*)(?P<prefix>while including [^\n]+? at )"
    r"(?P<file>[^\n]+?):(?P<line>\d+):(?P<col>\d+)[ \t]*\n"
    r"(?P<snippet_line>[ \t]*(?P<snippet>[^\n]+))$"
)


def source_words(text: str) -> tuple[str, list[int], list[int]]:
    """Put Markdown on one line and retain each original line's starting offset."""
    collapsed: list[str] = []
    starts: list[int] = []
    lines: list[int] = []
    size = 0
    for number, line in enumerate(text.splitlines(), 1):
        piece = re.sub(r"\s+", " ", line.strip())
        if piece:
            starts.append(size)
            lines.append(number)
            collapsed.append(piece)
            size += len(piece) + 1
    return " ".join(collapsed), starts, lines


def source_position(sources, context: str):
    """Locate the most specific TeX context across the original Markdown inputs."""
    context = re.sub(r"\s+", " ", context.strip())
    command = re.search(r"(\\[A-Za-z@]+)\s*$", context)
    candidates = (context, context[-30:], command.group(1) if command else "")
    indexed = [(path, *source_words(text)) for path, text in sources]
    for needle in dict.fromkeys(candidates):
        if len(needle) < 4:
            continue
        hits = {(path, lines[bisect_right(starts, match.start()) - 1])
                for path, haystack, starts, lines in indexed for match in re.finditer(re.escape(needle), haystack)}
        if hits:
            return hits.pop() if len(hits) == 1 else None
    return None


def source_line_for(text: str, context: str) -> int | None:
    """The original Markdown line corresponding to a unique LaTeX context."""
    found = source_position([(None, text)], context)
    return found[1] if found else None


def latex_error_place(label: str, stderr: str, *, sources=()) -> tuple[Path, int, str] | None:
    """The source file, its line and LaTeX's context, when that context is found at one place of the Markdown."""
    found = LATEX_CONTEXT_RE.search(stderr)
    if not found:
        return None
    originals = []
    for path in dict.fromkeys(sources or (Path(label),)):
        if path.suffix.lower() in core.MARKDOWN_LIKE_SUFFIXES:
            text = core.read_text_best_effort(path)
            if text:
                originals.append((path, text))
    context = found["context"].strip()
    location = source_position(originals, context)
    return None if location is None else (*location, context)


def latex_error_location(label: str, stderr: str, *, sources=()) -> str | None:
    """The same place in words, for the message."""
    place = latex_error_place(label, stderr, sources=sources)
    if place is None:
        return None
    path, number, context = place
    return f"near line {number} of {core.display_path(path)}: {context[:100]}"


def _typst_failing_line(body: str, target_line: str) -> tuple[str, str]:
    """Extract the failing line snippet and optional caret row from a Typst diagnostic body."""
    lines = body.splitlines()
    pattern = re.compile(rf"^[ \t]*{re.escape(target_line)}[ \t]*│(?: (?P<snippet>.*))?$")
    caret_pattern = re.compile(r"^[ \t]*│(?P<carets>[^\n]*)$")
    for index, line in enumerate(lines):
        match = pattern.match(line)
        if not match:
            continue
        snippet = match["snippet"] or ""
        carets = ""
        if index + 1 < len(lines):
            next_match = caret_pattern.match(lines[index + 1])
            if next_match and "^" in next_match["carets"]:
                carets = next_match["carets"]
        return snippet, carets
    return "", ""


def _resolve_real_typst_file(file_str: str, sources) -> Path | None:
    """Return the existing non-temporary file named by a Typst diagnostic header, if any."""
    if TEMP_TYPST_RE.search(file_str) or "tex2pdf." in file_str:
        return None
    raw = Path(file_str)
    candidates = [raw] if raw.is_absolute() else [Path.cwd() / raw, *(Path(source).parent / raw for source in sources)]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def typst_error_sources(sources, metadata_files=(), pandoc_options=(), cwd: Path | None = None) -> list[Path]:
    """Collect document, parts, Obsidian embedded notes, Pandoc includes and metadata files for Typst line lookup."""
    seen: set[str] = set()
    ordered: list[Path] = []

    def add(candidate: Path) -> None:
        try:
            if not candidate.is_file():
                return
            resolved = candidate.resolve()
        except (OSError, RuntimeError):
            return
        key = os.path.normcase(str(resolved))
        if key not in seen:
            seen.add(key)
            ordered.append(resolved)

    base_sources = [Path(item) for item in sources]
    meta_list = [Path(item) for item in metadata_files]
    for path in base_sources:
        add(path)
        if path.suffix.lower() in core.MARKDOWN_LIKE_SUFFIXES and path.is_file():
            text = core.read_text_best_effort(path)
            if "![[" in text:
                try:
                    from pdfmd_obsidian.notes import embedded_notes

                    _, read_notes = embedded_notes(text, path, meta_list, path.parent)
                except (OSError, ValueError, ImportError, RecursionError):
                    read_notes = ()
                for note in read_notes:
                    add(Path(note))

    if pandoc_options:
        from pdfmd_config.pandoc_defaults import defaults_value, option_values

        bases = [folder for folder in (cwd, base_sources[0].parent if base_sources else None, Path.cwd()) if folder is not None]
        include_values: list[str] = []
        for flag, short in (("include-in-header", "-H"), ("include-before-body", "-B"),
                            ("include-after-body", "-A"), ("template", None)):
            include_values.extend(option_values(list(pandoc_options), "--" + flag, short))
        if option_values(list(pandoc_options), "--defaults", "-d"):
            lookup_cwd = cwd or (base_sources[0].parent if base_sources else Path.cwd())
            for key in ("include-in-header", "include-before-body", "include-after-body", "template"):
                try:
                    val = defaults_value(key, list(pandoc_options), lookup_cwd)
                except (OSError, ValueError, subprocess.SubprocessError):
                    continue
                if isinstance(val, str):
                    include_values.append(val)
                elif isinstance(val, list):
                    include_values.extend(item for item in val if isinstance(item, str))
        for raw_name in include_values:
            raw_path = Path(raw_name)
            if raw_path.is_absolute():
                add(raw_path)
            else:
                for base in bases:
                    add(base / raw_path)

    for path in meta_list:
        add(path)
    return ordered


def typst_source_position(sources, snippet: str, carets: str = "") -> tuple[Path, int] | None:
    """Locate a Typst failing line across sources, returning None unless matched at exactly one place."""
    needle = snippet.strip()
    if not needle:
        return None
    collapsed = re.sub(r"\s+", " ", needle)
    indexed: list[tuple[Path, list[str]]] = []
    for raw in sources:
        path = Path(raw)
        if not path.is_file():
            continue
        text = core.read_text_best_effort(path)
        if text:
            indexed.append((path, text.splitlines()))

    hits = {
        (path, lineno)
        for path, lines in indexed
        for lineno, line in enumerate(lines, 1)
        if needle in line or (collapsed and collapsed in re.sub(r"\s+", " ", line.strip()))
    }
    if len(hits) == 1:
        return hits.pop()
    if len(hits) > 1:
        return None

    if carets and "^" in carets:
        caret_row = carets[1:] if carets.startswith(" ") else carets
        found = re.search(r"\^+", caret_row)
        if found:
            span = snippet[found.start():found.end()].strip()
            candidates = (f"#{span}", span) if found.start() > 0 and snippet[found.start() - 1] == "#" else (span,)
            for candidate in candidates:
                if len(candidate) < 4:
                    continue
                span_hits = {
                    (path, lineno)
                    for path, lines in indexed
                    for lineno, line in enumerate(lines, 1)
                    if candidate in line
                }
                if len(span_hits) == 1:
                    return span_hits.pop()
                if len(span_hits) > 1:
                    return None
    return None


def _rewrite_typst_block(match: re.Match, path: Path, number: int) -> str:
    target_line = match["line"]
    new_num = str(number)
    old_width = max(len(match["indent"]) - 1, len(target_line), 1)
    new_width = max(old_width, len(new_num))
    note = f"{match['note']}\n" if match["note"] is not None else ""
    header = f"{match['header']}\n{note}{' ' * (new_width + 1)}┌─ {core.display_path(path)}:{number}\n"
    line_re = re.compile(rf"^[ \t]*{re.escape(target_line)}[ \t]*│")
    other_num_re = re.compile(r"^[ \t]*\d+[ \t]*│")
    blank_gutter_re = re.compile(r"^[ \t]*│")
    rebuilt = [header]
    for line in match["body"].splitlines(keepends=True):
        if line_re.match(line):
            _, sep, rest = line.partition("│")
            rebuilt.append(f"{new_num:>{new_width}} {sep}{rest}")
        elif other_num_re.match(line) or blank_gutter_re.match(line):
            _, sep, rest = line.partition("│")
            rebuilt.append(f"{' ' * new_width} {sep}{rest}")
        else:
            rebuilt.append(line)
    return "".join(rebuilt)


def typst_error_place(label: str, stderr: str, *, sources=()) -> tuple[Path, int, str, str] | None:
    """The source file, line number, Typst line and snippet for the first Typst error block, if unambiguous."""
    match = TYPST_BLOCK_RE.search(stderr)
    if not match:
        return None
    candidate_paths = [Path(item) for item in (sources or (Path(label),))]
    snippet, carets = _typst_failing_line(match["body"], match["line"])
    real = _resolve_real_typst_file(match["file"], candidate_paths)
    if real is not None:
        return real, int(match["line"]), match["line"], snippet.strip()
    location = typst_source_position(candidate_paths, snippet, carets)
    if location is None:
        return None
    return location[0], location[1], match["line"], snippet.strip()


def rewrite_typst_error(text: str, label: str, *, sources=()) -> tuple[str, tuple[Path, int, str, str] | None]:
    """Replace temporary Typst filenames and line numbers with unique source locations."""
    candidate_paths = [Path(item) for item in (sources or (Path(label),))]
    first_place: tuple[Path, int, str, str] | None = None

    def replace_block(match: re.Match) -> str:
        nonlocal first_place
        snippet, carets = _typst_failing_line(match["body"], match["line"])
        real = _resolve_real_typst_file(match["file"], candidate_paths)
        if real is not None:
            if first_place is None:
                first_place = (real, int(match["line"]), match["line"], snippet.strip())
            return match.group(0)
        location = typst_source_position(candidate_paths, snippet, carets)
        if location is None:
            return match.group(0)
        if first_place is None:
            first_place = (location[0], location[1], match["line"], snippet.strip())
        return _rewrite_typst_block(match, location[0], location[1])

    def replace_trace(match: re.Match) -> str:
        if not (TEMP_TYPST_RE.search(match["file"]) or "tex2pdf." in match["file"]):
            return match.group(0)
        location = typst_source_position(candidate_paths, match["snippet"])
        if location is None:
            return match.group(0)
        return f"{match['indent']}{match['prefix']}{core.display_path(location[0])}:{location[1]}\n{match['snippet_line']}"

    rewritten = TYPST_BLOCK_RE.sub(replace_block, text)
    rewritten = TYPST_TRACE_RE.sub(replace_trace, rewritten)
    return rewritten, first_place


def report_engine_failure(label: str, engine: str, result: subprocess.CompletedProcess,
                          remaining: list[str], debug: bool, stopped: str | None = None, *, sources=()) -> None:
    """Print why one PDF-engine attempt failed -- always, not just under --verbose.

    Added 2026-09-17 alongside engine_failure_reason() (see its docstring):
    every engine failure now gets at least a one-line reason for free.
    --debug goes further and dumps the engine's full captured stderr right
    here, inline, for when that one-line reason is too compressed to
    actually diagnose from (several stacked LaTeX errors, or a Pandoc-level
    error with no leading '!'/'Error' line at all) -- the previous way to
    see this was rerunning by hand with --engine <name> --verbose, which
    means already suspecting which engine to force before you've seen why
    any of them failed.
    """
    result_event("engine_failed", engine, result.stderr)
    reason = core.engine_failure_reason(result.stderr)
    hint = f" ({reason})" if reason else ""
    if stopped:                     # engine-fallback stops the chain here (lib/pdfmd_chain)
        emit("warning", "tex-stopped", f"WARN  {label}: {engine} failed{hint}; {stopped}", file=sys.stderr)
    elif remaining:
        emit("warning", "tex-retry", f"WARN  {label}: {engine} failed{hint}; trying {remaining[0]}...", file=sys.stderr)
    else:
        emit("warning", "tex-exhausted", f"WARN  {label}: {engine} failed{hint}; no more engines to try. "
              f"Rerun with --engine {engine} --verbose (or --debug) for the full log.",
              file=sys.stderr)
    details = (result.stderr or "") + "\n" + (result.stdout or "")
    where = latex_error_location(label, details, sources=sources)
    path, number, _ = latex_error_place(label, details, sources=sources) or (None, None, None)
    if where and (label, where) not in SHOWN_LOCATIONS:       # the next LaTeX engine can fail in the same place
        SHOWN_LOCATIONS.add((label, where))
        tex_line = LATEX_CONTEXT_RE.search(details)["line"]
        emit("warning", "tex-error-location", f"      TeX line {tex_line}, {where}", file=sys.stderr,
             source=path, line=number)
    elif where is None and engine == "typst":
        typst_place = typst_error_place(label, details, sources=sources)
        if typst_place is not None:
            t_path, t_number, t_line, t_snippet = typst_place
            t_where = f"line {t_number} of {core.display_path(t_path)}: {t_snippet[:100]}"
            if (label, t_where) not in SHOWN_LOCATIONS:
                SHOWN_LOCATIONS.add((label, t_where))
                emit("warning", "typst-error-location", f"      Typst line {t_line}, {t_where}", file=sys.stderr,
                     source=t_path, line=t_number)
    known = core.tex_failure_cause(result.stderr)
    if known is None and engine == "lualatex" and "Fatal error occurred" in result.stderr:
        known = probe_tex_cause(engine)                                  # the cause is in the console, not in Pandoc's text
    if known and (label, known[0]) not in SHOWN_LOCATIONS:             # once per document, not once per engine
        SHOWN_LOCATIONS.add((label, known[0]))
        emit("warning", "tex-error-cause", f"      cause: {known[0]}; {known[1]}", file=sys.stderr)
    if (debug or CHATTER.get() == "debug") and result.stderr.strip():
        emit("debug", None, f"----- {label}: {engine} stderr (--debug) -----", file=sys.stderr)
        emit("debug", None, result.stderr.strip(), file=sys.stderr)
        emit("debug", None, "-" * 40, file=sys.stderr)


def tex_argument(path) -> str:
    """A path as it goes on a TeX engine's command line. The engine reads that line as TeX, where `~` is an active
    character: on Windows, a temporary folder under its short name (`C:\\Users\\RUNNER~1\\AppData\\Local\\Temp`, what
    the CI runner and any long user name give) made MiKTeX's LuaLaTeX look for no file at all (`texput.log`). The long
    name has no `~`; elsewhere the path is unchanged."""
    return str(Path(path).resolve()) if os.name == "nt" else str(path)


def tex_file_argument(path, folder=None) -> str:
    """The document as it goes on the command line of LuaLaTeX, XeLaTeX or pdfLaTeX, which read it as TeX (``tex_argument``):
    ``\\string~`` is the character `~` itself. latexmk and Tectonic take the plain path. On Windows the folders have their long
    names, and a `~` that is left is found only when `/` stands between them: in ``\\x\\string~y`` TeX would take ``\\x`` for a command.
    MiKTeX's LuaLaTeX turns the ``\\`` of ``\\string`` into `/` as well, so a file in ``folder``, where the engine runs, is named without its path."""
    name = tex_argument(path)
    if "~" not in name:
        return name
    if os.name == "nt":
        name = name.replace("\\", "/")
        if folder is not None and name.rpartition("/")[0] == tex_argument(folder).replace("\\", "/"):
            name = "./" + name.rpartition("/")[2]
    return name.replace("~", r"\string~")
