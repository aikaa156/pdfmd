"""Place one shared RGBA image per layer. Never import actions from a letterhead."""

import base64
from pypdf.generic import (DecodedStreamObject, DictionaryObject, NameObject, NumberObject)


def decode(layers, count):
    if not isinstance(layers, dict) or layers.keys() - {"mark", "letter"}:
        raise ValueError()
    output = {}
    for kind, value in layers.items():
        if not isinstance(value, list) or len(value) not in (3, 4):
            raise ValueError()
        w, h, data = value[:3]
        if type(w) is not int or type(h) is not int or min(w, h) < 1 or not isinstance(data, str):
            raise ValueError()
        pixels = base64.b64decode(data, validate=True)
        if len(pixels) != w * h * 4:
            raise ValueError()
        pages = value[3] if len(value) == 4 else list(range(count))
        if not isinstance(pages, list) or any(type(n) is not int or not 0 <= n < count for n in pages):
            raise ValueError()
        output[kind] = (w, h, pixels, set(pages))
    return output


def prepare(writer, layers):
    def image(width, height, data, space, mask=None):
        stream = DecodedStreamObject()
        stream.set_data(data)
        stream.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                       NameObject("/Width"): NumberObject(width), NameObject("/Height"): NumberObject(height),
                       NameObject("/BitsPerComponent"): NumberObject(8), NameObject("/ColorSpace"): NameObject(space)})
        if mask is not None:
            stream[NameObject("/SMask")] = mask
        return writer._add_object(stream.flate_encode())

    ready = {}
    for kind, (w, h, pixels, pages) in layers.items():
        alpha = image(w, h, pixels[3::4], "/DeviceGray")
        rgb = bytearray(pixels)
        del rgb[3::4]
        ready[kind] = (w, h, image(w, h, bytes(rgb), "/DeviceRGB", alpha), pages)
    return ready


def paint(page, layers, index):
    box = page.cropbox
    angle = page.rotation % 360
    resources = DictionaryObject(page.get("/Resources", DictionaryObject()).get_object())
    objects = DictionaryObject(resources.get("/XObject", DictionaryObject()).get_object())
    resources[NameObject("/XObject")] = objects
    page[NameObject("/Resources")] = resources
    content = page.get_contents()
    original = content.get_data() if content is not None else b""
    result = DecodedStreamObject()
    parts = {}
    for kind, (w, h, ref, pages) in layers.items():
        if index not in pages:
            continue
        name = "/" + kind.title()
        while name in objects:
            name += "_"
        objects[NameObject(name)] = ref
        if angle % 180:
            w, h = h, w
        scale = min(float(box.width) / w, float(box.height) / h)
        w, h = w * scale, h * scale
        x = float(box.left) + (float(box.width) - w) / 2
        y = float(box.bottom) + (float(box.height) - h) / 2
        matrix = {0: (w, 0, 0, h, x, y), 90: (0, h, -w, 0, x + w, y),
                  180: (-w, 0, 0, -h, x + w, y + h), 270: (0, -h, w, 0, x, y + h)}[angle]
        values = " ".join(f"{n:.7f}" for n in matrix)
        parts[kind] = f"q {values} cm {name} Do Q\n".encode("ascii")
    result.set_data(parts.get("letter", b"") + b"q\n" + original + b"\nQ\n" + parts.get("mark", b""))
    page[NameObject("/Contents")] = page.indirect_reference.pdf._add_object(result.flate_encode())
