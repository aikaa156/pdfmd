"""Build the reader's print PDF in memory, from the same revision as Save a copy."""

from io import BytesIO
import re

from .core import ApiError

PAPER = {"A4": (210 * 72 / 25.4, 297 * 72 / 25.4), "Letter": (612, 792)}
MARKS = {"/Ink", "/FreeText", "/Highlight", "/Underline", "/StrikeOut", "/Squiggly"}


def _numbers(text, count):
    """One-based ranges, in document order. Check the bounds before expanding."""
    if text == "all":
        return range(1, count + 1)
    chosen = set()
    for part in text.split(","):
        match = re.fullmatch(r"\s*([0-9]{1,9})(?:\s*-\s*([0-9]{1,9}))?\s*", part)
        if not match:
            raise ApiError(400, "pages", "Enter page numbers such as 1-3, 5.")
        start, end = int(match[1]), int(match[2] or match[1])
        if not 1 <= start <= end <= count:
            raise ApiError(400, "pages", f"Choose pages from 1 to {count}.")
        chosen.update(range(start, end + 1))
    return sorted(chosen)


def _sides(pages, layout, repeat):
    """Each row describes one face, from the upper left across then down."""
    if layout == "booklet":
        pages += [None] * (-len(pages) % 4)
        for i in range(0, len(pages) // 2, 2):
            yield [pages[-1-i], pages[i]]
            yield [pages[i+1], pages[-2-i]]
    elif layout == "cut":
        for page in pages:
            yield [page] * repeat
    else:
        size = {"two": 2, "four": 4}.get(layout, 1)
        for i in range(0, len(pages), size):
            yield pages[i:i+size]


def _place(sheet, page, x, y, width, height):
    from pypdf import Transformation
    box = page.cropbox
    transform = Transformation().translate(-float(box.left), -float(box.bottom))
    w, h = float(box.width), float(box.height)
    # Rotate inside the cell, without turning the other pages on this sheet.
    if page.rotation:
        dx, dy = {90: (0, w), 180: (w, h), 270: (h, 0)}[page.rotation % 360]
        transform = transform.rotate(-page.rotation).translate(dx, dy)
        if page.rotation % 180:
            w, h = h, w
    scale = min(width / w, height / h)
    sheet.merge_transformed_page(page, transform.scale(scale).translate(
        x + (width - scale * w) / 2, y + (height - scale * h) / 2))


def _guides(sheet, vertical, horizontal):
    from pypdf.generic import DecodedStreamObject
    w, h = sheet.mediabox.width, sheet.mediabox.height
    lines = ["q 0.55 G 0.5 w [3 3] 0 d"]
    lines.extend(f"{x:g} 0 m {x:g} {h:g} l S" for x in vertical)
    lines.extend(f"0 {y:g} m {w:g} {y:g} l S" for y in horizontal)
    stream = DecodedStreamObject()
    # A ContentStream with no dictionary keys can still contain drawing commands.
    content = sheet.get_contents()
    stream.set_data((content.get_data() if content is not None else b"") + ("\n" + "\n".join(lines) + "\nQ\n").encode())
    sheet.replace_contents(stream)


def _impose(writer, pages, layout, paper, repeat):
    for side in _sides(pages, layout, repeat):
        w, h = PAPER[paper]
        columns, rows = 1, 1
        if layout == "cut" and repeat == 3:
            rows = 3
        elif layout == "four" or layout == "cut" and repeat == 4:
            columns = rows = 2
        elif layout in ("two", "booklet", "cut"):
            columns = 2
            w, h = h, w
        else:
            page = side[0]
            if (page.cropbox.width > page.cropbox.height) != bool(page.rotation % 180):
                w, h = h, w
        if layout == "poster":
            overlap = 10 * 72 / 25.4
            for top in (True, False):
                for left in (True, False):
                    sheet = writer.add_blank_page(w, h)
                    _place(sheet, side[0], 0 if left else overlap-w, overlap-h if top else 0,
                           2*w-overlap, 2*h-overlap)
                    _guides(sheet, [w-overlap if left else overlap], [overlap if top else h-overlap])
            continue
        sheet = writer.add_blank_page(w, h)
        for i, page in enumerate(side):
            if page is not None:
                _place(sheet, page, i % columns * w / columns, (rows-1-i//columns) * h / rows,
                       w / columns, h / rows)
        if layout == "cut":
            _guides(sheet, [w*i/columns for i in range(1, columns)], [h*i/rows for i in range(1, rows)])


def impose(data, options):
    if not isinstance(options, dict):
        raise ApiError(400, "print", "Print settings are missing.")
    pages = options.get("pages", "all")
    paper = options.get("paper", "A4")
    marks = options.get("marks", True)
    if not isinstance(pages, str) or not isinstance(paper, str) or paper not in PAPER or not isinstance(marks, bool):
        raise ApiError(400, "print", "Check the print settings.")
    layout = options.get("layout", "normal")
    repeat = options.get("repeat", 2)
    if layout not in ("normal", "two", "four", "booklet", "cut", "poster") or not isinstance(repeat, int) or repeat not in (2, 3, 4):
        raise ApiError(400, "layout", "Check the page layout.")
    try:
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import ArrayObject, NameObject

        source = PdfReader(BytesIO(data))
        writer = PdfWriter()
        selected = []
        for number in _numbers("all" if pages == "marked" else pages, len(source.pages)):
            page = source.pages[number - 1]
            notes = page.get("/Annots")
            annotations = notes.get_object() if notes else []
            if pages == "marked" and not any(a.get_object().get("/Subtype") in MARKS for a in annotations):
                continue
            # Links can pull unselected destination pages into the output.
            page[NameObject("/Annots")] = ArrayObject(
                a for a in annotations if a.get_object().get("/Subtype") not in {"/Link", "/Popup"}
                and (marks or a.get_object().get("/Subtype") not in MARKS))
            selected.append(page)
        _impose(writer, selected, layout, paper, repeat)
        if not writer.pages:
            raise ApiError(400, "pages", "No pages with marks.")
        output = BytesIO()
        writer.write(output)
        return output.getvalue()
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError(422, "print", "Could not prepare this PDF for printing.") from exc
