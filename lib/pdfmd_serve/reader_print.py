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


def normal(data, options):
    if not isinstance(options, dict):
        raise ApiError(400, "print", "Print settings are missing.")
    pages = options.get("pages", "all")
    paper = options.get("paper", "A4")
    marks = options.get("marks", True)
    if not isinstance(pages, str) or not isinstance(paper, str) or paper not in PAPER or not isinstance(marks, bool):
        raise ApiError(400, "print", "Check the print settings.")
    try:
        from pypdf import PdfReader, PdfWriter, Transformation
        from pypdf.generic import ArrayObject, NameObject

        source = PdfReader(BytesIO(data))
        writer = PdfWriter()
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
            box = page.cropbox
            width, height = PAPER[paper]
            if box.width > box.height:
                width, height = height, width
            scale = min(width / box.width, height / box.height)
            transform = Transformation().translate(-box.left, -box.bottom).scale(scale).translate(
                (width - scale * box.width) / 2, (height - scale * box.height) / 2)
            sheet = writer.add_blank_page(width, height)
            sheet.merge_transformed_page(page, transform)
            if page.rotation:
                sheet.rotate(page.rotation)
        if not writer.pages:
            raise ApiError(400, "pages", "No pages with marks.")
        output = BytesIO()
        writer.write(output)
        return output.getvalue()
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError(422, "print", "Could not prepare this PDF for printing.") from exc
