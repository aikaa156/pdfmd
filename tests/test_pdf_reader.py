"""Direct PDF windows keep the rest of the project out of reach."""
import base64
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from pdfmd_serve import Core
from pdfmd_serve.core import ApiError

HAS_PYPDF = importlib.util.find_spec("pypdf") is not None


class Reader(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = (Path(__file__).resolve().parents[1] / "gui/web/fixtures/report.pdf").read_bytes()
        self.file = self.root / "Сынақ & 1.PDF"
        self.file.write_bytes(self.source)
        (self.root / "other.pdf").write_bytes(self.source)
        self.core = Core(self.root)
        self.core.reader_file = self.file.name

    def test_the_windows_window_offers_to_open_a_pdf(self):
        win = Path(__file__).resolve().parents[1] / "gui/win"
        self.assertIn("Open PDF", (win / "Sources/Window/MainWindow.xaml").read_text(encoding="utf8"))

    @unittest.skipUnless(HAS_PYPDF, "needs pypdf")
    def test_print_selection_and_pending_marks_leave_the_source_alone(self):
        from io import BytesIO
        from urllib.parse import quote
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(200, 300)
        writer.add_page(PdfReader(self.file).pages[0])
        writer.add_blank_page(300, 200)
        writer.write(str(self.file))
        original = self.file.read_bytes()
        _, state = self.core.handle("GET", "/api/pdf?path=" + quote(self.file.name))
        note = dict(page=1, text="Pending", font="Georgia", size=14, opacity=.75,
                    color="#bf203a", pixels=[8, 8], mask=base64.b64encode(bytes(8)).decode(),
                    quads=[[24, 24, 96, 48]])
        payload = dict(path=self.file.name, hash=state["hash"], keep=len(original), tail="",
                       textBoxes=[note], exportOnly=True)

        def snapshot(**options):
            status, reply = self.core.handle("PUT", "/api/pdf", dict(payload, printOptions=options))
            self.assertEqual(status, 200, reply.get("message"))
            return PdfReader(BytesIO(base64.b64decode(reply["copy"]))).pages

        marked = snapshot(pages="marked", paper="Letter")
        self.assertEqual(len(marked), 1)
        self.assertEqual(list(marked[0].mediabox), [0, 0, 612, 792])
        self.assertEqual(marked[0]["/Annots"][-1].get_object()["/Contents"], "Pending")
        self.assertTrue(marked[0].extract_text().strip())
        plain = snapshot(pages="2", marks=False)
        self.assertFalse(any(a.get_object().get("/Contents") == "Pending" for a in plain[0].get("/Annots", [])))
        self.assertAlmostEqual(float(plain[0].mediabox.width), 595.28, places=1)
        selected = snapshot(pages="1-2, 3")
        self.assertGreater(selected[2].mediabox.width, selected[2].mediabox.height)
        for invalid in ("", "0", "1,4", "3-1", "1,,2", "1-999999999", True):
            self.assertEqual(self.core.handle("PUT", "/api/pdf", dict(payload, printOptions={"pages": invalid}))[0], 400)
        self.assertEqual(self.core.handle("PUT", "/api/pdf", dict(payload, printOptions={}, exportOnly=False))[0], 400)
        self.assertEqual(self.file.read_bytes(), original)

    @unittest.skipUnless(HAS_PYPDF, "needs pypdf")
    def test_print_sides_keep_page_order_and_pad_after_selection(self):
        from io import BytesIO
        from pypdf import PdfReader, PdfWriter
        from pypdf.generic import ArrayObject, DictionaryObject, NameObject, RectangleObject, TextStringObject
        from pdfmd_serve.reader_print import impose

        source = PdfWriter()
        for n in range(1, 9):
            page = source.add_blank_page(200, 300)
            note = DictionaryObject({NameObject("/Subtype"): NameObject("/FreeText"),
                                     NameObject("/Contents"): TextStringObject(str(n)),
                                     NameObject("/Rect"): RectangleObject([30, 80, 40, 90])})
            page[NameObject("/Annots")] = ArrayObject([source._add_object(note)])
        stream = BytesIO()
        source.write(stream)

        def sides(layout, **opts):
            data = impose(stream.getvalue(), dict(layout=layout, **opts))
            return PdfReader(BytesIO(data)).pages

        def order(sheets):
            return ["".join(a.get_object()["/Contents"] for a in sheet.get("/Annots", [])) for sheet in sheets]

        two = sides("two", pages="1-5")
        self.assertEqual(order(two), ["12", "34", "5"])
        self.assertGreater(two[0].mediabox.width, two[0].mediabox.height)
        four = sides("four")
        self.assertEqual(order(four), ["1234", "5678"])
        cells = [a.get_object()["/Rect"] for a in four[0]["/Annots"]]
        self.assertLess(cells[0][0], cells[1][0])
        self.assertGreater(cells[0][1], cells[2][1])
        self.assertEqual(order(sides("booklet")), ["81", "27", "63", "45"])
        self.assertEqual(order(sides("booklet", pages="2,4,6")), ["2", "46"])
        for n in (2, 3, 4):
            cut = sides("cut", pages="2", repeat=n)
            self.assertEqual(order(cut), ["2" * n])
            self.assertIn(b" d", cut[0].get_contents().get_data())
        tiles = sides("poster", pages="1")
        self.assertEqual(len(tiles), 4)
        self.assertIn(b" d", tiles[0].get_contents().get_data())
        with self.assertRaises(ApiError):
            sides("cut", repeat=1000)
        with self.assertRaises(ApiError):
            sides("unknown")

    @unittest.skipUnless(HAS_PYPDF, "needs pypdf")
    def test_guides_keep_the_underlying_page_content(self):
        from io import BytesIO
        from pypdf import PdfReader
        from pdfmd_serve.reader_print import impose

        original = PdfReader(BytesIO(self.source)).pages[0].extract_text().split()[0]
        for layout, copies in (("cut", 2), ("cut", 3), ("cut", 4), ("poster", 2)):
            with self.subTest(layout=layout, copies=copies):
                data = impose(self.source, dict(layout=layout, repeat=copies, pages="1"))
                for page in PdfReader(BytesIO(data)).pages:
                    self.assertIn(b" d", page.get_contents().get_data())
                    self.assertIn(original, page.extract_text())

    def test_scope(self):
        for method, target in (("GET", "/api/project"), ("PUT", "/api/file"), ("POST", "/api/build"),
                               ("GET", "/api/pdf?path=other.pdf"), ("POST", "/api/pdf")):
            self.assertEqual(self.core.handle(method, target, {})[0], 403, target)
        with self.assertRaises(ApiError) as caught:
            self.core.raw({"path": "other.pdf"})
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(Core(self.root).handle("GET", "/api/project")[0], 200)

    @unittest.skipUnless(HAS_PYPDF, "needs pypdf")
    def test_embedded_font_and_kazakh_text(self):
        from io import BytesIO
        from pypdf import PdfReader
        from pdfmd_serve.reader_text import append_text
        text = "Әә Ғғ Ққ Ңң Өө Ұұ Үү Һһ Іі ёЯ"
        box = dict(page=0, text=text, font="DejaVu Sans", size=14, opacity=.75, color="#1668dc",
                   pixels=[8, 8], mask=base64.b64encode(bytes(8)).decode(), quads=[[24, 24, 380, 52]])
        first = append_text(self.source, [box, box])
        second = append_text(first, [dict(box, text="Another note №2")])
        self.assertLess(len(second) - len(first), 32000, "Do not embed the same font program twice")
        doc = PdfReader(BytesIO(second))
        notes = [a.get_object() for a in doc.pages[0]["/Annots"][:2]]
        appearance = notes[0]["/AP"]["/N"]
        self.assertIn(b"Tj", appearance.get_data())
        font = appearance["/Resources"]["/Font"]["/Note"]
        self.assertEqual(font["/Subtype"], "/Type0")
        self.assertEqual(notes[1]["/AP"]["/N"]["/Resources"]["/Font"]["/Note"].indirect_reference,
                         font.indirect_reference)
        descriptor = font["/DescendantFonts"][0].get_object()["/FontDescriptor"]
        latest = doc.pages[0]["/Annots"][-1].get_object()["/AP"]["/N"]["/Resources"]["/Font"]["/Note"]
        self.assertEqual(latest["/DescendantFonts"][0].get_object()["/FontDescriptor"]["/FontFile2"].indirect_reference,
                         descriptor["/FontFile2"].indirect_reference)
        self.assertTrue(descriptor["/FontFile2"].get_data().startswith(b"\x00\x01"))
        for char in text.replace(" ", ""):
            self.assertIn(f"<{ord(char):04X}>".encode(), font["/ToUnicode"].get_data())
        self.assertEqual(notes[0]["/Contents"], text)

    @unittest.skipUnless(HAS_PYPDF, "needs pypdf")
    def test_text_appearance_conflicts_and_undo(self):
        from pypdf import PdfReader
        from urllib.parse import quote
        status, result = self.core.handle("GET", "/api/pdf?path=" + quote(self.file.name))
        self.assertEqual(status, 200)
        box = dict(page=0, text="Қазақша мәтін\nТест", font="Georgia", size=14, opacity=.75,
                   color="#bf203a", pixels=[8, 8], mask=base64.b64encode(bytes(8)).decode(),
                   quads=[[24, 24, 96, 48]])
        payload = dict(path=self.file.name, hash=result["hash"], keep=len(self.source), tail="", textBoxes=[box])
        status, saved = self.core.handle("PUT", "/api/pdf", payload)
        self.assertEqual(status, 200, saved)
        self.assertTrue(self.file.read_bytes().startswith(self.source))
        mark = PdfReader(self.file).pages[0]["/Annots"][-1].get_object()
        self.assertEqual(mark["/Subtype"], "/FreeText")
        self.assertEqual(mark["/Contents"], box["text"])
        self.assertEqual(mark["/ColophonFont"], "Georgia")
        self.assertEqual(mark["/CA"], .75)
        _, reopened = self.core.handle("GET", "/api/pdf?path=" + quote(self.file.name))
        self.assertEqual(reopened.get("noteStyles", {}).get(str(mark.indirect_reference.idnum) + "R"),
                         {"font": "Georgia", "color": "#bf203a", "size": 14, "opacity": .75})
        self.assertTrue(mark["/AP"]["/N"].get_data())
        self.assertEqual(self.core.handle("PUT", "/api/pdf", payload)[0], 409)
        payload.update(hash=saved["hash"], textBoxes=[])
        self.assertEqual(self.core.handle("PUT", "/api/pdf", payload)[0], 200)
        self.assertEqual(self.file.read_bytes(), self.source)

    @unittest.skipUnless(HAS_PYPDF, "needs pypdf")
    def test_reader_text_limits_and_error_status(self):
        from unittest import mock
        from pdfmd_serve.reader_text import append_text
        box = dict(page=0, text="Hello", font="DejaVu Sans", size=14, opacity=1.0, color="#1668dc",
                   pixels=[8, 8], mask=base64.b64encode(bytes(8)).decode(), quads=[[24, 24, 120, 48]])
        with self.assertRaises(ApiError) as over:
            append_text(self.source, [box, box], max_boxes=1)
        self.assertEqual(over.exception.status, 400)
        with self.assertRaises(ApiError) as empty:
            append_text(self.source, [])
        self.assertEqual(empty.exception.status, 400)
        with mock.patch("pdfmd_serve.reader_text.font_file", side_effect=ImportError("no pdfmd_pdffont")):
            with self.assertRaises(ApiError) as missing:
                append_text(self.source, [box])
        self.assertEqual(missing.exception.status, 500)
        source = (Path(__file__).resolve().parents[1] / "lib/pdfmd_serve/reader_text.py").read_text(encoding="utf-8")
        self.assertNotIn("pdfmd_inkmd", source)

    def test_windows_reader_hardening_guards(self):
        root = Path(__file__).resolve().parents[1]
        hub = (root / "gui/win/Sources/App/ReaderHub.cs").read_text(encoding="utf-8")
        self.assertIn("SHA256", hub)
        self.assertNotIn("GetHashCode()", hub)
        save_as = (root / "gui/win/Sources/Window/MainWindow.SaveAs.cs").read_text(encoding="utf-8")
        self.assertLess(save_as.index("OpenFolderAsync"), save_as.index("switched = true"))
        portable = (root / "gui/portable/Portable.cs").read_text(encoding="utf-8")
        self.assertIn("QuoteArgument", portable)
        self.assertNotIn("Drop one PDF at a time", portable)
        notes_js = (root / "gui/web/js/reader-notes.js").read_text(encoding="utf-8")
        self.assertIn("cleanFont", notes_js)
