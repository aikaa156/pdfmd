"""Pictures and other files that an office file only links to: a name on this disk or in the web, not the thing itself.

They are left out of a result, and the run says which (`office-links-left-out`), because a file from somebody else could name any
picture of this computer. `--include-linked`, or `include-linked: on` in the person's own setup, takes them in.

LibreOffice gets a scratch copy without them (`closed()`) when there are any, and a profile that refuses links (`BLOCK`). The profile
alone is not enough: with LibreOffice 26.2 it does not cover the fields of a Rich Text file, the fill of a shape, the background of
a slide or a paragraph, a web page inside a Word file and an SVG picture that names another. The copy alone is not either: nothing
here rewrites the old binary formats. LibreOffice goes by the contents of a file, not by its name, and so does this.
Pandoc loads none by itself (`office_input.lua`).
The core seam reads `display_path`.
"""

from __future__ import annotations

import html
import io
import os
import posixpath
import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.parsers import expat
from xml.sax.saxutils import quoteattr

from pdfmd_base import core
from pdfmd_log import emit

WANTED = "PDFMD_INCLUDE_LINKED"             # for the worker processes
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
                           |fcs|afs|af|cs|fs|f|cf|cb|b|i|ulnone|ul|lochf|plain|expnd|expndtw|kerning)-?\d*(?![a-z0-9]))*
                           ([A-Za-z]+)(?=[\s{}\\"]|$)""", re.VERBOSE)
PICTURE = r"[^\"\x00-\x1f]*?\.(?:png|jpe?g|gif|bmp|tiff?|svg|emf|wmf|webp)"


ZIP, OLE2 = b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
LOADS = frozenset({"href", "src", "image-data", "data", "background"})      # attributes whose value LibreOffice may load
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


def fields_off(data: bytes) -> tuple[bytes, list[str]]:
    """The Rich Text without the fields that may load a file, and the pictures those named. A renamed field is skipped; its last result stays."""
    first, *fields = re.split(rb"\\fldinst(?![a-zA-Z])", data)
    made, left = [first], []
    for field in fields:
        text = _plain(field.split(b"\\fldrslt")[0])
        head = RTF_HEAD.match(field)
        if head and head[1].decode("ascii").upper() in RTF_FIELDS and "INCLUDE" not in text.upper():
            made.append(b"\\fldinst" + field)
        else:
            made.append(b"\\*\\pdfmdoff" + field)
            left += re.findall(rf"(?i)INCLUDEPICTURE\s+\"?({PICTURE})", text)
    return b"".join(made), left


def _utf8(data: bytes) -> bytes:
    """XML in UTF-8, the encoding in which the parser counts its places."""
    declared = re.match(rb"\s*<\?xml[^>]*?encoding\s*=\s*[\"']([\w.:-]+)", data)
    name = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else declared[1].decode("ascii") if declared else "utf-8"
    if name.lower().replace("_", "-") in ("utf-8", "utf8", "us-ascii"):
        return data
    return re.sub(r"^\s*<\?xml.*?\?>", "", data.decode(name), count=1, flags=re.DOTALL).encode("utf-8")


def _tags(data: bytes, change) -> bytes:
    """The XML with the start tags that `change(name, attributes)` gives anew; every other byte stays."""
    data, cuts = _utf8(data), []
    parser = expat.ParserCreate()

    def start(name, attributes):
        if (new := change(name.split(":")[-1], attributes)) is not None:
            at = parser.CurrentByteIndex
            end = TAG.match(data, at).end()     # a tag out of an entity is not here: that fails, and the file is refused
            tail = b"/>" if data[end - 2:end] == b"/>" else b">"
            cuts.append((at, end, f"<{name}{''.join(f' {key}={quoteattr(value)}' for key, value in new.items())}".encode("utf-8") + tail))

    parser.StartElementHandler = start
    parser.Parse(data, True)
    made, place = [], 0
    for at, end, text in cuts:
        made += [data[place:at], text]
        place = end
    return b"".join([*made, data[place:]])


class _Page(HTMLParser):
    """A web page inside a Word file, written anew: only what is known here is a tag, and no tag names a file."""

    DROPPED = frozenset("link base object embed applet iframe frame frameset script style meta image svg video audio source input bgsound".split())
    SILENT = frozenset({"script", "style"})
    KEPT = frozenset("align valign width height colspan rowspan border cellpadding cellspacing color face size start type dir lang id class name".split())

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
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
            if not re.match(r"(?i)data:image/(?:png|jpeg|gif);base64,", source):
                self.left.append(source)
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


def page_closed(data: bytes) -> tuple[bytes, list[str]]:
    declared = re.search(rb"(?i)charset\s*=\s*[\"']?\s*([\w.:-]+)", data[:4096])
    name = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig" if data[:3] == b"\xef\xbb\xbf" else declared[1].decode("ascii") if declared else "utf-8"
    try:
        text = data.decode(name)
    except (LookupError, UnicodeDecodeError):
        text = data.decode("cp1252", "replace")
    page = _Page(text)
    return ('<meta http-equiv="Content-Type" content="text/html; charset=utf-8">' + "".join(page.made)).encode("utf-8"), page.left


def _inside(name: str, members: frozenset = frozenset(), folder: str = "") -> bool:
    """Whether a name in a part of the package is a member of it, a place in the text, or holds the picture itself."""
    name = unquote(name).strip()
    if not name or name.startswith("#") or name.lower().startswith("data:"):
        return True
    if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|[/\\]", name) or "\\" in name:
        return False
    full = posixpath.normpath(posixpath.join(folder, name.split("#")[0]))
    return full in members or any(member.startswith(full + "/") for member in members)


def markup_closed(data: bytes, members: frozenset = frozenset(), folder: str = "") -> tuple[bytes, list[str]]:
    """OpenDocument's XML or an SVG picture without the names of files outside. The target of a link that a reader follows stays."""
    left = []

    def drawn(name, attributes):
        out = [key for key, value in attributes.items() if key.split(":")[-1] in LOADS and not _inside(value, members, folder)]
        if name == "a" or not out:
            return None
        if name not in ("script", "event-listener"):
            left.extend(attributes[key] for key in out)
        return {key: value for key, value in attributes.items() if key not in out}

    return _tags(data, drawn), left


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
        if kind in ("hyperlink", "externalLinkPath"):       # LibreOffice reads no other sheet without being told to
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
                before = package.read(entry)
                if (after := _tags(before, relation)) != before:
                    changed[number] = after
        for number, entry in enumerate(entries):
            name = entry.filename.casefold()
            if name.endswith((".rels", "/")):
                continue
            before = package.read(entry)
            head = before[:4096].replace(b"\0", b"")
            after, more = before, []
            if name in pages or name.endswith((".html", ".htm", ".xhtml", ".mht", ".mhtml")):
                after, more = _part(before, depth)
            elif before[:4] == ZIP:
                after, more = _part(before, depth)
            elif before[:2] == b"\x1f\x8b":                 # a packed SVG picture
                after = b""
            elif name.endswith(".svg") or b"<svg" in head or posixpath.basename(name) in ("content.xml", "styles.xml"):
                after, more = markup_closed(before, members, posixpath.dirname(entry.filename))
            left += more
            if after != before:
                changed[number] = after
        if changed:
            with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as new:
                for number, entry in enumerate(entries):
                    new.writestr(entry, changed[number] if number in changed else package.read(entry),
                                 zipfile.ZIP_STORED if entry.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return bool(changed), left


def _part(data: bytes, depth: int) -> tuple[bytes, list[str]]:
    """A document inside another one."""
    if rich_text(data):
        return fields_off(data)
    if data[:4] != ZIP:
        return page_closed(data)
    if depth >= DEPTH:
        return b"", []
    made = io.BytesIO()
    changed, left = _package(io.BytesIO(data), made, depth + 1)
    return made.getvalue() if changed else data, left


def closed(source: Path, directory: Path) -> tuple[Path, list[str]]:
    """What LibreOffice is given for `source`: the file itself, or a copy in the scratch folder `directory`, and the names of what is gone."""
    made, data = directory / source.name, source.read_bytes()
    if data[:4] == ZIP:
        changed, left = _package(source, made)
        return made if changed else source, list(dict.fromkeys(left))
    if data.startswith(OLE2):
        return source, _binary_names(data)
    head = data[:65536].replace(b"\0", b"")
    if rich_text(data):
        after, left = fields_off(data)
    elif re.search(rb"(?i)<(?:[a-z]+:)?(?:svg|document|worddocument|\?xml)\b", head) and not re.search(rb"(?i)<html\b", head):
        after, left = markup_closed(data)
    elif re.search(rb"(?i)<(?:!doctype|html|head|body|table|img|link|p|div|meta)\b", head):
        after, left = page_closed(data)
    elif data[:2] == b"\x1f\x8b":
        raise ValueError("it is packed")
    else:
        return source, []
    if after == data:
        return source, []
    made.write_bytes(after)
    return made, list(dict.fromkeys(left))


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
