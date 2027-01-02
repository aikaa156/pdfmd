"""Unit tests for the standalone `pdfmd_pdffont` TrueType/CIDFont embedder."""

from __future__ import annotations

import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import pdfmd_pdffont  # noqa: E402


class _RecordingWriter:
    def __init__(self) -> None:
        self.objects: list[bytes] = []

    def add_object(self, body: bytes) -> int:
        self.objects.append(body)
        return len(self.objects)


class PdfFontTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.font_path = pdfmd_pdffont.default_font_file()
        cls.raw = cls.font_path.read_bytes()
        cls.font = pdfmd_pdffont.TrueTypeFont(cls.raw)

    def test_bundled_font_and_licence_exist(self):
        self.assertTrue(self.font_path.is_file())
        self.assertTrue((self.font_path.parent / "DejaVuSans-LICENSE.txt").is_file())
        self.assertGreater(self.font.units_per_em, 0)
        self.assertGreater(self.font.num_glyphs, 100)

    def test_latin_cyrillic_and_kazakh_glyphs_map_and_encode(self):
        sample = "Hello Әә Ғғ Ққ Ңң Өө Ұұ Үү Һһ Іі №2"
        for ch in sample:
            self.assertGreater(self.font.glyph_id(ord(ch)), 0, ch)
        encoded = pdfmd_pdffont.show_text_cid_hex(self.font, sample)
        self.assertTrue(encoded.startswith(b"<") and encoded.endswith(b"> Tj"))
        self.assertEqual(len(encoded) - 5, len(sample) * 4)

    def test_emit_embedded_font_is_deterministic_and_round_trips_tounicode(self):
        first_writer = _RecordingWriter()
        second_writer = _RecordingWriter()
        text_a = {ord(c) for c in "Қазақша 123"}
        text_b = set(reversed(sorted(text_a)))
        ids_a = pdfmd_pdffont.emit_embedded_font(first_writer, self.font, self.raw, text_a, "DejaVuSans")
        ids_b = pdfmd_pdffont.emit_embedded_font(second_writer, self.font, self.raw, text_b, "DejaVuSans")
        self.assertEqual(ids_a, ids_b)
        self.assertEqual(first_writer.objects, second_writer.objects)

        tounicode_raw = first_writer.objects[ids_a.tounicode - 1]
        stream = tounicode_raw.split(b"stream\n", 1)[1].rsplit(b"\nendstream", 1)[0]
        cmap = zlib.decompress(stream).decode("ascii")
        self.assertIn("begincmap", cmap)
        self.assertIn("<049A>", cmap)  # U+049A Қ

    def test_malformed_font_raises_typed_error(self):
        for bad in (b"", b"OTTO" + b"\x00" * 32, b"\x00\x01\x00\x00" + b"\x00" * 8):
            with self.subTest(bad=bad[:4]):
                with self.assertRaises(pdfmd_pdffont.TrueTypeFontError):
                    pdfmd_pdffont.TrueTypeFont(bad)


if __name__ == "__main__":
    unittest.main()
