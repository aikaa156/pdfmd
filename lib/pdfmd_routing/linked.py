"""Pictures and other files that an office file only links to: a name on this disk or in the web, not the thing itself.

They are left out of a result, and the run says which (`office-links-left-out`), because a file from somebody else could name any
picture of this computer. `--include-linked`, or `include-linked: on` in the person's own setup, takes them in.

LibreOffice gets a scratch copy without them (`closed()`) and a profile that refuses links (`BLOCK`), and on a Mac it runs where it
can read neither the person's folders nor the web (`walled()`). The profile alone is not enough: with LibreOffice 26.2 it does not
cover fields and SVG pictures in a Rich Text file, the fill of a shape, backgrounds, web pages, and any SVG picture that names another.
LibreOffice goes by the contents of a file or a picture, never by its name or label, and so does this; what is not known is refused.
Pandoc loads none by itself; its SVG pictures are closed after it (`pictures_closed()`).
The core seam reads `display_path`.
"""

from __future__ import annotations

import base64
import functools
import gzip
import html
import io
import os
import posixpath
import re
import sys
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, unquote_to_bytes
from xml.parsers import expat
from xml.sax.saxutils import quoteattr

from pdfmd_base import core
from pdfmd_log import emit

WANTED = "PDFMD_INCLUDE_LINKED"             # for the worker processes
UNPACKED = 256 * 1024 * 1024                 # bytes of one packed drawing (a constant: a guard against a bomb, not a choice)
DEPTH = 3                                   # a file in a file in a file: what lies deeper is emptied (a constant: nobody makes that)
SHOWN = 5                                   # names in the message; the rest is a number (a constant: one line of the terminal)

# LibreOffice's own setting, for the throwaway profile of one run
BLOCK = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
</oor:items>
"""

# Fields of a Rich Text file that load nothing. LibreOffice puts the picture that an INCLUDEPICTURE names into the result.
RTF_FIELDS = frozenset("""
    HYPERLINK PAGE NUMPAGES SECTION SECTIONPAGES PAGEREF REF NOTEREF STYLEREF TOC TC XE INDEX SEQ LISTNUM DATE TIME CREATEDATE
    SAVEDATE PRINTDATE EDITTIME AUTHOR LASTSAVEDBY TITLE SUBJECT KEYWORDS COMMENTS NUMWORDS NUMCHARS REVNUM SYMBOL EQ FORMTEXT
    FORMCHECKBOX FORMDROPDOWN MERGEFIELD CITATION BIBLIOGRAPHY
""".split())
# What may stand before a field's name. Anything else could hide a word from LibreOffice that stands here, or the reverse.
RTF_HEAD = re.compile(rb"""(?:[\s{}]|\\(?:rtlch|ltrch|loch|hich|dbch|insrsid|rsid|charrsid|alang|langfenp|langfe|langnp|lang|noproof
                           |fcs|afs|af|ai|ab|cs|fs|f|cf|cb|b|i|cgrid|strike|scaps|caps|ulnone|ul|lochf|plain|expnd|expndtw|kerning)-?\d*(?![a-z0-9]))*
                           ([A-Za-z]+)(?=[\s{}\\"]|$)""", re.VERBOSE)
PICTURE = r"[^\"\x00-\x1f]{0,1024}?\.(?:png|jpe?g|gif|bmp|tiff?|svg|emf|wmf|webp)"


SANDBOX = "/usr/bin/sandbox-exec"
ZIP, OLE2 = b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
OLD = (b"\x09\x00", b"\x09\x02", b"\x09\x04", b"\x09\x08", b"\xdb\xa5", b"\x9b\xa5", b"\x31\xbe")      # Excel and Word before 1997
LOADS = frozenset({"href", "src", "image-data", "data", "background"})      # attributes whose value LibreOffice may load
RASTER = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"II*\0", b"MM\0*")
SVG = re.compile(rb"(?i)<(?:[^\s<>/:\"'=]+:)?svg[\s>/]|<!doctype\s+svg")
# How the pictures that hold only points begin; what is neither one of these nor a drawing that can be read is no picture from a stranger
POINTS = (*RASTER, b"BM", b"\0\0\1\0")
OWN_PART = re.compile(r"""(?i)url\(\s*(?:"#[\w.:-]*"|'#[\w.:-]*'|#[\w.:-]*|(["']?)data:(?:font/|application/(?:x-)?font)[\w.+;=-]*,[A-Za-z0-9+/=%\s]*\1)\s*\)""")
# What stands in a style sheet as words, and the rules that may go without the rest: a font or a sheet that is loaded
CSS_WORDS = re.compile(r"""/\*.*?\*/|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'""", re.S)
CSS_RULE = re.compile(r"""(?i)@import(?:[^;{}"'/]|"[^"\\\n]*"|'[^'\\\n]*')*;|@font-face\s*\{(?:[^{}"'/]|"[^"\\\n]*"|'[^'\\\n]*'|/(?!\*))*\}""")
LOADING_STYLE = re.compile(r"(?i)\b(?:url|src|image|image-set)\s*\(|@import|\\[0-9a-f]")       # a backslash writes a letter of these in another way
MARK = re.compile(rb"(?i)<(?:[a-z!?/])")
LOADING = re.compile(rb"(?i)src|background|url|import|data|file:|link|code|://|object|embed|frame|\\\\")      # a page without any of these loads nothing
WRITTEN = frozenset({".doc", ".docm", ".docx", ".odt", ".ott", ".rtf"})     # LibreOffice reads these as a page only when `<` comes first
FIRST = re.compile(rb"[\x00-\x20\x7f\xa0\xef\xbb\xbf\xff\xfe]*<")
ROOTS = frozenset({"svg", "document", "document-content", "document-styles", "worddocument", "workbook"})
BINARY = frozenset({"binary-data", "binaryData", "binData"})
FOLLOWED = frozenset({"hyperlink", "hlinkClick", "hlinkHover", "hlinkMouseOver"})       # what a reader follows, which loads nothing
PICT_GROUPS = re.compile(rb"\{\s*\\\*\s*\\(?:picprop|blipuid)(?![a-zA-Z])")
RTF_TOKEN = re.compile(rb"[{}]|\\bin(\d*)\x20?|\\[a-zA-Z]+-?\d*\x20?|\\[^a-zA-Z]")
TAG = re.compile(rb"<(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")


def wanted() -> bool:
    return os.environ.get(WANTED) == "1"


def is_rtf(source: Path) -> bool:
    """By the contents, as LibreOffice decides, whatever the file is called."""
    with source.open("rb") as handle:
        return rich_text(handle.read(64))


def rich_text(data: bytes) -> bool:
    return data[:64].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{\\rtf")


def _plain(data: bytes) -> str:
    """The characters of a piece of Rich Text: groups, control words and escapes hide no name."""
    text = data.decode("latin-1")
    text = re.sub(r"\\'([0-9a-fA-F]{2})", lambda found: chr(int(found[1], 16)), text)
    text = re.sub(r"\\u(-?\d+) ?", lambda found: chr(int(found[1]) % 65536), text)
    text = text.replace("\\\\", "\0")
    return re.sub(r"\\[a-zA-Z]+-?\d* ?|\\[^a-zA-Z]|[{}\r\n]", "", text).replace("\0", "\\")


def _word(data: bytes, name: bytes) -> list[int]:
    """Where the control word stands, not the text of an escaped backslash before such letters."""
    found = []
    for match in re.finditer(rb"\\" + name + rb"(?![a-zA-Z])", data):
        before = data[max(0, match.start() - 64):match.start()]
        if (len(before) - len(before.rstrip(b"\\"))) % 2 == 0:
            found.append(match.start())
    return found


def _pict_known(data: bytes, at: int) -> bool:
    """Whether the picture that begins at `at` is one that loads nothing. Only the form that word processors write is taken."""
    pieces, depth, last, end = [], 0, at, None
    place = at
    while (token := RTF_TOKEN.search(data, place)) is not None:
        if not depth:
            pieces.append(data[last:token.start()])
        place = token.end()
        text = token[0]
        if text == b"{":
            if not depth and not PICT_GROUPS.match(data, token.start()):
                return False
            depth += 1
        elif text == b"}":
            if not depth:
                end = token.start()
                break
            depth -= 1
        elif token[1] is not None:
            size = int(token[1] or 0)
            if not depth:
                pieces = [data[place:place + size].hex().encode("ascii")] if not b"".join(pieces).strip() else [b"-"]
            place += size
        elif not depth and not re.match(rb"\\[a-zA-Z]", text):
            return False
        last = place
    if end is None:
        return False
    digits = b"".join(b"".join(pieces).split())
    if not re.fullmatch(rb"[0-9a-fA-F]*", digits):
        return False
    held = bytes.fromhex(digits[:len(digits) // 2 * 2].decode("ascii"))
    return _content(held)[0] == held


def fields_off(data: bytes) -> tuple[bytes, list[str]]:
    """The Rich Text without the fields and pictures that may load a file, and the pictures those named. What is renamed is skipped; the
    last result of a field stays."""
    left, cuts = [], []
    places = _word(data, rb"fldinst")
    for number, at in enumerate(places):
        field = data[at + 8:places[number + 1] if number + 1 < len(places) else len(data)]
        text = _plain(field.split(b"\\fldrslt")[0])
        head = RTF_HEAD.match(field)
        if not (head and head[1].decode("ascii").upper() in RTF_FIELDS and "INCLUDE" not in text.upper()):
            cuts.append((at, 8))
            left += re.findall(rf"(?i)INCLUDEPICTURE\s{{1,64}}\"?({PICTURE})", text)
    for at in _word(data, rb"pict"):
        if not _pict_known(data, at + 5):
            cuts.append((at, 5))
            left.append("a drawing")
    made, place = [], 0
    for at, length in sorted(cuts):
        made += [data[place:at], b"\\*\\pdfmdoff"]
        place = at + length
    return b"".join([*made, data[place:]]), left


def _utf8(data: bytes) -> bytes:
    """XML in UTF-8, the encoding in which the parser counts its places."""
    declared = re.match(rb"\s*<\?xml[^>]*?encoding\s*=\s*[\"']([\w.:-]+)", data)
    name = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else declared[1].decode("ascii") if declared else "utf-8"
    if name.lower().replace("_", "-") in ("utf-8", "utf8", "us-ascii"):
        return data
    return re.sub(r"^\s*<\?xml.*?\?>", "", data.decode(name), count=1, flags=re.DOTALL).encode("utf-8")


def _tags(data: bytes, change, held=None, sheet=None) -> bytes:
    """The XML with the start tags that `change(name, attributes)` gives anew, and with what `held(bytes)` makes of a file that stands in
    the text as base64. With `sheet` it is a picture: a style element holds what `sheet(text)` gives for its text (None: it stays), and what names a
    style sheet or a part of the picture outside the elements is gone or refused. Every other byte stays."""
    data, cuts, inside = _utf8(data), [], []
    parser = expat.ParserCreate()
    parser.buffer_text = True

    def start(name, attributes):
        at = parser.CurrentByteIndex
        end = None
        if (new := change(name.split(":")[-1], attributes)) is not None:
            end = TAG.match(data, at).end()     # a tag out of an entity is not here: that fails, and the file is refused
            tail = b"/>" if data[end - 2:end] == b"/>" else b">"
            cuts.append((at, end, f"<{name}{''.join(f' {key}={quoteattr(value)}' for key, value in new.items())}".encode("utf-8") + tail))
        if held is not None and name.split(":")[-1] in BINARY:
            inside[:] = [end or TAG.match(data, at).end(), []]
            parser.CharacterDataHandler = inside[1].append
        if sheet is not None and not inside and name.split(":")[-1].lower() == "style":
            if not styles:
                parser.CharacterDataHandler = words.append
            styles.append(end or TAG.match(data, at).end())

    def stop(name):
        if inside and name.split(":")[-1] in BINARY:
            begin, text = inside
            inside.clear()
            parser.CharacterDataHandler = None
            before = base64.b64decode("".join(text))
            if (after := held(before)) != before:
                cuts.append((begin, parser.CurrentByteIndex, base64.b64encode(after)))
        if styles and name.split(":")[-1].lower() == "style":
            begin = styles.pop()
            if not styles:
                parser.CharacterDataHandler = None
                if (text := sheet("".join(words))) is not None and begin <= parser.CurrentByteIndex:
                    cuts[:] = [cut for cut in cuts if cut[0] < begin]
                    cuts.append((begin, parser.CurrentByteIndex, html.escape(text, quote=False).encode("utf-8")))
                words.clear()

    def instruction(name, _):
        if name.lower() == "xml-stylesheet":
            at = parser.CurrentByteIndex
            cuts.append((at, data.index(b"?>", at) + 2, b""))

    def entity(name, parameter, value, base, system, public, notation):
        if value is None:
            raise ValueError(f"the picture takes {name} from another file")

    def attributes_declared(*_):
        raise ValueError("the text gives its tags attributes that do not stand in them")      # the next program would add them again

    styles, words = [], []
    parser.AttlistDeclHandler = attributes_declared
    if sheet is not None:
        parser.ProcessingInstructionHandler, parser.EntityDeclHandler = instruction, entity
    parser.StartElementHandler, parser.EndElementHandler = start, stop
    parser.Parse(data, True)
    made, place = [], 0
    for at, end, text in sorted(cuts):
        made += [data[place:at], text]
        place = end
    return b"".join([*made, data[place:]])


class _Page(HTMLParser):
    """A web page inside a Word file, written anew: only what is known here is a tag, and no tag names a file."""

    DROPPED = frozenset("link base object embed applet iframe frame frameset script style meta image svg video audio source input bgsound".split())
    SILENT = frozenset({"script", "style"})
    KEPT = frozenset("align valign width height colspan rowspan border cellpadding cellspacing color face size start type dir lang id class name".split())

    def __init__(self, text: str, depth: int = 0):
        super().__init__(convert_charrefs=True)
        self.depth = depth
        self.made, self.left, self.silent = [], [], ""
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        given = {key: value or "" for key, value in attrs}
        source = given.get("src", "")
        kept = {key: value for key, value in given.items() if key in self.KEPT}
        if "style" in given and not re.search(r"(?i)url|import|\\|image|expression", given["style"]):
            kept["style"] = given["style"]
        if tag == "a" and re.match(r"(?i)https?:|mailto:|#", given.get("href", "")):
            kept["href"] = given["href"]
        if tag in self.SILENT:
            self.silent = tag
        if tag == "img":
            if (source := _data(source, self.depth, self.left) if source.strip().lower().startswith("data:") else "") == "":
                if not given.get("src", "").strip().lower().startswith("data:"):
                    self.left.append(given.get("src", ""))
                self.made.append(html.escape(given.get("alt", "")))
                return
            kept["src"] = source
        if tag not in self.DROPPED and re.fullmatch(r"[a-z][a-z0-9]*", tag):
            self.made.append(f"<{tag}{''.join(f' {key}={quoteattr(value)}' for key, value in kept.items())}>")

    def handle_endtag(self, tag):
        if tag == self.silent:
            self.silent = ""
        if tag not in self.DROPPED and tag != "img" and re.fullmatch(r"[a-z][a-z0-9]*", tag):
            self.made.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.silent:
            self.made.append(html.escape(data, quote=False))
        elif self.silent == "style":
            sheet = re.sub(r"\A\s*<!--|-->\s*\Z", "", data)
            if not re.search(r"(?i)[<\\]|url|import|image|expression|src", sheet):       # a style sheet that names nothing stays
                self.made.append(f"<style>{sheet}</style>")


def _data(name: str, depth: int, left: list[str]) -> str:
    """A `data:` name with what it holds closed; empty when that cannot be read."""
    head, _, body = name.strip().partition(",")
    try:
        coded = head.lower().endswith(";base64")
        before = base64.b64decode("".join(unquote(body).split()), validate=True) if coded else unquote_to_bytes(body)
        after, more = _content(before, depth + 1)
    except ValueError:
        return ""
    left += more
    return name if after == before and (not coded or head.endswith(";base64")) else f"{head.split(';')[0]};base64,{base64.b64encode(after).decode('ascii')}"


def page_closed(data: bytes, depth: int = 0) -> tuple[bytes, list[str]]:
    if not LOADING.search(data.replace(b"\0", b"")) and not re.search(rb"(?i)utf-?7", data):
        return data, []
    declared = re.search(rb"(?i)charset\s*=\s*[\"']?\s*([\w.:-]+)", data[:4096])
    name = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if data[:3] == b"\xef\xbb\xbf" else declared[1].decode("ascii") if declared else "utf-8"
    try:
        text = data.decode(name)
    except (LookupError, UnicodeDecodeError):
        text = data.decode("cp1252", "replace")
    page = _Page(text, depth)
    return ('<meta http-equiv="Content-Type" content="text/html; charset=utf-8">' + "".join(page.made)).encode("utf-8"), page.left


def _inside(name: str, members: frozenset = frozenset(), folder: str = "") -> bool:
    """Whether a name in a part of the package is a member of it, or a place in the text."""
    name = unquote(name).strip()
    if not name or name.startswith("#") or name.lower().startswith("wordml:"):      # wordml: a picture that the same file holds
        return True
    if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|[/\\]", name) or "\\" in name:
        return False
    full = posixpath.normpath(posixpath.join(folder, name.split("#")[0]))
    return full in members or any(member.startswith(full + "/") for member in members)


def markup_closed(data: bytes, members: frozenset = frozenset(), folder: str = "", depth: int = 0) -> tuple[bytes, list[str]]:
    """OpenDocument's XML or an SVG picture without the names of files outside, in its style sheets too. The target of a link that a reader
    follows stays."""
    left, picture = [], SVG.search(data.replace(b"\0", b"")) is not None

    def drawn(name, attributes):
        new = dict(attributes)
        for key, value in attributes.items():
            if picture and (key == "xml:base" or not quiet(value)):
                del new[key]
                left.append("a style")
                continue
            if name == "a" or key.split(":")[-1] not in LOADS:
                continue
            if value.strip().lower().startswith("data:"):
                new[key] = _data(value, depth, left)
            elif not _inside(value, members, folder):
                del new[key]
                if name not in ("script", "event-listener"):
                    left.append(value)
        return None if new == attributes else new

    def held(inner):
        after, more = _content(inner, depth + 1)
        left.extend(more)
        return after

    def quiet(text):
        """Whether a style names nothing but parts of the same picture and fonts that it holds."""
        return not LOADING_STYLE.search(OWN_PART.sub("", text))

    def harmless(text):
        """The same for a whole sheet, where words and comments may say what they like; an escape anywhere else spells a word in another way."""
        text = re.sub(r"\r\n?|\f", "\n", text)              # each of them ends a line, and with it a word in quotes
        bare = CSS_WORDS.sub("", OWN_PART.sub("", text))
        return quiet(bare) and not re.search(r"""["'\\]|/\*""", bare) and not re.search(r"""(?i)@import|url\(\s*["']|\b(?:src|image|image-set)\s*\(""", OWN_PART.sub("", text))

    def sheet(text):
        if harmless(text):
            return None
        left.append("a style")
        rest = CSS_RULE.sub(lambda rule: rule[0] if harmless(rule[0]) else "", text)
        return rest if harmless(rest) else ""

    return _tags(data, drawn, held, sheet if picture else None), left


def _content(data: bytes, depth: int = 0) -> tuple[bytes, list[str]]:
    """A picture or a document inside another file, by what it is and not by what it is called: closed, or empty when it cannot be read."""
    if data.startswith(RASTER) or (data[:4] == b"\1\0\0\0" and data[40:44] == b" EMF"):
        return data, []
    if depth > DEPTH:
        return b"", []
    if data[:2] == b"\x1f\x8b":                 # .svgz, and also .emz and .wmz, which Word writes
        try:
            unpacker = zlib.decompressobj(31)
            inner = unpacker.decompress(data, UNPACKED)
        except zlib.error:
            return b"", []
        if unpacker.unconsumed_tail:
            return b"", []
        after, left = _content(inner, depth + 1)
        return (data if after == inner else gzip.compress(after)), left
    if data[:4] == ZIP:
        made = io.BytesIO()
        try:
            changed, left = _package(io.BytesIO(data), made, depth + 1)
        except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError, zlib.error):       # broken, or closed with a password
            return b"", []
        return (made.getvalue() if changed else data), left
    if rich_text(data):
        return fields_off(data)
    if SVG.search(data.replace(b"\0", b"")):
        try:
            return markup_closed(data, depth=depth)
        except (expat.ExpatError, AttributeError, ValueError, LookupError):
            return b"", ["a drawing"]
    return data, []


def only_picture(data: bytes, depth: int = 0) -> tuple[bytes, list[str]]:
    """A picture from a stranger's file: one made of points as it is, a drawing written anew (`drawing.py`), and empty when it is neither.
    `_content` lets through what it does not know, because an office file holds many kinds; here nothing passes that this does not know."""
    if data.startswith(POINTS) or (data[:4] == b"RIFF" and data[8:12] == b"WEBP") or (data[:2] == b"\0\0" and data[4:8] == b"ftyp"):
        return data, []
    if data[:2] == b"\x1f\x8b":
        unpacker = zlib.decompressobj(31)
        try:
            data = unpacker.decompress(data, UNPACKED)
        except zlib.error:
            return b"", []
        if unpacker.unconsumed_tail:
            return b"", []
    from .drawing import drawn_anew

    try:
        return drawn_anew(_utf8(data), depth)
    except (expat.ExpatError, AttributeError, ValueError, LookupError):
        return b"", []


def _used(part: bytes) -> set[str]:
    """Every value in a part that something other than a link for the reader has: LibreOffice loads a picture by its id, whatever
    the kind of the relationship is called."""
    values = set()

    def note(name, attributes):
        if name not in FOLLOWED:
            values.update(attributes.values())

    _tags(part, note)
    return values


def _package(data, made, depth: int = 0) -> tuple[bool, list[str]]:
    """Write the package `data` to `made` without what it links to: (whether anything changed, the names of what is gone)."""
    left, pages, changed = [], set(), {}

    def relation(name, attributes):
        if name != "Relationship":
            return None
        kind, target = attributes.get("Type", "").rsplit("/", 1)[-1], unquote(attributes.get("Target", ""))
        if attributes.get("TargetMode", "").casefold() != "external" and not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|//|\\", target):
            if kind == "aFChunk":
                pages.add(posixpath.normpath(target[1:] if target.startswith("/") else posixpath.join(base, target)).casefold())
            return None
        if (kind == "hyperlink" or (kind == "externalLinkPath" and "externallinks/" in entry.filename.casefold())) and (
                attributes.get("Id") not in used()):        # LibreOffice reads no other sheet without being told to
            return None
        if kind != "attachedTemplate":
            left.append(target)
        return {**attributes, "Target": "about:blank"}

    with zipfile.ZipFile(data) as package:
        entries = package.infolist()
        members = frozenset(entry.filename for entry in entries)
        for number, entry in enumerate(entries):            # these first: they name the web pages
            if entry.filename.lower().endswith(".rels"):
                base = posixpath.dirname(posixpath.dirname(entry.filename))
                part = posixpath.join(base, posixpath.basename(entry.filename)[:-5]).casefold()
                used = functools.cache(lambda part=part: {value for item in entries if item.filename.casefold() == part
                                                          for value in _used(package.read(item))})
                before = package.read(entry)
                if (after := _tags(before, relation)) != before:
                    changed[number] = after
        for number, entry in enumerate(entries):
            name = entry.filename.casefold()
            if name.endswith((".rels", "/")):
                continue
            before = package.read(entry)
            after, more = before, []
            if posixpath.basename(name) in ("content.xml", "styles.xml") or (name.endswith(".xml") and SVG.search(before)):
                after, more = markup_closed(before, members, posixpath.dirname(entry.filename), depth)
            elif name in pages or name.endswith((".html", ".htm", ".xhtml", ".mht", ".mhtml")):
                after, more = _content(before, depth) if before[:4] == ZIP or rich_text(before) else page_closed(before, depth)
            elif not name.endswith((".xml", "mimetype")):
                after, more = _content(before, depth)
            left += more
            if after != before:
                changed[number] = after
        if changed:
            with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as new:
                for number, entry in enumerate(entries):
                    new.writestr(entry, changed[number] if number in changed else package.read(entry),
                                 zipfile.ZIP_STORED if entry.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return bool(changed), left


def _root(data: bytes) -> str | None:
    """The name of the first element, in small letters, when the whole is XML."""
    names = []
    try:
        _tags(data, lambda name, attributes: names.append(name.lower()) if not names else None)
    except (expat.ExpatError, ValueError, LookupError):
        return None
    return names[0] if names else None


def closed(source: Path, directory: Path) -> tuple[Path, list[str]]:
    """What LibreOffice is given for `source`: the file itself, or a copy in the scratch folder `directory`, and the names of what is gone."""
    made, data = directory / source.name, source.read_bytes()
    if data[:4] == ZIP:
        changed, left = _package(source, made)
        return made if changed else source, list(dict.fromkeys(left))
    if data.startswith(OLE2):
        if SVG.search(data) or re.search(rb"(?i)<image[\s>]|xlink:href", data):       # nothing here can rewrite these files
            raise ValueError("it holds a drawing that may name another file")
        return source, _binary_names(data)
    bare = data.replace(b"\0", b"")
    if rich_text(data):
        after, left = fields_off(data)
    elif (root := _root(data)) in ROOTS:
        after, left = markup_closed(data)
    elif root is not None and re.match(rb"\s*(?:\xef\xbb\xbf)?\s*<\?xml", bare) and root != "html":
        raise ValueError(f"it holds {root}, which is no office document")
    elif MARK.search(bare) and (source.suffix.lower() not in WRITTEN or FIRST.match(bare)):
        after, left = page_closed(data)
        if SVG.search(bare) and after == data:
            raise ValueError("it holds a drawing that cannot be read")
    elif b"\0" in data and data[:2] not in (b"\xff\xfe", b"\xfe\xff") and data[:2] not in OLD:
        raise ValueError("its contents are of no known kind")
    else:
        return source, []
    if after == data:
        return source, []
    made.write_bytes(after)
    return made, list(dict.fromkeys(left))


def pictures_closed(folder: Path) -> None:
    """The pictures that Pandoc took out of an office file: an SVG among them names no other file for the program that draws it next."""
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not path.is_symlink():
            before = path.read_bytes()
            if (after := _content(before)[0]) != before:
                path.write_bytes(after)


def walled(command: list[str], scratch: Path) -> list[str]:
    """On a Mac: the command where it reads nothing of the person's outside `scratch` but the fonts, and reaches no network."""
    if sys.platform != "darwin" or not os.access(SANDBOX, os.X_OK):
        return command
    def quoted(path) -> str:
        return '(subpath "' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '")'

    home, own = Path.home().resolve(), scratch.resolve()
    program = Path(command[0]).resolve()
    app = next((folder for folder in program.parents if folder.suffix == ".app"), program.parent)
    shut = " ".join(quoted(path) for path in dict.fromkeys((home, "/Users", "/Volumes", "/private/tmp", "/private/var/folders", "/private/var/tmp")))
    opened = " ".join(quoted(path) for path in (own, home / "Library" / "Fonts", app))
    rules = f"(version 1)(allow default)(deny network-outbound (remote ip))(deny file-read-data {shut})(allow file-read-data {opened})"
    return ["/usr/bin/env", f"TMPDIR={own}/", SANDBOX, "-p", rules, *command]


def _binary_names(data: bytes) -> list[str]:
    """The linked pictures of an old binary file, for the message: the profile is what keeps those out."""
    found = []
    for text in (data.decode("latin-1"), data.decode("utf-16-le", "replace"), data[1:].decode("utf-16-le", "replace")):
        found += re.findall(rf"(?i)INCLUDEPICTURE\s+(?:\\[a-z]\s+)*\"?({PICTURE})", text)
    return list(dict.fromkeys(found))


def names(source: Path) -> list[str]:
    """What a result of `source` lacks, as the last parts of the names, for a message and for the page."""
    import tempfile

    try:
        with tempfile.TemporaryDirectory(prefix="pdfmd-linked-") as folder:
            return short(closed(source, Path(folder))[1])
    except Exception:                           # a file that nothing can read is refused elsewhere, with a better sentence
        return []


def short(left: list[str]) -> list[str]:
    return list(dict.fromkeys(last for name in left if (last := re.split(r"[\\/]", unquote(name).rstrip("\\/"))[-1])))


def report(source: Path, left: list[str]) -> None:
    if not left:
        return
    said = ", ".join(left[:SHOWN]) + (f" and {len(left) - SHOWN} more" if len(left) > SHOWN else "")
    it = "it" if len(left) == 1 else "them"
    emit("warning", "office-links-left-out", f"WARN  {core.display_path(source)}: left out, because the file "
         f"only links to {it}: {said}. --include-linked takes {it} in.", file=sys.stderr)
