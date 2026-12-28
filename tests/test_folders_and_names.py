"""Small faults of folders, names and parts: docs/design/routes.md, "Known faults of the cache, folders and names"."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from importlib.util import find_spec
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)
from env_support import can_symlink  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "lib")]
PANDOC = shutil.which("pandoc")


def png() -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\0\0" * 4) * 4)) + chunk(b"IEND", b""))


class Project(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return path

    def run_pdfmd(self, *arguments, code=0):
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *arguments], cwd=self.root, stdin=subprocess.DEVNULL,
                              env={**os.environ, "PDFMD_CONFIG": "off", "PDFMD_NO_PROMPT": "1", "PDFMD_BUILD_LOG": "on"},
                              capture_output=True, encoding="utf-8")
        output = done.stdout + done.stderr
        self.assertEqual(done.returncode, code, output)
        return output

    def text(self, name):
        return (self.root / name).read_text(encoding="utf-8")


class LeftOutOfABatch(Project):
    def test_ignore_leaves_a_file_out_of_a_batch(self):
        for name in ("a", "b", "c"):
            self.write(f"{name}.md", f"# {name}\n\nText.\n")
        output = self.run_pdfmd("-b", ".", "-i", "b", "--engine", "inkmd", "--to", "pdf")
        self.assertEqual([(self.root / f"{name}.pdf").is_file() for name in "abc"], [True, False, True], output)
        self.assertIn("b.md", next(line for line in output.splitlines() if "-i" in line))
        self.run_pdfmd("-b", "a.md", "b.md", "-i", "b.md", "--engine", "inkmd", "--to", "pdf")       # a file that is named, too
        self.assertFalse((self.root / "b.pdf").exists())
        self.assertIn("No buildable input files", self.run_pdfmd("-b", "b.md", "-i", "b.md", "--engine", "inkmd", "--to", "pdf", code=1))


    def test_ignore_means_the_file_that_it_names(self):
        from pdfmd_batch import named_by_ignore
        for file, name, out in (("a.md", "a", True), ("a.md", "A.MD", True), ("v1.2.md", "v1.2", True), ("sub/a.md", "a.md", True),
                                ("a.rst", "a.rst", True), ("a.rst", "a", False), ("a.rst", "a.md", False), ("a.md", "a.txt", False),
                                ("sub/a.md", "sub/a.md", True), ("sub/a.md", "./sub/a", True), ("a.md", "sub/a.md", False)):
            with self.subTest(file=file, name=name):
                self.assertEqual(named_by_ignore(Path(file), [name]), out)


class LinkThatLeadsNowhere(Project):
    @unittest.skipUnless(can_symlink(), "needs symbolic links")
    def test_the_message_says_that_it_is_a_link(self):
        self.write("a.md", "# A\n\nText.\n")
        (self.root / "metadata.yaml").symlink_to("gone.yaml")
        for arguments in ((), ("-y", "metadata.yaml")):
            with self.subTest(arguments=arguments):
                output = self.run_pdfmd("a.md", *arguments, "--engine", "inkmd", "--to", "pdf", code=1)
                self.assertIn("metadata.yaml is a link to gone.yaml, which is not there", output)
                self.assertNotIn("Errno", output)
        (self.root / "metadata.yaml").unlink()
        self.assertIn("Metadata file not found: metadata.yaml",
                      self.run_pdfmd("a.md", "-y", "metadata.yaml", "--engine", "inkmd", "--to", "pdf", code=1))


@unittest.skipUnless(PANDOC, "needs Pandoc")
class WithPandoc(Project):
    def test_a_folder_of_pictures_that_pdfmd_wrote_is_no_empty_chapter_folder(self):
        self.write("a.md", "# A\n\nText.\n")
        self.write("a/001.png", png())
        output = self.run_pdfmd("-r", "a.md", "a", "--to", "plain", "-o", "one.txt")
        self.assertIn("no Markdown (.md) file in this folder", output)                     # somebody's own pictures: said
        self.run_pdfmd("-r", "a.md", "a", "--to", "plain", "-o", "two.txt", "--strict", "--mute", "report-chapter-unnumbered", code=1)

    @unittest.skipUnless(shutil.which("typst") and shutil.which("pdftocairo") and find_spec("pypdf"), "needs Typst, Poppler and pypdf")
    def test_the_next_report_passes_over_its_own_pictures(self):
        self.write("a.md", "# A\n\nText.\n\n\\newpage\n\nMore.\n\n```{=typst}\n#pagebreak()\n```\n\nLast.\n")
        self.run_pdfmd("-r", "a.md", "--to", "png", "-e", "typst")
        self.assertTrue(list((self.root / "a").glob("*.png")), list(self.root.iterdir()))
        output = self.run_pdfmd("-r", "a.md", "a", "--to", "plain", "-o", "two.txt")
        self.assertNotIn("no Markdown", output)
        self.write("a/mine.png", png())
        self.assertIn("no Markdown", self.run_pdfmd("-r", "a.md", "a", "--to", "plain", "-o", "two.txt"))

    def test_a_section_of_a_part_is_cut_in_the_assembled_text_too(self):
        self.write("s.md", "---\ntitle: T\npdfmd-options: {parts: true}\n---\n\nStart.\n")
        self.write("parts/05.md", "# P5\n\nfive\n")
        self.write("parts/06.md", "---\nauthor: x\n---\n\n# P6\n\n<!-- c\nc -->\nsix\n\n## Sub\n\nsub\n\n# Q6\n\nother\n\n# R6\n\nlast\n")
        self.run_pdfmd("s.md#P6", "--stop-at", "markdown", "-o", "o.md")
        text = self.text("o.md")
        for word, there in (("six", True), ("sub", True), ("other", False), ("last", False), ("five", False), ("Start.", True)):
            self.assertEqual(word in text, there, text)
        self.run_pdfmd("s.md#P6,R6", "--stop-at", "markdown", "-o", "o2.md")
        self.assertNotIn("other", self.text("o2.md"))
        self.assertIn("last", self.text("o2.md"))
        self.run_pdfmd("s.md", "--stop-at", "markdown", "-o", "all.md")
        self.assertIn("other", self.text("all.md"))

    def test_a_heading_in_a_quote_stays_one_when_the_title_is_promoted(self):
        self.write("a.md", "# Title\n\nText\n\n> # Quoted\n>\n> ## Below\n>\n> ```\n> # code\n> ```\n\n- # Item\n\n## Sub\n\n```\n> # not this\n```\n")
        self.run_pdfmd("a.md", "--to", "html", "-o", "a.html")
        html = self.text("a.html")
        for tag, name in (("h1", "Quoted"), ("h2", "Below"), ("h1", "Item"), ("h1", "Sub")):
            self.assertRegex(html, rf"<{tag}[^>]*>{name}</{tag}>")
        self.assertIn("# code", html)
        self.assertNotIn("## code", html)
        self.assertIn("&gt; # not this", html)

    @unittest.skipUnless(shutil.which("lualatex"), "needs LuaLaTeX")
    def test_a_picture_that_graphicspath_finds_is_found_without_the_cache(self):
        self.write("a.md", "---\ntitle: T\n---\n\n![x](in.png)\n")
        self.write("pics/in.png", png())
        self.write("metadata/preamble.tex", "\\usepackage{graphicx}\n% \\graphicspath{{gone/}}\n\\graphicspath{{none/}{pics/}}\n")
        for cache in ("--cache", "--no-cache"):
            with self.subTest(cache=cache):
                self.assertNotIn("Could not fetch", self.run_pdfmd("a.md", "-e", "lualatex", cache, "-o", f"a{cache}.pdf"))
        self.assertNotIn("Could not fetch", self.run_pdfmd("-r", "a.md", "-e", "lualatex", "-o", "r.pdf"))


if __name__ == "__main__":
    unittest.main()
