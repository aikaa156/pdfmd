"""PDF trays: inspect the saved objects as well as the visible pages."""

import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

HAS_PYPDF = importlib.util.find_spec("pypdf") is not None
if HAS_PYPDF:
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject, StreamObject


def document(*words):
    writer = PdfWriter()
    for word in words:
        page = writer.add_blank_page(300, 400)
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf ({word}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    return writer


def data(writer):
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@unittest.skipUnless(HAS_PYPDF, "needs pypdf")
class Trays(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.a, self.b = self.root / "a.pdf", self.root / "b.pdf"
        self.a.write_bytes(data(document("first", "removed-statement", "last")))
        self.b.write_bytes(data(document("middle")))

    def test_no_removed_text_even_in_unreachable_streams(self):
        from pdfmd_trays import compose
        original = self.a.read_bytes()
        result = compose([(self.a, 2, 90), (self.b, 0, 0), (self.a, 0, 0), (self.a, 2, -90)])
        reader = PdfReader(io.BytesIO(result))
        self.assertEqual([p.rotation % 360 for p in reader.pages], [90, 0, 0, 270])
        self.assertEqual([p.get_contents().get_data().split(b"(")[1].split(b")")[0] for p in reader.pages],
                         [b"last", b"middle", b"first", b"last"])
        self.assertNotIn(b"removed-statement", result)
        for number in reader.xref[0]:
            obj = reader.get_object(number)
            if isinstance(obj, StreamObject):
                self.assertNotIn(b"removed-statement", obj.get_data())
        self.assertEqual(self.a.read_bytes(), original)

    def test_links_labels_bookmarks_attachments_and_title(self):
        from pdfmd_trays import compose
        from pypdf.annotations import Link
        a, b = document("first", "last"), document("middle")
        a.add_annotation(0, Link(rect=(0, 0, 20, 20), target_page_index=1))
        a.add_metadata({"/Title": "Long", "/Author": "Club"})
        a.add_attachment("source.md", b"original")
        b.add_attachment("source.md", b"second")
        a.set_page_label(0, 1, style="/r")
        a.add_outline_item("Last", 1)
        a.add_outline_item("Start", 0)
        b.add_outline_item("Middle", 0)
        self.a.write_bytes(data(a))
        self.b.write_bytes(data(b))
        reader = PdfReader(io.BytesIO(compose([(self.a, 0, 0), (self.b, 0, 0), (self.a, 1, 0)])))
        self.assertEqual(reader.pages[0]["/Annots"][0].get_object()["/Dest"][0], reader.pages[2].indirect_reference)
        self.assertEqual(reader.page_labels, ["i", "1", "ii"])
        self.assertEqual([item.title for item in reader.outline], ["Start", "Middle", "Last"])
        self.assertEqual([reader.get_destination_page_number(item) for item in reader.outline], [0, 1, 2])
        self.assertEqual((reader.metadata.title, reader.metadata.author), ("Long", "Club"))
        self.assertCountEqual(reader.attachments["source.md"], [b"original", b"second"])

    def test_two_forms_keep_independent_values(self):
        from pdfmd_trays import compose
        from pypdf.generic import ArrayObject, DictionaryObject, NumberObject, TextStringObject
        for path, value in ((self.a, "one"), (self.b, "two")):
            w = document("form")
            field = DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Widget"),
                NameObject("/FT"): NameObject("/Tx"), NameObject("/T"): TextStringObject("name"),
                NameObject("/Rect"): ArrayObject([NumberObject(n) for n in (10, 20, 80, 50)]),
                NameObject("/V"): TextStringObject(value), NameObject("/P"): w.pages[0].indirect_reference})
            fields = ArrayObject([w._add_object(field)])
            w.pages[0][NameObject("/Annots")] = fields
            w.root_object[NameObject("/AcroForm")] = DictionaryObject({NameObject("/Fields"): fields})
            path.write_bytes(data(w))
        reader = PdfReader(io.BytesIO(compose([(self.a, 0, 0), (self.b, 0, 0)])))
        self.assertCountEqual(reader.get_form_text_fields().values(), ["one", "two"])
