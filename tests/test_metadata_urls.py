"""A template may already supply the link around an address from front matter."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import isolation_support  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
class Addresses(unittest.TestCase):
    def test_only_a_whole_address_in_the_initial_mapping_changes(self):
        sys.path.insert(0, str(ROOT / "lib"))
        self.addCleanup(sys.path.pop, 0)
        from pdfmd_base.markdown import FRONT_MATTER_RE
        from pdfmd_flavours.addresses import plain_addresses

        before = """---
site: 'https://example.org/a' # a note
publisher: "http://example.org/"
title: See https://example.org/
deliberate: <https://example.org/>
literal: |
  publisher: http://example.org/
---

publisher: https://example.org/
"""
        expected = before.replace("'https:", "'https&#58;").replace('"http:', '"http&#58;')
        self.assertEqual(plain_addresses(before, FRONT_MATTER_RE), expected)
        self.assertEqual(plain_addresses(expected, FRONT_MATTER_RE), expected)

    def test_the_template_wraps_a_bare_publisher_once_and_body_links_remain(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            text = "---\npublisher: http://www.example.org/\nlabel: '[site](https://explicit.org/)'\n---\n\nhttps://body.org/\n"
            (root / "doc.md").write_text(text, encoding="utf8")
            for writer, ext, template, body in [
                ("latex", "tex", r"\url{$publisher$}", r"\url{https://body.org/}"),
                ("html", "html", "$publisher$", 'href="https://body.org/"'),
            ]:
                with self.subTest(writer=writer):
                    (root / "layout.tpl").write_text(template + "\n$label$\n$body$\n", encoding="utf8")
                    out = "doc." + ext
                    run = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "doc.md", "--to", writer,
                                          "--template=layout.tpl", "-o", out, "--no-stamp"],
                                         cwd=root, capture_output=True, timeout=90)
                    self.assertEqual(run.returncode, 0, run.stderr[-400:])
                    result = (root / out).read_text(encoding="utf8")
                    self.assertIn(body, result)
                    self.assertIn("https://explicit.org/", result)
                    self.assertEqual(result.splitlines()[0], template.replace("$publisher$", "http://www.example.org/"))
                    self.assertEqual((root / "doc.md").read_text(encoding="utf8"), text)
