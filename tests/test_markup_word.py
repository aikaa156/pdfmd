"""v3.29.28: universal markup in Word. Centred text, highlighted text and landscape pages are written into the .docx: Pandoc makes a
`custom-style` without any formatting and a raw section break as it was written, and pdfmd_office finishes both."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from cache_support import cache_env  # noqa: E402

import pdfmd  # noqa: E402
from pandoc_support import WORD, office_markup  # noqa: E402
from pdfmd_office import docx_post  # noqa: E402

PANDOC = shutil.which("pandoc")
SOFFICE = pdfmd.resolve_soffice()

PORTRAIT = '<w:p><w:pPr><w:sectPr w:rsidR="00D0F001" /></w:pPr></w:p>'
LANDSCAPE = '<w:p><w:pPr><w:sectPr w:rsidR="00D0F002" /></w:pPr></w:p>'
FINAL = ('<w:sectPr><w:footerReference w:type="default" r:id="rId9"/><w:pgSz w:w="11906" w:h="16838"/>'
         '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/>'
         '<w:titlePg/></w:sectPr>')


def page(*parts: str) -> str:
    return "<w:document><w:body>" + "".join(parts) + FINAL + "</w:body></w:document>"


def sections(document: str) -> list[str]:
    return re.findall(r"<w:sectPr\b.*?</w:sectPr>", document, re.S)


def landscape_sections(document: str) -> list[bool]:
    result = []
    for text in sections(document):
        size = re.search(r"<w:pgSz\b[^>]*>", text).group(0)
        result.append(int(re.search(r'w:w="(\d+)"', size).group(1)) > int(re.search(r'w:h="(\d+)"', size).group(1)))
    return result


class Sections(unittest.TestCase):
    def test_a_block_in_the_middle_is_a_portrait_break_then_a_landscape_one(self):
        document, changed = docx_post.sections_markup(page("<w:p>a</w:p>", PORTRAIT, "<w:p>b</w:p>", LANDSCAPE, "<w:p>c</w:p>"))
        self.assertTrue(changed)
        self.assertEqual(landscape_sections(document), [False, True, False])
        first, second, last = sections(document)
        for text in (first, second, last):
            self.assertIn('<w:footerReference w:type="default" r:id="rId9"/>', text)       # the document's own footer, in every section
            self.assertIn('w:left="1440"', text)
        self.assertIn("<w:titlePg/>", first)                                                  # the title page stays the first page's
        self.assertNotIn("<w:titlePg/>", last)
        self.assertIn('w:w="16838" w:h="11906" w:orient="landscape"', second)                 # A4 turned, from the document's own size

    def test_a_block_at_the_start_makes_no_empty_page(self):
        document, _ = docx_post.sections_markup(page(PORTRAIT, "<w:p>b</w:p>", LANDSCAPE, "<w:p>c</w:p>"))
        self.assertEqual(landscape_sections(document), [True, False])
        self.assertEqual(document.count("<w:p><w:pPr><w:sectPr"), 1)

    def test_a_block_at_the_end_makes_no_empty_page(self):
        document, _ = docx_post.sections_markup(page("<w:p>a</w:p>", PORTRAIT, "<w:p>b</w:p>", LANDSCAPE))
        self.assertEqual(landscape_sections(document), [False, True])                        # the last section is the landscape one

    def test_a_block_that_is_the_whole_document(self):
        document, _ = docx_post.sections_markup(page(PORTRAIT, "<w:p>b</w:p>", LANDSCAPE))
        self.assertEqual(landscape_sections(document), [True])
        self.assertIn("<w:titlePg/>", document)

    def test_two_blocks_in_a_row_share_one_section(self):
        document, _ = docx_post.sections_markup(page("<w:p>a</w:p>", PORTRAIT, "<w:p>b</w:p>", LANDSCAPE, PORTRAIT, "<w:p>c</w:p>",
                                                     LANDSCAPE, "<w:p>d</w:p>"))
        self.assertEqual(landscape_sections(document), [False, True, False])
        self.assertIn("<w:p>b</w:p><w:p>c</w:p>", document)

    def test_a_document_without_markers_is_not_touched(self):
        text = page("<w:p>a</w:p>")
        self.assertEqual(docx_post.sections_markup(text), (text, 0))

    def test_a_page_without_a_size_gets_letter(self):
        text = page(PORTRAIT, "<w:p>b</w:p>", LANDSCAPE, "<w:p>c</w:p>").replace('<w:pgSz w:w="11906" w:h="16838"/>', "")
        document, _ = docx_post.sections_markup(text)
        self.assertEqual(landscape_sections(document), [True, False])
        self.assertIn('w:w="15840" w:h="12240"', document)


class Styles(unittest.TestCase):
    STYLES = ('<w:styles><w:style w:type="paragraph" w:customStyle="1" w:styleId="PdfmdCenter"><w:name w:val="PdfmdCenter" />'
              '<w:basedOn w:val="BodyText" /></w:style><w:style w:type="character" w:customStyle="1" w:styleId="PdfmdHighlight">'
              '<w:name w:val="PdfmdHighlight" /></w:style></w:styles>')

    def test_the_formatting_is_written_into_a_style_that_has_none(self):
        styles, changed = docx_post.style_markup(self.STYLES)
        self.assertEqual(changed, 2)
        self.assertIn('<w:pPr><w:jc w:val="center"/></w:pPr>', styles)
        self.assertIn('w:fill="FFFF00"', styles)

    def test_a_style_the_user_formats_is_left_alone(self):
        own = self.STYLES.replace('<w:basedOn w:val="BodyText" />', '<w:basedOn w:val="BodyText" /><w:pPr><w:jc w:val="right"/></w:pPr>')
        styles, changed = docx_post.style_markup(own)
        self.assertEqual(changed, 1)
        self.assertIn('<w:jc w:val="right"/>', styles)
        self.assertNotIn('<w:jc w:val="center"/>', styles)


@unittest.skipUnless(PANDOC, "needs Pandoc")
class Build(unittest.TestCase):
    SOURCE = ("---\ntitle: Word markup\npapersize: a4\n---\n\n# One\n\nPlain text, ==marked words== in it.\n\n::: center\nCentred line.\n:::\n\n"
              "::: landscape\n| a | b |\n|---|---|\n| 1 | 2 |\n:::\n\n# Two\n\nBack in portrait.\n")

    def make(self, folder: str, *extra: str) -> Path:
        root = Path(folder)
        (root / "doc.md").write_text(self.SOURCE, encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "doc.md", "-o", "doc.docx", "--markup", "center", "highlight",
                               "landscape", *extra], cwd=root, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "PDFMD_CONFIG": "", "PDFMD_NO_PROMPT": "1",
                                   **cache_env(root / "cache"), "XDG_CONFIG_HOME": str(root / "config"), "APPDATA": str(root / "config")})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("not applied", done.stdout + done.stderr)
        return root / "doc.docx"

    def test_the_file_carries_the_formatting(self):
        with tempfile.TemporaryDirectory(prefix="pdfmd-word-markup-") as folder:
            with zipfile.ZipFile(self.make(folder)) as archive:
                styles = archive.read("word/styles.xml").decode("utf-8")
                document = archive.read("word/document.xml").decode("utf-8")
        self.assertRegex(styles, r'w:styleId="PdfmdCenter".*?<w:jc w:val="center"/>')
        self.assertRegex(styles, r'w:styleId="PdfmdHighlight".*?<w:shd [^>]*w:fill="FFFF00"')
        self.assertEqual(landscape_sections(document), [False, True, False])

    def test_landscape_ranges_inside_keep_blocks_do_not_make_empty_sections(self):
        nested = ":::: keep\n\n::: landscape\n\nWide.\n\nAlso wide.\n\n:::\n\n::::\n"
        for before, after, expected in (("", "", [True]), ("Before.\n\n", "", [False, True]),
                                        ("", "\nAfter.\n", [True, False]),
                                        ("Before.\n\n", "\nAfter.\n", [False, True, False])):
            with self.subTest(before=bool(before), after=bool(after)), tempfile.TemporaryDirectory() as folder:
                source = before + nested + after
                document, _ = office_markup(folder, source, "docx", "--markup", "landscape", "keep")
                sizes = document.findall(".//w:sectPr/w:pgSz", WORD)
                orient = f"{{{WORD['w']}}}orient"
                self.assertEqual([size.get(orient) == "landscape" for size in sizes], expected)
                paras = document.findall(".//w:p[w:pPr]", WORD)
                kept = [para for para in paras if para.find("w:pPr/w:keepLines", WORD) is not None]
                self.assertEqual(["".join(t.text or "" for t in p.findall(".//w:t", WORD)) for p in kept],
                                 ["Wide.", "Also wide."])
                self.assertIsNotNone(kept[0].find("w:pPr/w:keepNext", WORD))
                self.assertIsNone(kept[1].find("w:pPr/w:keepNext", WORD))

    def test_office_finishing_leaves_the_old_part_name_alone(self):
        cases = (
            ("docx", "[word]{.wavy}", "word/styles.xml", b'w:val="wave"'),
            ("odt", "::: center\nCentred line.\n:::", "styles.xml", b'fo:text-align="center"'),
            ("odt", "[word]{.wavy}", "styles.xml", b'style:text-underline-style="wave"'),
            ("odt", "[*word*]{.dotted}", "styles.xml", b'style:text-underline-style="dotted"'),
        )
        for extension, body, entry, style in cases:
            with self.subTest(extension=extension, body=body), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / "note.md"
                source.write_text(body + "\n", encoding="utf-8")
                output = root / f"out.{extension}"
                sibling = root / f"{output.name}.part"
                sibling.write_bytes(b"independent file")
                done = subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"), str(source),
                                       "-e", "pandoc", "-o", str(output)],
                                      cwd=root, capture_output=True, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertTrue(sibling.is_file(), "the Office finisher removed the independent file")
                self.assertEqual(sibling.read_bytes(), b"independent file")
                with zipfile.ZipFile(output) as archive:
                    self.assertIn(style, archive.read(entry))
                    if body == "[*word*]{.dotted}":
                        content = archive.read("content.xml")
                        self.assertRegex(content, rb'<text:span text:style-name="PdfmdDotted">'
                                                   rb'<text:span text:style-name="[^"]+">word</text:span></text:span>')

    @unittest.skipUnless(SOFFICE, "needs LibreOffice to draw the pages")
    @unittest.skipIf(os.environ.get("CODEX_SANDBOX"), "LibreOffice crashes under the Codex sandbox")
    def test_the_pages_are_what_was_asked_when_drawn(self):
        try:
            import pypdf
        except ImportError:
            self.skipTest("needs pypdf")
        with tempfile.TemporaryDirectory(prefix="pdfmd-word-markup-") as folder:
            docx = self.make(folder)
            done = subprocess.run([SOFFICE, "--headless", "--convert-to", "pdf", "--outdir", folder, str(docx)],
                                  capture_output=True, text=True, encoding="utf-8", timeout=240)
            pdf = Path(folder) / "doc.pdf"
            self.assertTrue(pdf.is_file(), done.stdout + done.stderr)
            pages = [(float(item.mediabox.width), float(item.mediabox.height)) for item in pypdf.PdfReader(str(pdf)).pages]
        self.assertEqual(len(pages), 3, pages)
        self.assertEqual([width > height for width, height in pages], [False, True, False])
        self.assertAlmostEqual(pages[0][0], 595.3, delta=1)                              # A4, not Letter, in every section


class OoxmlConformance(unittest.TestCase):
    def test_style_markup_keeps_schema_order(self):
        styles = (
            '<w:styles>'
            '<w:style w:type="character" w:styleId="PdfmdHighlight">'
            '<w:name w:val="PdfmdHighlight"/><w:rPr><w:b/><w:sz w:val="24"/></w:rPr>'
            '</w:style>'
            '<w:style w:type="paragraph" w:styleId="PdfmdCenter">'
            '<w:name w:val="PdfmdCenter"/><w:rPr><w:b/></w:rPr>'
            '</w:style>'
            '</w:styles>'
        )
        out, changed = docx_post.style_markup(styles)
        self.assertEqual(changed, 2)
        self.assertRegex(out, r'<w:rPr><w:b/><w:sz w:val="24"/><w:shd [^>]*w:fill="FFFF00"/></w:rPr>')
        self.assertRegex(out, r'w:styleId="PdfmdCenter"><w:name [^>]*/>'
                              r'<w:pPr><w:jc w:val="center"/></w:pPr><w:rPr><w:b/></w:rPr></w:style>')

    def test_bibliography_line_spacing_keeps_ppr_order(self):
        document = (
            '<!--pdfmd-csl-line-spacing:1.5-->'
            '<w:p><w:pPr><w:pStyle w:val="BodyText"/><w:ind w:left="720"/><w:rPr><w:b/></w:rPr></w:pPr>'
            '<w:r><w:t>Ref</w:t></w:r></w:p>'
            '<!--/pdfmd-csl-line-spacing-->'
        )
        out, changed = docx_post.bibliography_line_spacing(document)
        self.assertEqual(changed, 1)
        self.assertRegex(
            out,
            r'<w:pPr><w:pStyle w:val="BodyText"/><w:spacing w:line="360" w:lineRule="auto"/>'
            r'<w:ind w:left="720"/><w:rPr><w:b/></w:rPr></w:pPr>',
        )

    def test_finish_word_tables_keeps_schema_order_and_namespaces(self):
        from pdfmd_office.table_layout import finish_word_tables

        doc = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="w14">'
            '<w:body><w:tbl>'
            '<w:tblPr><w:tblStyle w:val="Table"/><w:tblBorders/><w:tblLook w:val="0020"/></w:tblPr>'
            '<w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="2000"/></w:tblGrid>'
            '<w:tr><w:trPr><w:tblHeader/></w:trPr>'
            '<w:tc><w:tcPr><w:tcBorders/><w:tcPrChange/></w:tcPr>'
            '<w:p><w:pPr><w:rPr><w:b/></w:rPr></w:pPr>'
            '<!--pdfmd-table-width:80%:30%,70%--><!--pdfmd-table-height:1cm:pin-->'
            '<!--pdfmd-cell-valign:m--><!--pdfmd-cell-justify:j-->'
            '<w:r><w:t>x</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>y</w:t></w:r></w:p></w:tc></w:tr>'
            '</w:tbl></w:body></w:document>'
        )
        out = finish_word_tables(doc)
        self.assertIn('encoding="utf-8"', out.lower())
        self.assertIn('mc:Ignorable="w14"', out)
        self.assertIn('xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"', out)
        self.assertRegex(out, r'<w:tblPr><w:tblStyle [^>]*/>'
                              r'<w:tblW w:type="pct" w:w="4000"/><w:tblBorders/><w:tblLook [^>]*/></w:tblPr>')
        self.assertRegex(out, r'<w:trPr><w:trHeight [^>]*/>'
                              r'<w:tblHeader/></w:trPr>')
        self.assertRegex(out, r'<w:tcPr><w:tcW [^>]*/>'
                              r'<w:tcBorders/><w:vAlign w:val="center"/><w:tcPrChange/></w:tcPr>')
        self.assertRegex(out, r'<w:pPr><w:jc w:val="both"/><w:rPr><w:b/></w:rPr></w:pPr>')

    def test_finish_docx_avoids_rid_and_media_collisions_and_lowers_styled_runs(self):
        with tempfile.TemporaryDirectory(prefix="pdfmd-docx-ooxml-") as folder:
            root = Path(folder)
            svg = root / "frag.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>', encoding="utf-8")
            archive_path = root / "sample.docx"
            doc_xml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<w:body><w:p><w:r><w:rPr><w:b/><w:sz w:val="24"/></w:rPr>'
                f'<w:drawing><wp:inline><wp:extent cx="1000" cy="1000"/>'
                f'<wp:docPr id="1" name="Picture" title="pdfmd:svg={svg};dp=3.5"/>'
                '<a:blip r:embed="rId1"/></wp:inline></w:drawing></w:r></w:p>'
                '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:left="1440" w:right="1440"/></w:sectPr>'
                '</w:body></w:document>'
            )
            rels_xml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>'
                '<Relationship Id="rIdPdfmd1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/existing.png"/>'
                '</Relationships>'
            )
            types_xml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="png" ContentType="image/png"/></Types>'
            )
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("word/document.xml", doc_xml)
                archive.writestr("word/_rels/document.xml.rels", rels_xml)
                archive.writestr("[Content_Types].xml", types_xml)
                archive.writestr("word/media/pdfmd-1.svg", b"<svg/>")
            self.assertEqual(docx_post.finish_docx(archive_path), 1)
            with zipfile.ZipFile(archive_path) as archive:
                out_doc = archive.read("word/document.xml").decode("utf-8")
                out_rels = archive.read("word/_rels/document.xml.rels").decode("utf-8")
                self.assertIn("word/media/pdfmd-2.svg", archive.namelist())
                self.assertEqual(archive.read("word/media/pdfmd-1.svg"), b"<svg/>")
            self.assertIn('Id="rIdPdfmd2"', out_rels)
            self.assertIn('r:embed="rIdPdfmd2"', out_doc)
            self.assertRegex(out_doc, r'<w:rPr><w:b/><w:position w:val="-7"/><w:sz w:val="24"/></w:rPr>')


if __name__ == "__main__":
    unittest.main()
