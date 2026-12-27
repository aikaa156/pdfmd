"""Printable FreeText. Store Unicode text and a portable appearance drawn with the user's own font."""
from __future__ import annotations

import base64
from io import BytesIO
from math import isfinite

from .core import ApiError


def append_text(data: bytes, boxes: list) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, BooleanObject, DecodedStreamObject, DictionaryObject, FloatObject,
                               NameObject, NumberObject, TextStringObject)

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
        if not isinstance(boxes, list):
            raise ValueError()
        writer = PdfWriter(BytesIO(data), incremental=True)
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
            image = stream(mask, Type=name("XObject"), Subtype=name("Image"), Width=NumberObject(iw),
                           Height=NumberObject(ih), ImageMask=BooleanObject(True), BitsPerComponent=NumberObject(1))
            resources = dictionary(XObject=dictionary(Text=image),
                                   ExtGState=dictionary(Alpha=dictionary(ca=FloatObject(opacity))))
            content = f"q /Alpha gs {paint} {w:.6f} 0 0 {h:.6f} 0 0 cm /Text Do Q"
            form = stream(content.encode("ascii"), Type=name("XObject"), Subtype=name("Form"),
                          BBox=vector([0, 0, w, h]), Resources=resources)
            annotation = dictionary(Type=name("Annot"), Subtype=name("FreeText"), Rect=vector([x, y, right, top]),
                                    F=NumberObject(4), Contents=TextStringObject(text), CA=FloatObject(opacity),
                                    DA=TextStringObject(f"/Helv {size:g} Tf {paint}"), AP=dictionary(N=form),
                                    ColophonFont=TextStringObject(font), Border=vector([0, 0, 0]))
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
    except Exception as exc:
        raise ApiError(400, "reader_text", "The text boxes could not be saved. The PDF is unchanged.") from exc
