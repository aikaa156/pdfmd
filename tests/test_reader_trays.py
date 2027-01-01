"""The reader can arrange its own file, but cannot browse its neighbours."""

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from pdfmd_serve import Core

HAS_PYPDF = importlib.util.find_spec("pypdf") is not None


@unittest.skipUnless(HAS_PYPDF, "needs pypdf")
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

    def test_reader_trays_only_take_the_open_pdf_and_private_uploads(self):
        # Even in the reader, the table can rearrange the current file without a project listing.
        from pypdf import PdfReader
        from io import BytesIO
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.core.shares = Path(private.name)
        self.core.build_command = lambda: None
        self.addCleanup(self.core.close)
        call = self.core.handle
        self.assertEqual(call("POST", "/api/outside?name=other.md&tray=1", b"text")[0], 403)
        self.assertEqual(call("POST", "/api/outside?name=x.pdf&tray=1&copy=1", self.source)[0], 403)
        self.assertEqual(call("GET", "/api/outside")[0], 403)
        status, item = call("POST", "/api/outside?name=x.pdf&tray=1", self.source)
        self.assertEqual(status, 201, item)
        trays = [[[self.file.name, 0, 90], [{"upload": item["id"]}, 0, 0]]]
        self.assertEqual(call("POST", "/api/pdf-trays", {"trays": [[["other.pdf", 0, 0]]]})[0], 403)
        status, plan = call("POST", "/api/pdf-trays", {"trays": trays})
        self.assertEqual(status, 200, plan)
        status, answer = call("POST", "/api/pdf-trays", {"trays": trays, "save": True, "checked": plan["checked"]})
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["outputs"], [])
        ident = answer["downloads"][0]["id"]
        status, part = call("GET", "/api/result?id=" + ident)
        self.assertEqual(status, 200)
        with part.file:
            pages = PdfReader(BytesIO(part.file.read())).pages
            self.assertEqual(len(pages), 2)
            self.assertEqual(pages[0].rotation, 90)
        self.assertEqual(call("POST", "/api/result", {"id": ident, "output": "copy.pdf"})[0], 403)
        self.assertEqual(call("DELETE", "/api/outside?id=" + item["id"])[0], 200)
        self.assertEqual(len(list(self.root.iterdir())), 2)
        self.assertEqual(self.file.read_bytes(), self.source)
