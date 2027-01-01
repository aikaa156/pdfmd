"""Crops use fractions of the unrotated visible box from its top left."""

from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject, RectangleObject, StreamObject

PAPER = {"A4": (210 * 72 / 25.4, 297 * 72 / 25.4), "Letter": (612, 792)}


def valid(item):
    if not isinstance(item, dict) or item.keys() - {"crop", "paper"}:
        return False
    if "paper" in item and (not isinstance(item["paper"], str) or item["paper"] not in PAPER):
        return False
    if "crop" not in item:
        return True
    box = item["crop"]
    return (isinstance(box, list) and len(box) == 4
            and all(type(n) in (int, float) and 0 <= n <= 1 for n in box)
            and box[0] < box[2] and box[1] < box[3])


def fit(page, item):
    if "crop" in item:
        x, y, right, bottom = item["crop"]
        box = page.cropbox
        w, h = float(box.width), float(box.height)
        left, top = float(box.left), float(box.top)
        page.cropbox = RectangleObject((left + x * w, top - bottom * h, left + right * w, top - y * h))
    if "paper" not in item:
        return
    if page.get("/Annots"):
        raise ValueError("Resizing would move annotations away from their targets.")
    width, height = PAPER[item["paper"]]
    if page.rotation % 180:
        width, height = height, width
    box = page.cropbox
    w, h = float(box.width), float(box.height)
    if w <= 0 or h <= 0:
        raise ValueError("Empty page box.")
    scale = min(width / w, height / h)
    x, y = float(box.left), float(box.bottom)
    content = page.raw_get("/Contents") if "/Contents" in page else None
    parts = content.get_object() if content is not None else None
    if isinstance(parts, (ArrayObject, StreamObject)):
        # Pages can share one text, so it stays as it is, between two small ones of this page's own.
        # A larger paper box must not uncover marks outside an existing crop.
        begin, end = DecodedStreamObject(), DecodedStreamObject()
        begin.set_data((f"q {scale:.7f} 0 0 {scale:.7f} {(width - w * scale) / 2 - x * scale:.7f} {(height - h * scale) / 2 - y * scale:.7f} cm\n"
                        f"{x:.7f} {y:.7f} {w:.7f} {h:.7f} re W n q\n").encode("ascii"))
        end.set_data(b"\nQ Q\n")
        add = page.indirect_reference.pdf._add_object
        page[NameObject("/Contents")] = ArrayObject([add(begin), *(parts if isinstance(parts, ArrayObject) else [content]), add(end)])
    for key in ("/TrimBox", "/ArtBox", "/BleedBox", "/UserUnit"):
        page.pop(NameObject(key), None)
    page.mediabox = RectangleObject((0, 0, width, height))
    page.cropbox = RectangleObject(page.mediabox)
