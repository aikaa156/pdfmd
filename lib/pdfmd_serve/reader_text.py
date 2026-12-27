"""Printable FreeText. Store Unicode text and a portable appearance drawn with the user's own font."""
from __future__ import annotations

import base64
import binascii
from io import BytesIO
from math import isfinite
from pathlib import Path

from .core import ApiError

# Default upper bound on text annotations in one save request (override via append_text(..., max_boxes=N)).
MAX_TEXT_BOXES = 500


def font_file():
    import pdfmd_inkmd
    return Path(pdfmd_inkmd.__file__).parent / "assets/fonts/DejaVuSans.ttf"


def existing_program(reader, data, program):
    """Reuse a prior font stream only when the indexed bytes match our own compressed font."""
    if program._data not in data:
        return None
    # The object can outlive the last note using it, e.g. after an edit and deletion.
    # Scan indexed objects directly rather than assuming a fixed byte distance from the object header.
    for number in reader.xref.get(0, {}):
        if not number:
            continue
        candidate = reader.get_object(number)
        if (getattr(candidate, "_data", None) == program._data and
                candidate.get("/Filter") == "/FlateDecode" and "/DecodeParms" not in candidate and
                candidate.get("/Length1") == program["/Length1"]):
            return number
    return None


def note_font(writer, boxes, data):
    """Adapt the inkmd font writer's five PDF objects to this incremental revision."""
    from pdfmd_inkmd.cidfont import emit_embedded_font
    from pdfmd_inkmd.truetype import TrueTypeFont
    from pypdf.generic import read_object, IndirectObject

    class Objects:
        def add_object(self, body):
            obj = read_object(BytesIO(body), writer)
            if "/Length1" in obj:
                found = existing_program(writer._reader, data, obj)
                if found:
                    return found
            return writer._add_object(obj).idnum

    raw = font_file().read_bytes()
    font = TrueTypeFont(raw)
    points = {ord(c) for box in boxes for c in box["text"] if c not in "\r\n"}
    ids = emit_embedded_font(Objects(), font, raw, points, "DejaVuSans")
    return font, IndirectObject(ids.type0, 0, writer)


def note_styles(data):
    """Only the style fields PDF.js doesn't reliably expose, indexed by annotation reference."""
    import re
    from pypdf import PdfReader

    styles = {}
    if b"/ColophonFont" not in data:
        return styles
    try:
        for page in PdfReader(BytesIO(data)).pages:
            for ref in (page["/Annots"] if "/Annots" in page else ()):
                note = ref.get_object()
                if not hasattr(ref, "idnum") or "/ColophonFont" not in note:
                    continue
                font = str(note["/ColophonFont"])
                color = str(note.get("/ColophonColor", "#1668dc"))
                if not re.fullmatch(r"[^\x00-\x1f\"\\]{1,128}", font) or not re.fullmatch("#[a-fA-F0-9]{6}", color):
                    continue
                styles[f"{ref.idnum}R"] = dict(font=font, color=color,
                                               size=max(4, min(200, float(note.get("/ColophonSize", 14)))),
                                               opacity=max(0, min(1, float(note.get("/CA", 1)))))
    except Exception:
        # A broken optional style must not stop the viewer opening a readable document.
        pass
    return styles


def append_text(data: bytes, boxes: list, *, max_boxes: int = MAX_TEXT_BOXES) -> bytes:
    try:
        from pypdf import PdfWriter
        from pypdf.generic import (ArrayObject, BooleanObject, DecodedStreamObject, DictionaryObject, FloatObject,
                                   NameObject, NumberObject, TextStringObject)
    except ImportError as exc:
        raise ApiError(500, "reader_text", f"Missing PDF text dependency ({exc.name or exc}). The PDF is unchanged.") from exc

    def dictionary(**items):
        return DictionaryObject({NameObject("/" + k): v for k, v in items.items()})

    def name(text):
        return NameObject("/" + text)

    def vector(values):
        return ArrayObject([FloatObject(x) for x in values])

    def stream(content, **items):
        obj = DecodedStreamObject()
        obj.set_data(content)
        obj.update(dictionary(**items))
        return writer._add_object(obj.flate_encode())

    def number(value, low, high):
        if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
            raise ValueError()
        return float(value)

    try:
        if not isinstance(boxes, list) or not boxes or (max_boxes > 0 and len(boxes) > max_boxes):
            raise ValueError("invalid textBoxes list")
        writer = PdfWriter(BytesIO(data), incremental=True)
        from pdfmd_inkmd.cidfont import show_text_cid_hex
        font_data, reference = note_font(writer, boxes, data)
        for box in boxes:
            page = box["page"]
            text, font = box["text"], box["font"]
            if (type(page) is not int or not 0 <= page < len(writer.pages) or
                    not isinstance(text, str) or not 0 < len(text) <= 4000 or
                    not isinstance(font, str) or len(font) > 128):
                raise ValueError()
            size = number(box["size"], 4, 200)
            opacity = number(box["opacity"], 0, 1)
            x, y, right, top = [number(v, -1e7, 1e7) for v in box["quads"][0]]
            w, h = number(right - x, .01, 1e5), number(top - y, .01, 1e5)
            iw, ih = box["pixels"]
            mask = base64.b64decode(box["mask"], validate=True)
            if (type(iw) is not int or type(ih) is not int or not 0 < iw <= 8192 or
                    not 0 < ih <= 8192 or len(mask) != ((iw + 7) // 8) * ih):
                raise ValueError()
            red, green, blue = bytes.fromhex(box["color"][1:])
            rgb = [v / 255 for v in (red, green, blue)]
            paint = " ".join(f"{v:.6f}" for v in rgb) + " rg"
            resources = dictionary(Font=dictionary(Note=reference),
                                   ExtGState=dictionary(Alpha=dictionary(ca=FloatObject(opacity))))
            lines = box.get("lines", text.split("\n"))
            if not isinstance(lines, list) or not lines or "".join(lines) != text.replace("\n", ""):
                raise ValueError()
            if font == "DejaVu Sans" and all(font_data.glyph_id(ord(ch)) for line in lines for ch in line):
                commands = [f"q /Alpha gs {paint} BT /Note {size:g} Tf {size * 1.35:g} TL 3 {h-size-3:g} Td"]
                for line in lines:
                    commands.append(show_text_cid_hex(font_data, line).decode("ascii") + " T*")
                content = " ".join(commands) + " ET Q"
            else:
                # Preserve a locally chosen face without redistributing the user's font files.
                image = stream(mask, Type=name("XObject"), Subtype=name("Image"), Width=NumberObject(iw),
                               Height=NumberObject(ih), ImageMask=BooleanObject(True), BitsPerComponent=NumberObject(1))
                resources[name("XObject")] = dictionary(Text=image)
                content = f"q /Alpha gs {paint} {w:.6f} 0 0 {h:.6f} 0 0 cm /Text Do Q"
            form = stream(content.encode("ascii"), Type=name("XObject"), Subtype=name("Form"),
                          BBox=vector([0, 0, w, h]), Resources=resources)
            annotation = dictionary(Type=name("Annot"), Subtype=name("FreeText"), Rect=vector([x, y, right, top]),
                                    F=NumberObject(4), Contents=TextStringObject(text), CA=FloatObject(opacity),
                                    DA=TextStringObject(f"/Note {size:g} Tf {paint}"), AP=dictionary(N=form),
                                    ColophonFont=TextStringObject(font), ColophonSize=FloatObject(size),
                                    ColophonColor=TextStringObject(box["color"]), Border=vector([0, 0, 0]))
            writer.add_annotation(page, annotation)
        # PDF.js allocates the next id from the last indexed object. An unindexed
        # cross-reference stream can then collide with a later ink annotation.
        # End the text revision with a classic table, which takes no object id.
        result = BytesIO()
        result.write(data)
        result.write(b"\n")
        offsets = []
        for ref in writer.list_objects_in_increment():
            offsets.append((ref.idnum, ref.generation, result.tell()))
            result.write(f"{ref.idnum} {ref.generation} obj\n".encode())
            ref.get_object().write_to_stream(result)
            result.write(b"\nendobj\n")
        start = result.tell()
        result.write(b"xref\n")
        for num, gen, position in offsets:
            result.write(f"{num} 1\n{position:010d} {gen:05d} n \n".encode())
        trailer = dictionary(Size=NumberObject(len(writer._objects) + 1),
                             Root=writer.root_object.indirect_reference,
                             Prev=NumberObject(writer._reader._startxref))
        for key in ("/Info", "/ID"):
            if key in writer._reader.trailer:
                trailer[NameObject(key)] = writer._reader.trailer.raw_get(key)
        result.write(b"trailer\n")
        trailer.write_to_stream(result)
        result.write(f"\nstartxref\n{start}\n%%EOF\n".encode())
        return result.getvalue()
    except (ValueError, KeyError, TypeError, IndexError, binascii.Error) as exc:
        raise ApiError(400, "reader_text", "The text boxes could not be saved. The PDF is unchanged.") from exc
    except ImportError as exc:
        raise ApiError(500, "reader_text", f"Missing PDF text dependency ({exc.name or exc}). The PDF is unchanged.") from exc
    except Exception as exc:
        raise ApiError(500, "reader_text", f"Unexpected error saving text boxes ({type(exc).__name__}). The PDF is unchanged.") from exc
