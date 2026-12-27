"""Direct PDF windows keep the rest of the project out of reach."""
import base64
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from pdfmd_serve import Core
from pdfmd_serve.core import ApiError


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

    def test_windows_offers_pdf_opening_without_changing_defaults(self):
        win = Path(__file__).resolve().parents[1] / "gui/win"
        self.assertIn("Open PDF", (win / "Sources/Window/MainWindow.xaml").read_text(encoding="utf8"))
        setup = (win / "installer/colophon.iss").read_text(encoding="utf8")
        self.assertIn(r".pdf\OpenWithProgids", setup)
        self.assertNotIn("UserChoice", setup)

    def test_scope(self):
        for method, target in (("GET", "/api/project"), ("PUT", "/api/file"), ("POST", "/api/build"),
                               ("GET", "/api/pdf?path=other.pdf"), ("POST", "/api/pdf")):
            self.assertEqual(self.core.handle(method, target, {})[0], 403, target)
        with self.assertRaises(ApiError) as caught:
            self.core.raw({"path": "other.pdf"})
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(Core(self.root).handle("GET", "/api/project")[0], 200)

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
