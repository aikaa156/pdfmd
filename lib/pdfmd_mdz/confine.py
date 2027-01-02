"""A build of an `.mdz` by somebody else uses the files that came in it, and no other file of this computer (docs/design/mdz.md, "Security").

`CONFINED` says so, for this process and those it starts: `route` and `workspace` set it (`begin`) for an archive that was not saved here, unless
`--trust-embedded` vouches for it as a whole. What names a file from elsewhere is left out of the build, and the run says which:

- the values of front matter and settings, where pdfmd reads them (`clean`);
- pictures, raw HTML and LaTeX and the metadata that Pandoc sees: `pdfmd_lua/own_files.lua`, put first and last by `command()`, since a filter in between
  can read a file or make a picture out of a table cell;
- a style sheet, a drawing or a LaTeX file of the archive that itself names one (`reaching`);
- TeX can name a file in more ways than a text shows, so what came as LaTeX waits for the reader's word (`latex_waits`, `latex.py`): until then only commands that
  are known to read nothing go on, and TeX finds the pictures of the archive alone (`only_pictures`). An older TeX Live is told to read nothing else besides
  (`environment`); since 2026 it does not listen to that.

What the person's own settings name stays theirs to use. `_Places` is the same rule as the one in the filter: change both."""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import secrets
import shlex
import shutil
import sys
import tempfile
from html import unescape
from pathlib import Path
from urllib.parse import unquote

from pdfmd_base import LIVE_PROJECT, UsageError, core
from pdfmd_log import emit

from . import latex

CONFINED = "PDFMD_MDZ_CONFINED"                     # JSON: {"top": where the archive is unpacked with what lies beside it, "folder": its project}
SETTINGS = {"PLANTUML_SECURITY_PROFILE": "SANDBOX"}     # what other programs of a build are told; what was there before is kept in `CONFINED`
FILTER = "own_files"
VETTED = {".css": "page", ".svg": "page", ".html": "page", ".htm": "page", ".xhtml": "page", ".tex": "tex", ".ltx": "tex", ".sty": "tex", ".cls": "tex", ".def": "tex",
          ".rst": "text", ".org": "text", ".adoc": "text", ".typ": "typst"}
LARGEST = 32 << 20                                  # a file to vet that is larger counts as one that cannot be vetted
OWN_RULE = re.compile(r"^lua|(?<!resource)-path$")    # code and programs: `pdfmd_mdz.strange` and `limits.granted` say what may run
READ_AGAIN = ("csv_table.lua", "calc.lua", "md_macro.lua", "pagecite.lua", "metadata_append.lua")       # filters that read text which the document did not hold
PROSE = frozenset("title subtitle author name abstract description keywords subject date institute affiliation thanks caption note toc-title reference-section-title".split())
PROGRAM_KEYS = frozenset("margin papersize fontsize linestretch columns lang region linkcolor citecolor filecolor urlcolor toc-depth".split())     # templates put these into a program
OPTIONS_KEY = re.compile(r"classoption|fontenc|(?![a-z]+fontoptions)[a-z]+options", re.IGNORECASE)
LATEX_KEYS = ("header-includes", "include-before", "include-after", "latex", "preamble")
LISTING = """escapechar escapeinside escapebegin escapeend mathescape texcl moredelim delim deletedelim excludedelims literate inputpath style morecomment morestring comment string
    fancyvrb fvcmdparams morefvcmdparams everydisplay basicstyle keywordstyle commentstyle stringstyle identifierstyle numberstyle ndkeywordstyle tagstyle texcsstyle
    prebreak postbreak rulecolor fillcolor backgroundcolor frameshape lgrindef selectchartable moreselectchartable linerange rangeprefix rangesuffix hyperanchor hyperlink
    procnamestyle labelstyle commandchars codes defineactive formatcom"""                     # keys of a code block by which the code in it becomes LaTeX
FILE_OPTIONS = ("--css", "-c", "--include-in-header", "-H", "--include-before-body", "-B", "--include-after-body", "-A", "--template")

NAMES = r"(?:[\w:.-]*(?:src|srcset|href|poster|background|background-image|background-video|background-iframe)|data|code|codebase|archive|lowsrc)"
ATTRIBUTE = re.compile(rf"(?i)(?<![\w:.-])({NAMES})\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s\"'>][^\s>]*)")
TAG = re.compile(r"(?i)<([a-z][\w:-]*)((?:\"[^\"]*\"|'[^']*'|[^\"'>])*)>")
STYLE_URL = re.compile(r"(?i)(?:url|src|image|image-set)\(\s*(\"[^\"]*\"|'[^']*'|[^)\"']*)|@import\s*(\"[^\"]*\"|'[^']*')|[;\s]url\s*=\s*([^\"'>\s]+)")
ATTACHES = re.compile(r"(?i)\brel\s*=\s*[\"']?[^\"'>]*(?:attachment|&)")            # WeasyPrint puts the file into the PDF
ENTITY = re.compile(r"(?i)\b(?:SYSTEM|PUBLIC\s+(?:\"[^\"]*\"|'[^']*'))\s*(\"[^\"]*\"|'[^']*')")
READS = re.compile(r"\\(?:input|include|includegraphics|includesvg|includepdf|includestandalone|InputIfFileExists|IfFileExists|openin|import|subimport|verbatiminput"
                   r"|lstinputlisting|inputminted|addbibresource|bibliography|graphicspath|pgfimage|pgfplotstableread|csvreader)(?![a-zA-Z])\*?\s*(?:\[[^\]]*\]\s*)*"
                   r"(?:\{+([^{}]*)|[=\w\s]*([^\s{}]+))")
INCLUDES = re.compile(r"(?im)^\s*(?:\.\.\s+[\w-]+::|#\+INCLUDE:|:(?:file|url):|include::|image::)\s*\"?([^\s\"\[]+)")
CLIMBS = re.compile(r"[^\s{}\[\],\"'=|()]*\.\.[/\\][^\s{}\[\],\"'=|()]*")
ROOTED = re.compile(r"(?<![\w\\/.:)*}])(?:file:)?(/+[^\s{}\[\],\"'|()]+)")
DRIVE = re.compile(r"(?i)(?<![a-z])[a-z]:[\\/]+[^\s{}\[\],\"'|()]+")
_TOLD: set = set()
_LACKS: set = set()                                 # the files and settings of LaTeX that a document may count on and that were left out
_MACROS: set = set()                                # the macros that the settings of the archive define (`latex.own_macros`)
_VETTED: dict = {}


def begin(top: Path, folder: Path, foreign: bool, latex: bool = False) -> None:
    """Every build from here on is of the archive that is unpacked in ``top``, its project in ``folder``; one that is the person's own (not ``foreign``) is not held to it.
    ``latex``: the reader let its LaTeX run."""
    _TOLD.clear()
    _MACROS.clear()
    _LACKS.clear()
    told = json.loads(os.environ.pop(CONFINED, None) or "null")
    before = told["before"] if told else {name: os.environ.get(name) for name in SETTINGS}
    for name, value in (SETTINGS if foreign else before).items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    if foreign:
        os.environ[CONFINED] = json.dumps({"top": str(Path(top).resolve()), "folder": str(Path(folder).resolve()), "before": before, "latex": bool(latex), "token": secrets.token_hex(16)})


def confined() -> dict | None:
    told = os.environ.get(CONFINED)
    if not told or os.environ.get("PDFMD_MDZ_CHECKED"):         # a copy for sharing is compared with a build of the same bytes
        return None
    return json.loads(told)


def latex_waits() -> bool:
    """Whether the LaTeX of the archive waits for the reader's word."""
    return (told := confined()) is not None and told.get("latex") is not True


def _plain(path: str) -> str:
    """``path`` with forward slashes and no `.` or `..` in it, as far as its own text says."""
    path = path.replace("\\", "/")
    drive, rooted = (path[:2], path[2:]) if re.match(r"(?i)[a-z]:/", path) else ("", path)
    parts: list[str] = []
    for part in rooted.split("/"):
        if part == ".." and parts and parts[-1] != "..":
            parts.pop()
        elif part not in ("", ".") and not (part == ".." and rooted.startswith("/")):
            parts.append(part)
    return drive + ("/" if rooted.startswith("/") else "") + "/".join(parts)


def _installed_kits() -> list[Path]:
    """The folders of the kits of this run that are the person's own: in the folders of their kits or in their TeX tree, where no archive can put one."""
    chosen = sorted({item.kit.folder for items in list(core.ACTIVE_KITS.values()) for item in items if getattr(item, "kit", None) is not None})
    homes = [place.folder.resolve() for place in core.kit_locations(project=False)] if chosen else []
    return [folder for folder in chosen if any(folder.resolve().is_relative_to(home) for home in homes) or core.deferred("pdfmd_office.build", "in_user_tex_tree")(folder)]


class _Places:
    """Which paths a build of this archive may name."""

    def __init__(self, told: dict):
        from . import __file__ as here

        self.top, self.folder = _plain(told["top"]), _plain(told["folder"])
        temporary = tempfile.gettempdir()
        folders = [Path(told["top"]), core.cache_root(), *(place.folder for place in core.kit_locations(project=False)), *_installed_kits()]
        self.allowed = sorted({_plain(str(form)) for folder in folders for form in (folder, folder.resolve())})
        self.made = sorted({_plain(str(form)) + "/" + start for form in (Path(temporary), Path(temporary).resolve()) for start in ("pdfmd-",)})
        self.made.append(_plain(str(Path(here).resolve().parents[1])) + "/pdfmd_")
        try:
            self.roots = sorted({name.split()[0].casefold() for name in os.listdir("/") if name.split()})
        except OSError:
            self.roots = []

    def inside(self, path: str) -> bool:
        path = _plain(path)
        same = str.casefold if os.name == "nt" else str
        return any(same(path) == same(place) or same(path).startswith(same(place).rstrip("/") + "/") for place in self.allowed) \
            or any(same(path).startswith(same(start)) for start in self.made)

    def outside(self, value: str, sure: bool = False) -> bool:
        """Whether ``value`` names a file from elsewhere. ``sure``: it stands where only a file is named, so any path from the root does; any other text does when
        it begins with a folder that is there."""
        for form in _forms(value):
            scheme = re.match(r"(?i)file:(?://[^/\\]*(?=[/\\]|$))?", form)
            if scheme:
                form, certain = form[scheme.end():], True
            else:
                certain = sure
                if re.match(r"(?i)[a-z][a-z0-9+.-]+:", form):
                    continue
            form = form.replace("\\", "/")
            if re.match(r"~[\w.-]*/", form) or re.match(r"(?i)[a-z]:/", form) and not self.inside(form):
                return True
            if form.startswith("/"):
                if (certain or os.name == "nt" and re.match(r"//[^\s/]+/[^\s/]", form) or self._there(form)) and len(form) > 1 and not self.inside(form):
                    return True
            elif ".." in form and not (_plain(self.folder + "/" + form) + "/").startswith(self.top + "/"):
                return True
        return False

    def _there(self, path: str) -> bool:
        first = _plain(path).strip("/").split("/")[0].split()
        return bool(first) and first[0].casefold() in self.roots


def _forms(value: str):
    """The ways in which a program may read ``value`` as the name of a file."""
    value = re.sub(r"[\x00-\x1f]", "", value).strip()
    seen = set()
    for text in (value, unescape(value), unquote(unescape(value)), unquote(unquote(unescape(value)))):
        for form in (text, re.split(r"[?#]", text, maxsplit=1)[0]):
            if form and form not in seen:
                seen.add(form)
                yield form.strip()


def page_reaches(text: str, places: _Places) -> bool:
    """Whether HTML, a drawing or a style sheet loads a file from elsewhere. A link that only leads somewhere loads nothing."""
    decoded = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda found: chr(min(int(found[1], 16), 0x10FFFF) or 0xFFFD), text)
    decoded = re.sub(r"/\*.*?\*/", "", re.sub(r"\\([^\n])", r"\1", decoded), flags=re.S)
    kinds = "<!entity" in text.casefold()
    for form in {text, decoded, unescape(text), unescape(unescape(text))}:
        loads = TAG.sub(lambda tag: re.sub(r"(?i)(?<![\w:.-])(?:xlink:)?href\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", "", tag[0]) if tag[1].casefold() in ("a", "area") and not ATTACHES.search(tag[0]) else tag[0], form)
        for name, value in ATTRIBUTE.findall(loads):
            value = value.strip("\"'")
            pieces = [piece for piece in re.split(r"[\s,]+", value) if piece] if name.casefold().endswith("srcset") else [value]
            if any(places.outside(piece, True) for piece in pieces) or kinds and re.match(r"\s*&[\w.-]+;", value):
                return True
        if any(places.outside(value.strip("\"' \t\r\n"), True) for found in (*STYLE_URL.findall(loads), *((name,) for name in ENTITY.findall(loads))) for value in found if value):
            return True
        if any(places.outside(found, True) for found in re.findall(r"(?i)file:[\\/]+[^\s\"'<>)]*", loads)):
            return True
    return False


def tex_reaches(text: str, places: _Places, *, raw: bool = False) -> bool:
    """Whether LaTeX names a file from elsewhere. ``raw``: a piece of a document, in which a path that a macro makes counts as one; a package makes many."""
    text = re.sub(r"(?m)^[ \t]*%.*$", "", text)
    read = [braced or bare for braced, bare in READS.findall(text)]
    if raw and ("^^" in text or any("\\" in name.replace("\\jobname", "") for name in read)):
        return True
    return (any(places.outside(name, True) for name in read if "#" not in name and "\\" not in name)
            or any(places.outside(found) for found in (*CLIMBS.findall(text), *ROOTED.findall(text), *DRIVE.findall(text)))
            or re.search(r"(?<![\w\\])~/\w", text) is not None)


def text_reaches(text: str, places: _Places) -> bool:
    """Whether reStructuredText, Org or AsciiDoc includes a file from elsewhere: the reader does that before any filter sees the text."""
    return any(places.outside(name, True) for name in INCLUDES.findall(text))


def typst_reaches(text: str, places: _Places) -> bool:
    """Whether Typst names a file from elsewhere. Typst itself reads nothing above its root; Pandoc's reader does. There a path from the root is one of the project's."""
    return (any(places.outside(name) for name in re.findall(r"\"((?:[^\"\\]|\\.)*)\"", text))
            or re.search(r"\b(?:read|csv|json|yaml|toml|xml|cbor)\s*\(\s*(?![\s\"])|\b(?:read|csv|json|yaml|toml|xml|cbor)\s*\(\s*\"[^\"]*\"\s*\+", text) is not None)


def reaching(told: dict, places: _Places, *, documents: bool = False) -> dict[str, str]:
    """The files of the archive that themselves name a file from elsewhere: the plain path -> the name in it. They are left out like that file. ``documents``: with
    those of Typst, which matter only when Pandoc reads one as the document."""
    found: dict[str, str] = {}
    top = Path(told["top"])
    for base, folders, names in os.walk(top):
        folders[:] = [name for name in folders if name not in (".git", ".backups")]
        for name in names:
            kind = VETTED.get(os.path.splitext(name)[1].casefold())
            if kind is None or kind == "typst" and not documents:
                continue
            path = Path(base, name)
            try:
                state = path.stat()
                key = (str(path), state.st_mtime_ns, state.st_size)
                if key not in _VETTED:
                    text = None if state.st_size > LARGEST else path.read_bytes().decode("utf-8", errors="replace")
                    _VETTED[key] = text is None or {"page": page_reaches, "tex": tex_reaches, "text": text_reaches, "typst": typst_reaches}[kind](text, places)
                if _VETTED[key]:
                    found[_plain(str(path))] = name
            except OSError:
                continue
    return found


ADVICE = ("An archive by somebody else is built from its own files only; put the file into the archive, or unpack it (--unpack) and build there")


def tell(what: str, *, names: bool = False) -> None:
    """``names``: ``what`` is a file of the archive that names one from elsewhere."""
    shown = " ".join(what.split())
    shown = shown if len(shown) <= 120 else shown[:117] + "..."
    text = f"WARN  {shown}: left out, since it {'names a file that is' if names else 'is'} not in the .mdz. {ADVICE}"
    if first_said(text):
        emit("warning", "mdz-outside-file", text, file=sys.stderr)


def tell_latex(what: str, why: str, kind: str, language: str = "LaTeX") -> None:
    shown = " ".join(what.split())
    shown = shown if len(shown) <= 90 else shown[:87] + "..."
    text = (f"WARN  {kind} {shown}: left out until you allow it, because of {' '.join(why.split())} ({language} that came in the .mdz can read files of this computer). "
            "Read it first (--unpack), then add --trust-embedded")
    if first_said(text):
        emit("warning", "mdz-latex-held", text, file=sys.stderr, degraded="code-not-run")


def of_archive(path: Path) -> bool:
    """Whether ``path`` lies where the archive is unpacked."""
    return (told := confined()) is not None and (_plain(str(Path(path).resolve())) + "/").startswith(_plain(told["top"]) + "/")


def kit_lines(folder: Path, name: str, lines: list[str]) -> tuple[list[str], bool]:
    """The LaTeX lines of a kit that may be used, and whether its package waits with the rest: it came in the archive, and the reader has not allowed it."""
    if not latex_waits() or not of_archive(folder):
        return lines, False
    emit("warning", "mdz-latex-held", f"WARN  the LaTeX of the kit {name} is left out until you allow it, so tables and other parts may look different (LaTeX that came "
         "in the .mdz can read files of this computer). Read it first (--unpack), then add --trust-embedded", file=sys.stderr, degraded="code-not-run")
    _MACROS.update(latex.own_macros(lines))
    _LACKS.add(name)
    return [now for line in lines if (now := latex.checked(line, frozenset(_MACROS))[0]) is not None], True


def first_said(text: str) -> bool:
    """Several passes of one build meet the same file; the run names it once."""
    what = text.split(": left out")[0].removeprefix("WARN").split()
    what = " ".join(what[2:] if what[:2] in (["raw", "HTML"], ["raw", "LaTeX"]) else what)
    if what in _TOLD:
        return False
    _TOLD.add(what)
    return True


def clean(data, path: Path | None = None):
    """``data`` from a document or a settings file without the values that name a file from elsewhere. ``path``: the file it was read from, when that may be one of the person's own."""
    told = confined()
    if told is None or not isinstance(data, (dict, list)):
        return data
    if path is not None and not (_plain(str(Path(path).resolve())) + "/").startswith(_plain(told["top"]) + "/"):
        return data                             # before `_Places`, which reads the person's own settings
    places = _Places(told)
    reached = set(reaching(told, places).values())
    waits = told.get("latex") is not True
    if waits:
        _MACROS.update(latex.own_macros([text for text in latex.strings(data) if "\\" in text]))

    def known(value: str, key: str) -> str | object:
        """``value`` with no LaTeX but what is known to be harmless: a line of text without the rest, any other setting not at all."""
        if key.endswith("fallback") and key != "engine-fallback" and re.search(r"[^\w\s.,:;=+/-]", value):        # the template puts these fonts into a text of Lua
            tell_latex(value, re.search(r"[^\w\s.,:;=+/-]", value)[0], "the setting")
            return _GONE
        if key in PROGRAM_KEYS and re.search(r"[^\w\s.,:;%+/#-]", value):
            tell_latex(key, "what it says", "the setting")
            return _GONE
        if "/" in value and OPTIONS_KEY.fullmatch(key):                  # an option of a package or a class can name a file that it reads
            tell_latex(value, "/", "the setting")
            return _GONE
        if "\\" not in value and "^^" not in value or "\n" not in value and "{" not in value and _is_file(value, told):
            return value
        now, why = latex.checked(value, frozenset(_MACROS), value=key not in LATEX_KEYS)
        if now is not None:
            return now
        tell_latex(value, why, "the setting")
        _LACKS.update({value} if key in LATEX_KEYS else ())
        return latex.without(value, frozenset(_MACROS)) if key in PROSE else _GONE

    def bad(text: str) -> str:
        words = [text]
        if text.lstrip().startswith("-"):
            try:
                words = shlex.split(text)
            except ValueError:
                words = text.split()
            words = [piece for word in words for piece in (*word.split("="), word[2:] if re.match(r"-[a-zA-Z]", word) else "") if piece]
        if any(places.outside(piece) for word in words for piece in (word, *(word.split(os.pathsep) if os.pathsep in word else ()))):
            return "itself"
        if any(re.split(r"[\\/]", word)[-1] in reached for word in words):
            return "names"
        return "names" if "\\" in text and tex_reaches(text, places, raw=True) or re.search(r"<|url\(", text) and page_reaches(text, places) else ""

    def kept(value, name=""):
        if isinstance(value, dict):
            return {key: now for key, item in value.items() if (now := item if OWN_RULE.search(str(key)) else kept(item, str(key).rstrip("+="))) is not _GONE}
        if isinstance(value, list):
            left = [now for item in value if (now := kept(item, name)) is not _GONE]
            return left if left or not value else _GONE
        if isinstance(value, str) and (why := bad(value)):
            tell(value, names=why == "names")
            return _GONE
        return known(value, name) if waits and isinstance(value, str) else value

    found = kept(data)
    return type(data)() if found is _GONE else found


def leaves_out(name: str) -> bool:
    """Whether a build without Pandoc leaves out the file ``name``: it is from elsewhere, or names one that is."""
    told = confined()
    if told is None:
        return False
    places = _Places(told)
    names = re.split(r"[\\/]", name)[-1] in set(reaching(told, places).values())
    if not names and not places.outside(name, True):
        return False
    tell(name, names=names)
    return True


def native_text(text: str) -> str:
    """The Markdown that a renderer of pdfmd's own, md2pdf or Calibre reads, without the pictures and the HTML that name a file from elsewhere."""
    told = confined()
    if told is None:
        return text
    from pdfmd_check.lint import mask_code
    from pdfmd_native.resources import image_destinations

    places = _Places(told)
    held = set(reaching(told, places).values())
    visible, _ = mask_code(text)
    spans = [found.span() for pattern in (r"(?is)<style\b.*?(?:</style>|\Z)", TAG.pattern) for found in re.finditer(pattern, visible)
             if page_reaches(text[slice(*found.span())], places) or any(re.split(r"[\\/]", value.strip("\"'"))[-1] in held for _, value in ATTRIBUTE.findall(found[0]))]
    spans = [span for span in spans if not any(other != span and other[0] <= span[0] and span[1] <= other[1] for other in spans)]
    spans += [(start, end) for start, end in image_destinations(visible) if not any(first <= start < last for first, last in spans) and leaves_out(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text[start:end]))]
    for start, end in sorted(spans, reverse=True):
        if visible[start:start + 1] == "<":
            tell(text[start:end], names=True)
        text = text[:start] + text[end:]
        visible = visible[:start] + visible[end:]
    return text


def _is_file(value: str, told: dict) -> bool:
    """Whether a setting with a backslash in it is a file of the archive, as Windows writes its path."""
    try:
        return "\\" in value and (Path(told["folder"]) / value.replace("\\", "/")).is_file()
    except (OSError, ValueError):
        return False


_GONE = object()
_PRIVATE: list[Path] = []
_SEEN: dict[Path, Path] = {}


def _own_folder() -> Path:
    """This run's own folder for what TeX may name by its path."""
    if not _PRIVATE:
        _PRIVATE.append(Path(tempfile.mkdtemp(prefix="pdfmd-tex-")).resolve())
        atexit.register(shutil.rmtree, _PRIVATE[0], ignore_errors=True)
    return _PRIVATE[0]


def _seen(folder: Path) -> Path:
    """``folder`` by a path that TeX takes under this rule: it refuses every path with a name in it that begins with a dot, and the cache lies in `~/.cache`."""
    if not any(part.startswith(".") for part in folder.parts):
        return folder
    if folder not in _SEEN:
        link = _own_folder() / f"seen-{len(_SEEN)}"
        link.symlink_to(folder, target_is_directory=True)
        _SEEN[folder] = link
    return _SEEN[folder]


def engine_words(words: list[str]) -> list[str]:
    """The command of a TeX engine with its paths as `engine_environment`, asked before, lets the engine read them."""
    if confined() is None or not _SEEN:
        return words

    def now(word: str) -> str:
        option, equals, name = word.partition("=") if word.startswith("-") else ("", "", word)
        path = Path(name.replace(r"\string~", "~"))
        if not path.is_absolute():
            return word
        real = path.parent.resolve() / path.name
        for folder, link in sorted(_SEEN.items(), key=lambda item: -len(item[0].parts)):
            if real.is_relative_to(folder):
                place = link / real.relative_to(folder)
                return f"{option}{equals}{core.tex_argument(place)}" if equals else core.tex_file_argument(place)
        return word

    return [words[0], *map(now, words[1:])]


def _private(words: list[str]) -> tuple[Path, list[str]]:
    """The one folder that TeX may name by its path in this run, where Pandoc puts the pictures for it, and the option that says so to Pandoc: the folder that TeX writes
    to, which the command names already or not. The cache and the archive are to be found in it, for what pdfmd itself puts into LaTeX by its path."""
    from pdfmd_config.pandoc_defaults import option_values

    named = [found[1] for word in option_values(words, "--pdf-engine-opt") if (found := re.match(r"--?(?:output-directory|outdir)=(.+)", word))]
    if named and Path(named[-1]).is_dir():
        return _seen(Path(named[-1]).resolve()), []
    folder = Path(tempfile.mkdtemp(dir=_own_folder()))
    engine = option_values(words, "--pdf-engine")
    takes = engine and not named and Path(engine[-1]).stem.casefold() in ("lualatex", "xelatex", "pdflatex", "latexmk")
    return folder, [f"--pdf-engine-opt=-output-directory={folder}"] if takes else []


def _names(folder: Path) -> list[tuple[str, str]]:
    """Put the cache, the archive and the person's own kits into ``folder``, as links: the path of each and the one by which TeX may read it. Windows needs none; the TeX
    there reads any path."""
    found = []
    if os.name != "nt":
        kits = [(f"pdfmd-kit-{number}", place) for number, kit in enumerate(_installed_kits()) for place in dict.fromkeys((kit, kit.resolve()))]
        for name, place in (("pdfmd-cache", core.cache_root().resolve()), ("pdfmd-archive", Path(confined()["top"])), *kits):
            with contextlib.suppress(OSError):      # it is there
                (folder / name).symlink_to(place, target_is_directory=True)
            found.append((f"{place}/", f"{folder / name}/"))
    return found


def _own_words(command: list[str], top: str) -> list[str]:
    """What the person's own settings files and options say: a path there is theirs to name."""
    from pdfmd_config.pandoc_defaults import option_arguments

    words: set[str] = set()

    def collect(value):
        if isinstance(value, str):
            words.add(" ".join(value.split()))
        elif isinstance(value, (dict, list)):
            for item in value.values() if isinstance(value, dict) else value:
                collect(item)

    for option, value in option_arguments(command):
        if value and option == "--metadata-file":
            path = Path(value)
            if not (_plain(str(path.resolve())) + "/").startswith(top + "/"):
                collect(core.metadata_file_yaml(path))
        elif value and option in ("--metadata", "-M"):
            collect(re.split("[:=]", value, maxsplit=1)[-1])
    return sorted(word for word in words if "/" in word or "\\" in word)


def _for_program(words: list[str], writers: tuple, engines: tuple) -> bool:
    """Whether what this Pandoc command writes is read by one of ``engines``, a language of their own."""
    from pdfmd_config.pandoc_defaults import option_values

    writer = [*option_values(words, "--to"), *option_values(words, "-t"), *option_values(words, "--write"), *option_values(words, "-w")]
    engine = option_values(words, "--pdf-engine")
    return bool(writer) and re.split(r"[+-]", writer[-1])[0] in writers or bool(engine) and Path(engine[-1]).stem.casefold() in engines


def _uses_lualatex(words: list[str]) -> bool:
    """Whether ``words`` invokes LuaLaTeX: TeX Live 2025's luaotfload-multiscript.lua opens ScriptExtensions.txt by its
    kpse-resolved absolute path via io.open, which fails with nil under openin_any=p (and TeX Live 2026 made openin_any a no-op)."""
    from pdfmd_config.pandoc_defaults import option_values

    engine = option_values(words, "--pdf-engine")
    return bool(engine) and Path(engine[-1]).stem.casefold() == "lualatex"


def _for_tex(words: list[str]) -> bool:
    """Whether what this Pandoc command writes is read by TeX."""
    from pdfmd_config.pandoc_defaults import option_values

    writer = [*option_values(words, "--to"), *option_values(words, "-t"), *option_values(words, "--write"), *option_values(words, "-w")]
    if writer:
        return re.split(r"[+-]", writer[-1])[0] in ("latex", "beamer", "context", "pdf")
    made = [*option_values(words, "--output"), *option_values(words, "-o")]
    engine = option_values(words, "--pdf-engine")
    if made and Path(made[-1]).suffix.casefold() == ".pdf":
        return not engine or Path(engine[-1]).stem.casefold() in core.LATEX_ENGINES or Path(engine[-1]).stem.casefold() == "context"
    return bool(made) and Path(made[-1]).suffix.casefold() in (".tex", ".ltx", ".ctx")


# what a text may use of packages that the left-out LaTeX would have loaded, by the commands and environments that tell
OF_PACKAGES = {"multicol": "multicols", "tabularx": "tabularx", "multirow": "multirow", "makecell": "makecell thead", "wrapfig": "wrapfigure wraptable", "booktabs": "toprule midrule",
               "threeparttable": "threeparttable", "pdflscape": "landscape", "placeins": "FloatBarrier", "setspace": "spacing onehalfspacing doublespacing setstretch",
               "subcaption": "subfigure subtable subcaption subcaptionbox captionof", "cleveref": "cref Cref", "csquotes": "enquote", "changepage": "adjustwidth", "rotating": "sidewaystable sidewaysfigure"}


def _with_packages(standins: Path, words: list[str], folder: Path, here: Path) -> Path:
    """The stand-ins with a line for each well-known package that the documents among ``words`` use, since nothing of theirs loads it now."""
    text = ""
    for word in words:
        if not word.startswith("-") and Path(word).suffix.casefold() in latex.MARKDOWN and (here / word).is_file():
            text += (here / word).read_text(encoding="utf-8", errors="replace")
    used = {found[1] or found[2] for found in re.finditer(r"\\(?:begin|end)\s*\{(\w+)\*?\}|\\([A-Za-z]+)", text)}
    wanted = [package for package, names in OF_PACKAGES.items() if used & set(names.split())]
    if not wanted:
        return standins
    loads = "".join(f"\\IfFileExists{{{package}.sty}}{{\\usepackage{{{package}}}}}{{}}%\n" for package in wanted)
    made = Path(tempfile.mkdtemp(prefix="header-", dir=folder)) / standins.name
    made.write_text(f"\\ifdefined\\AddToHook\\AddToHook{{begindocument/before}}{{%\n{loads}}}\\else\n{loads}\\fi\n{standins.read_text(encoding='utf-8')}", encoding="utf-8")
    return made


def command(words: list, environment: dict, cwd: Path | str | None = None) -> tuple[list, dict]:
    """A Pandoc command and its environment in such a build; both as they are in any other. ``cwd``: where it runs."""
    told = confined()
    if told is None or Path(str(words[0])).stem.casefold() != "pandoc" and str(words[0]) != core.load_package("pdfmd_engines.tools").pinned_program("pandoc"):
        return words, environment
    from pdfmd_lua import path as filter_path

    places = _Places(told)
    waits = told.get("latex") is not True
    said = [str(word) for word in words]
    language = "" if not waits else "Typst" if _for_program(said, ("typst",), ("typst",)) else "groff" if _for_program(said, ("ms", "man"), ("groff", "pdfroff")) else "LaTeX" if _for_tex(said) else ""
    reached = reaching(told, places)
    private, output = _private([str(word) for word in words])
    names = _names(private)

    def header(name: str, template: bool = False) -> str | None:
        """A file that goes into the output as it is: left out when it names a file from elsewhere or is LaTeX that waits, else with the paths in it that TeX may read."""
        path = Path(cwd or ".") / name
        if _plain(str(path.resolve())) in reached:
            tell(path.name, names=True)
            return None
        if language and (_plain(str(path.resolve())) + "/").startswith(places.top + "/"):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                text = None
            if template or text is None or language == "groff":
                now, why = None, "its place"
            elif language == "Typst":
                now, why = (text, "") if latex.typst_known(text) else (None, "#")
            else:
                now, why = latex.checked(text, frozenset(_MACROS) | latex.own_macros([text]))
            if now is None:
                _LACKS.add(path.name)
                tell_latex(path.name, "being a template" if template else why, "the file", language)
                return None
            if now != text:
                copy = Path(tempfile.mkdtemp(prefix="header-", dir=private)) / path.name
                copy.write_text(now, encoding="utf-8")
                return str(copy)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return name
        changed = text
        for before, now in names:
            changed = changed.replace(before, now)
        if changed == text:
            return name
        copy = Path(tempfile.mkdtemp(prefix="header-", dir=private)) / path.name
        copy.write_text(changed, encoding="utf-8")
        return str(copy)

    kept, index = [words[0]], 1
    while index < len(words):
        word = str(words[index])
        name, equals, value = word.partition("=")
        if name in FILE_OPTIONS and (equals or index + 1 < len(words)):
            value = value if equals else str(words[index + 1])
            now = value if re.match(r"(?i)[a-z][a-z0-9+.-]+:", value) else header(value, name == "--template")
            if now is not None:
                kept += [f"{name}={now}"] if equals else [words[index], now]
            index += 1 if equals else 2
            continue
        if name == "pdfmd-header-files" and equals and str(words[index - 1]) in ("-V", "--variable"):
            payload = json.loads(value)
            files = [(file, now) for file in payload["files"] if (now := header(file)) is not None]
            payload["files"] = [now for _, now in files]
            if "approved" in payload:
                payload["approved"] = [now for file, now in files if file in payload["approved"]]
            kept.append(f"{name}={json.dumps(payload)}")
            index += 1
            continue
        if waits and not word.startswith("-") and os.path.splitext(word)[1].casefold() in (".tex", ".ltx", ".typ") and str(words[index - 1]) not in ("-o", "--output") \
                and (why := refused(Path(cwd or ".") / word)):
            raise UsageError(why)
        if not word.startswith("-") and os.path.splitext(word)[1].casefold() in VETTED and str(words[index - 1]) not in ("-o", "--output") \
                and _plain(str(Path(word).resolve())) in reaching(told, places, documents=True):
            raise UsageError(f"{core.display_path(Path(word))} names a file that is not in the .mdz. {ADVICE}")
        made = re.match(r"(?:--variable=)?(geometry|papersize|fontsize)[:=](.*)", word, re.DOTALL)        # pdfmd writes these out of the document's own settings
        if waits and made and (word.startswith("--") or str(words[index - 1]) in ("-V", "--variable")) and re.search(r"[^\w\s.,:;%+/#={}-]", made[2]):
            tell_latex(made[1], "what it says", "the setting")
            if not word.startswith("--"):
                kept.pop()
            index += 1
            continue
        # Pandoc hands the engine this folder as the one that it may read by its path: spelt as the paths are, where a link leads to it, as on a Mac
        word = re.sub(r"^(--pdf-engine-opt=--?(?:output-directory|outdir)=).+", lambda found: found[1] + private.as_posix(), str(words[index]), flags=re.DOTALL)
        kept.append(word if word != str(words[index]) else words[index])
        index += 1
    standins = filter_path("held_standins", ".tex")
    if language == "LaTeX" and _LACKS and standins is not None:
        end = len(kept) if "+RTS" not in kept else kept.index("+RTS")
        kept[end:end] = ["--include-in-header", str(_with_packages(standins, [str(word) for word in words[1:end]], private, Path(cwd or ".")))]
    own = _own_words([str(word) for word in words], places.top)
    rule = {"top": places.top, "folder": places.folder, "allowed": places.allowed, "made": places.made, "roots": places.roots, "windows": os.name == "nt",
            "live": LIVE_PROJECT.get() is not None, "held": sorted(set(reached.values())), "own": own}
    if names:
        openin = {} if _uses_lualatex(said) else {"openin_any": "p"}
        environment = {**environment, "TMPDIR": str(private), **openin, "TEXMFOUTPUT": str(private),
                       "PDFMD_MDZ_NAMES": "\n".join(f"{before}\t{now}" for before, now in names)}
    if waits:
        searches_nothing_else([str(word) for word in words], cwd)
        environment = only_pictures({**environment, "PDFMD_MDZ_LATEX": _latex_rule(told, own, _other_filters([str(word) for word in words]))}, cwd)
    checked, last = filter_path(FILTER), filter_path("own_files_tex")
    if checked is not None:
        end = len(kept) if "+RTS" not in kept else kept.index("+RTS")
        again = ["--lua-filter", str(checked)]
        if waits:
            first_look, note, after = (["--lua-filter", str(filter_path(f"held_tex_{name}"))] for name in ("first", "note", "after"))
        first = next((index for index in range(1, end) if re.match(r"(--(lua-filter|filter|citeproc|defaults)\b|-[LFCd])", str(kept[index]))), end)
        through = [*kept[:first], *(first_look if waits else ()), *again]
        for index in range(first, end):
            reads = kept[index] in ("--citeproc", "-C") or index + 1 < end and str(kept[index]) in ("--lua-filter", "-L") and Path(str(kept[index + 1])).name in READ_AGAIN
            if reads and waits:
                through += note
            through.append(kept[index])
            if kept[index] in ("--citeproc", "-C") or str(kept[index - 1]) in ("--lua-filter", "-L") and Path(str(kept[index])).name in READ_AGAIN:
                through += [*(after if waits else ()), *again]
        kept = [*through, *again, *(["--lua-filter", str(last)] if last is not None else ()), *output, *kept[end:]]
    return kept, {**environment, "PDFMD_MDZ_FILES": json.dumps(rule)}


def _latex_rule(told: dict, own: list[str], draws: bool) -> str:
    """The file that tells the filter `held_tex.lua` what is known, and what the person's own settings say."""
    lines = {"known": latex.KNOWN, "blocks": latex.KNOWN_BLOCKS, "packages": latex.PACKAGES, "boxes": latex.BOXES, "renewed": latex.RENEWED, "keys": latex.PICTURE_KEYS, "pictures": latex.PICTURES,
             "code": latex.CODE, "listing": LISTING.split(), "own": _MACROS, "formula": latex.COMMANDS | latex.UNITS, **({"draws": ["yes"]} if draws else {})}
    path = _own_folder() / "latex.txt"
    core.write_text_lf(path, "".join(f"{key}\t{' '.join(sorted(words))}\n" for key, words in lines.items()) + f"token\t{told['token']}\n"
                    + "".join(f"mine\t{' '.join(value.split())}\n" for value in own))
    return str(path)


def _other_filters(words: list[str]) -> bool:
    """Whether a filter runs that is not pdfmd's: the person's own may make a picture of a code block."""
    from pdfmd_config.pandoc_defaults import option_arguments

    packages = Path(__file__).resolve().parents[1]
    return any(option in ("--filter", "-F", "--defaults", "-d") or option in ("--lua-filter", "-L") and value and not Path(value).resolve().is_relative_to(packages)
               for option, value in option_arguments(words))


def _takes_folder() -> bool:
    """Whether the TeX here looks into another folder in place of the one that it works in, when it is told to: TeX Live does, MiKTeX does not."""
    global _KPATHSEA
    if _KPATHSEA is None:
        import subprocess

        try:
            said = subprocess.run(["kpsewhich", "-var-value=TEXMFDOTDIR"], env={**os.environ, "TEXMFDOTDIR": "pdfmd-asks"}, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60).stdout
        except (OSError, subprocess.SubprocessError):
            said = ""
        _KPATHSEA = said.strip() == "pdfmd-asks"
    return _KPATHSEA


_KPATHSEA: bool | None = None


def searches_nothing_else(words: list[str], cwd: Path | str | None) -> None:
    """Tectonic and MiKTeX take every file of LaTeX that lies in the folder they work in, by names that no text says: with one there, they do not run."""
    from pdfmd_config.pandoc_defaults import option_values

    engine = Path((option_values(words, "--pdf-engine") or [words[0] if Path(words[0]).stem.casefold() in core.LATEX_ENGINES else "lualatex"])[-1]).stem.casefold()
    if not _for_tex(words) and Path(words[0]).stem.casefold() == "pandoc" or engine != "tectonic" and (_takes_folder() or not core.which(engine)):
        return
    folder = Path(cwd or ".")
    found = sorted(path.name for path in folder.iterdir() if path.suffix.casefold() in (*latex.CODE, ".lua")) if folder.is_dir() else []
    if found and (_plain(str(folder.resolve())) + "/").startswith(_plain(confined()["top"]) + "/"):
        raise UsageError(f"{engine} would use {', '.join(found[:3])} out of the .mdz by itself, and LaTeX from somebody else can read files of this computer. "
                         "Read it first (--unpack), then add --trust-embedded, or use another engine (-e typst)")


def only_pictures(environment: dict, cwd: Path | str | None = None) -> dict:
    """``environment`` for TeX while the archive's LaTeX waits: in place of the folder that it works in, and of every other folder of the archive, TeX looks into one
    that holds their pictures only. Else an `article.cls` or a `luaotfload-main.lua` of the archive would run, though nothing names it."""
    top = _plain(confined()["top"])
    shown: dict[str, str] = {}

    def view(folder: Path) -> str:
        key = str(folder)
        if key not in shown:
            made = Path(tempfile.mkdtemp(prefix="pictures-", dir=_own_folder()))
            shown[key] = str(made)
            for base, folders, names in os.walk(folder):
                folders[:] = [name for name in folders if not name.startswith(".") and name not in ("node_modules", "__pycache__")]
                wanted = [name for name in names if latex.picture(name)]
                if wanted:
                    place = made / Path(base).relative_to(folder)
                    place.mkdir(parents=True, exist_ok=True)
                    for name in wanted:
                        _place_link(Path(base, name), place / name)
        return shown[key]

    def of_archive(folder: Path) -> bool:
        return (_plain(str(folder.resolve())) + "/").startswith(top + "/")

    here = Path(cwd or ".").resolve()
    made = {**environment, "TEXMFDOTDIR": view(here) if of_archive(here) else str(here)}
    for name, value in environment.items():
        if re.match(r"(TEX|LUA|BIB|BST|TFM|MF|MP|CLUA|TTF|OPENTYPE|T1)(INPUTS|FONTS)(_\w+)?$", name) and value:
            parts = []
            for part in value.split(os.pathsep):
                folder = here / part.rstrip("/") if part not in ("", ".") and not part.startswith("$") else None
                if part == "." or folder is not None and of_archive(folder):
                    part = view(here if part == "." else folder) if name.startswith("TEX") and (part != "." or of_archive(here)) else None
                if part is not None and part not in parts:
                    parts.append(part)
            made[name] = os.pathsep.join(parts) if any(parts) or "" in parts else ""
    return made


def _place_link(file: Path, place: Path) -> None:
    try:
        place.symlink_to(file.resolve())
    except OSError:                                 # Windows gives links to developers only
        try:
            os.link(file, place)
        except OSError:
            with contextlib.suppress(OSError):
                shutil.copyfile(file, place)


def engine_environment(environment: dict | None, output: Path, text: Path | None = None, cwd: Path | None = None, engine: str | None = None) -> dict | None:
    """The environment of a TeX engine that pdfmd starts itself, on ``text``, in ``cwd``: in such a build it reads what it finds by name, and by its path only what
    lies in one folder of this run. What a text that pdfmd made names by a path is named by its place there."""
    told = confined()
    if told is not None and told.get("latex") is not True:
        environment = only_pictures(dict(os.environ) if environment is None else environment, cwd or (text.parent if text is not None else None))
    if told is None or os.name == "nt":
        return environment
    folder = _seen(Path(output).resolve())
    if text is not None and (_plain(str(Path(text).resolve())) + "/").startswith(_plain(told["top"]) + "/"):
        folder = _seen(Path(told["top"]))
    elif text is not None:
        common = Path(os.path.commonpath([str(Path(output).resolve()), str(Path(text).resolve().parent)]))
        folder = _seen(common) if _Places(told).inside(str(common)) else folder
        before = text.read_text(encoding="utf-8")
        now = CLIMBS.sub(lambda found: found[0] if "\\" in found[0] or found[0].startswith("/") else _plain(f"{Path(cwd or '.').resolve()}/{found[0]}"), before)
        for path, name in _names(folder):           # also where a run before this one, maybe of another process, has named it by its own folder
            now = re.sub(rf"/[^\n{{}}\"]*?/{Path(name).name}/", lambda _, name=name: name, now.replace(path, name))
        if now != before:
            text.write_text(now, encoding="utf-8")
    openin = {} if engine and Path(engine).stem.casefold() == "lualatex" else {"openin_any": "p"}
    return {**(os.environ if environment is None else environment), **openin, "TEXMFOUTPUT": str(folder)}


def refused(path: Path) -> str:
    """Why ``path``, a LaTeX document, is not built, "" when it may be: it came in the archive and waits for the reader's word, or names a file from elsewhere."""
    told = confined()
    if told is None:
        return ""
    plain = _plain(str(Path(path).resolve()))
    if told.get("latex") is not True and (plain + "/").startswith(_plain(told["top"]) + "/"):
        language = "Typst" if path.suffix.casefold() == ".typ" else "LaTeX"
        return (f"{path.name} is a {language} document that came in the .mdz. {language} can read files of this computer and put them into the PDF. "
                "Read it first (--unpack), then allow it or add --trust-embedded")
    return f"{path.name} names a file that is not in the .mdz. {ADVICE}" if plain in reaching(told, _Places(told)) else ""
