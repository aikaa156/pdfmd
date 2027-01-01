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


def compose(pages, sources=None, *, labels=None, hide=False, attachments=None, geometry=None, layers=None):
    """Return bytes without ever opening the input files for writing."""
    files, blanks = {}, {}
    for index, (path, number, turn) in enumerate(pages):
        blank = isinstance(number, dict) and number.keys() == {"blank"}
        if blank:
            number = number["blank"]
        if type(number) is not int or number < 0 or type(turn) is not int or turn % 90:
            raise ValueError("Expected a page and a turn in quarter circles.")
        if blank:
            blanks[index] = number
        else:
            files.setdefault(path, {}).setdefault(number, index)
    if not files and not blanks:
        raise ValueError("Choose at least one page.")
    def read(path):
        return PdfReader(BytesIO(sources[path]) if sources is not None else path)

    contributions = Counter(path for path, n, _ in pages if type(n) is int)
    primary = contributions.most_common(1)[0][0] if contributions else None
    writer = PdfWriter()
    refs, originals, bookmarks, fields = {}, {}, [], set()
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
        originals[path] = reader.page_labels
        bookmarks.extend(_outline(reader, reader.outline, positions))
        for name, contents in reader.attachments.items():
            for data in contents if isinstance(contents, list) else [contents]:
                writer.add_attachment(name, data)
        if not hide and path == primary and reader.metadata:
            writer.add_metadata({k: v for k, v in reader.metadata.items() if k in ("/Title", "/Author", "/Subject", "/Keywords")})

    from .geometry import fit
    from .layers import paint, prepare
    artwork = prepare(writer, layers or {})
    order, templates = [], {}
    for index, (path, number, turn) in enumerate(pages):
        if index in blanks:
            # Read geometry only. Even an unreferenced source stream must stay out.
            if path not in templates:
                templates[path] = read(path)
            original = templates[path].pages[blanks[index]]
            box, unit = original.cropbox, original.user_unit
            empty = writer.add_blank_page(float(box.width) * unit, float(box.height) * unit)
            empty.rotate(original.rotation)
            ref = empty.indirect_reference
        elif files[path][number] == index:
            ref = refs[path, number]
        else:
            # A copy needs a distinct object, including its own rotation.
            writer.append(read(path), pages=[number], import_outline=False)
            ref = writer.pages[-1].indirect_reference
        if turn:
            ref.get_object().rotate(turn % 360)
        if geometry and geometry[index]:
            fit(ref.get_object(), geometry[index])
        if artwork:
            paint(ref.get_object(), artwork, index)
        order.append(ref)

    # The writer appends to a flat page tree. Reorder its references without cloning the original page tree.
    kids = writer._pages.get_object()["/Kids"]
    kids[:] = order
    writer.flattened_pages = None
    for index, (path, number, _) in enumerate(pages):
        label = str(index + 1) if index in blanks else originals[path][number]
        if labels and labels[index]:
            label = labels[index]
        writer.set_page_label(index, index, prefix=label)
    for name, content in (attachments or {}).items():
        writer.add_attachment(name, content)
    if hide:
        writer.metadata = None
    _bookmarks(writer, bookmarks)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()
