"""`--include-linked` for the formats that Pandoc writes: its readers drop a picture that an office file only links to, so the pictures
are put into a scratch copy of the file first. LibreOffice, which makes the PDF and the office formats, loads them itself.
The core seam reads `cache_root`, `display_path`, `resolve_soffice` and `run_soffice_convert`."""

from __future__ import annotations

import posixpath
import re
import sys
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from pdfmd_base import core
from pdfmd_log import emit

from .linked import ZIP, _inside, _tags, fields_off, is_rtf, short

PICTURES = frozenset(".png .jpg .jpeg .gif .bmp .tif .tiff .svg .emf .wmf .webp".split())


def _load(name: str, home: Path) -> tuple[bytes, str] | None:
    """The picture that a link names, and its ending. A name without a folder of its own counts from the document's folder."""
    if re.match(r"(?i)https?://", name):
        from pdfmd_images.remote import fetch

        path = fetch(name, core.cache_root() / "images")[0]
    elif name.lower().startswith("file:"):
        parts = urlsplit(name)
        path = Path(url2pathname(parts.path)) if parts.netloc in ("", "localhost") else None
    elif re.match(r"[a-zA-Z][a-zA-Z0-9+.-]+:", name):
        return None
    else:
        path = home / unquote(name).replace("\\", "/")
    try:
        if path is None or path.suffix.lower() not in PICTURES or not path.is_file():
            return None
        return path.read_bytes(), path.suffix.lower()
    except OSError:
        return None


def _filled(source: Path, made: Path, home: Path) -> list[str]:
    """Write `made`, the package with its linked pictures in it, and give the names of those that were not found."""
    lost, new, parts, known = [], {}, {}, {}

    def member(name: str, folder: str) -> str | None:
        if name not in known:
            loaded = _load(name, home)
            known[name] = None
            if loaded is None:
                lost.append(name)
            else:
                known[name] = f"{folder}/linked{len(new) + 1}{loaded[1]}"
                new[known[name]] = loaded[0]
        return known[name]

    with zipfile.ZipFile(source) as package:
        entries = package.infolist()
        members = frozenset(entry.filename for entry in entries)
        for entry in entries:
            folder, name = posixpath.split(entry.filename)
            if name.endswith(".rels") and folder.endswith("_rels"):
                part = posixpath.join(posixpath.dirname(folder), name[:-5])
                taken = set()

                def relation(tag, attributes, taken=taken):
                    if (tag != "Relationship" or not attributes.get("Type", "").endswith("/image")
                            or attributes.get("TargetMode", "").casefold() != "external"):
                        return None
                    where = member(attributes.get("Target", ""), "word/media")
                    if where is None:
                        return None
                    taken.add(attributes.get("Id"))
                    return {**{key: value for key, value in attributes.items() if key != "TargetMode"}, "Target": "/" + where}

                def shown(tag, attributes, taken=taken):
                    link = next((key for key in attributes if key.endswith(":link")), None)
                    if tag != "blip" or link is None or attributes[link] not in taken or any(key.endswith(":embed") for key in attributes):
                        return None
                    return {(key[:-4] + "embed" if key == link else key): value for key, value in attributes.items()}

                parts[entry.filename] = _tags(package.read(entry), relation)
                if taken and part in members:
                    parts[part] = _tags(package.read(part), shown)
            elif name in ("content.xml", "styles.xml"):
                def drawn(tag, attributes, folder=folder):
                    key = next((key for key in attributes if key.endswith(":href")), None)
                    if tag != "image" or key is None or _inside(attributes[key], members, folder):
                        return None
                    target = attributes[key]
                    where = member(target[3:] if target.startswith("../") else target, "Pictures")      # the package counts as a folder
                    return None if where is None else {**attributes, key: where}

                parts[entry.filename] = _tags(package.read(entry), drawn)
        with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as result:
            for entry in entries:
                result.writestr(entry, parts[entry.filename] if entry.filename in parts else package.read(entry))
            for name, data in new.items():
                result.writestr(name, data)
    return lost


def filled(source: Path, directory: Path, document: Path, reader: str, verbose: bool) -> tuple[Path, str]:
    """(the file for Pandoc, its reader): `source` with the pictures that it links to. `document` is the person's own file,
    which `source` may have been made of."""
    folder = directory / "linked"
    folder.mkdir(parents=True, exist_ok=True)
    lost = []
    if is_rtf(source):
        named = fields_off(source.read_bytes())[1]
        made = folder / (source.stem + ".docx")
        if named and core.resolve_soffice() is not None and core.run_soffice_convert(source, made, verbose, "docx")[0]:
            source, reader = made, "docx"               # LibreOffice reads the fields, and Pandoc's own reader does not
        else:
            lost = named
    with source.open("rb") as handle:
        packed = handle.read(4) == ZIP
    if packed:
        made = folder / ("filled" + source.suffix)
        lost = _filled(source, made, document.resolve().parent)
        source = made
    if lost := short(lost):
        emit("warning", "office-linked-missing", f"WARN  {core.display_path(document)}: could not be taken in, because it was not found or is no "
             f"picture: {', '.join(lost)}", file=sys.stderr)
    return source, reader
