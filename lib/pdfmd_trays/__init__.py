"""Make a fresh PDF from selected pages. Page indices start at zero."""

from __future__ import annotations

from collections import Counter
from io import BytesIO

from pypdf import PdfReader, PdfWriter


def _outline(reader, entries, positions):
    """Keep children of a removed heading, promoting them to its level."""
    items = []
    current = None
    for entry in entries:
        if isinstance(entry, list):
            children = _outline(reader, entry, positions)
            if current is None:
                items.extend(children)
            else:
                current[2].extend(children)
            continue
        index = reader.get_destination_page_number(entry)
        current = None
        if index in positions:
            current = (positions[index], entry.title, [])
            items.append(current)
    return items


def _bookmarks(writer, entries, parent=None):
    for index, title, children in sorted(entries, key=lambda item: item[0]):
        node = writer.add_outline_item(title, index, parent=parent)
        _bookmarks(writer, children, node)


def inspect(source):
    """Count pages and flag losses before a new file is made."""
    reader = PdfReader(source)
    if reader.is_encrypted:
        raise ValueError("A locked PDF cannot be rearranged.")
    root = reader.root_object
    warnings = set()
    if "/StructTreeRoot" in root or ("/MarkInfo" in root and root["/MarkInfo"].get("/Marked")):
        warnings.add("tags")
    if "/Perms" in root or any(field.get("/FT") == "/Sig" and "/V" in field for field in (reader.get_fields() or {}).values()):
        warnings.add("signature")
    return len(reader.pages), warnings


def compose(pages, sources=None):
    """Return bytes without ever opening the input files for writing."""
    files = {}
    for index, (path, number, turn) in enumerate(pages):
        if type(number) is not int or number < 0 or type(turn) is not int or turn % 90:
            raise ValueError("Expected a page and a turn in quarter circles.")
        files.setdefault(path, {}).setdefault(number, index)
    if not files:
        raise ValueError("Choose at least one page.")
    def read(path):
        return PdfReader(BytesIO(sources[path]) if sources is not None else path)

    primary = Counter(path for path, _, _ in pages).most_common(1)[0][0]
    writer = PdfWriter()
    refs, labels, bookmarks, fields = {}, {}, [], set()
    for part, (path, positions) in enumerate(files.items(), 1):
        reader = read(path)
        names = set(reader.get_fields() or {})
        if names & fields:
            reader.add_form_topname(f"part{part}")
        fields.update(names)
        numbers = sorted(positions)
        if numbers[-1] >= len(reader.pages):
            raise ValueError("No such page.")
        # Append just the selected pages in one pass per file so cross-page links survive.
        start = len(writer.pages)
        writer.append(reader, pages=numbers, import_outline=False)
        for offset, n in enumerate(numbers):
            refs[path, n] = writer.pages[start + offset].indirect_reference
        labels[path] = reader.page_labels
        bookmarks.extend(_outline(reader, reader.outline, positions))
        for name, contents in reader.attachments.items():
            for data in contents if isinstance(contents, list) else [contents]:
                writer.add_attachment(name, data)
        if path == primary and reader.metadata:
            writer.add_metadata({k: v for k, v in reader.metadata.items() if k in ("/Title", "/Author", "/Subject", "/Keywords")})

    order = []
    for index, (path, number, turn) in enumerate(pages):
        if files[path][number] == index:
            ref = refs[path, number]
        else:
            # A copy needs a distinct object, including its own rotation.
            writer.append(read(path), pages=[number], import_outline=False)
            ref = writer.pages[-1].indirect_reference
        if turn:
            ref.get_object().rotate(turn % 360)
        order.append(ref)

    # The writer appends to a flat page tree. Reorder its references without cloning the original page tree.
    kids = writer._pages.get_object()["/Kids"]
    kids[:] = order
    writer.flattened_pages = None
    for index, (path, number, _) in enumerate(pages):
        writer.set_page_label(index, index, prefix=labels[path][number])
    _bookmarks(writer, bookmarks)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()
