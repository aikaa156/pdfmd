"""An output never replaces a file of the project, and somebody's text is kept before it is replaced."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from env_support import can_symlink  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PANDOC = shutil.which("pandoc")
DOCUMENT = "# One\n\nText.\n"


class Project(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        self.write("notes.md", DOCUMENT)

    def write(self, name, text):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_pdfmd(self, *arguments, text=None, log="on", cwd=None):
        environment = {**os.environ, "PDFMD_BUILD_LOG": log, "PDFMD_NO_PROMPT": "1"}
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *map(str, arguments)], cwd=cwd or self.folder,
                              env=environment, input=text, capture_output=True, encoding="utf-8", errors="replace")
        done.said = done.stdout + done.stderr
        return done

    def copies(self, folder=".backups"):
        place = self.folder / folder
        return sorted(path.read_bytes().decode("utf-8") for path in place.iterdir()) if place.is_dir() else []

    def refused(self, name, *arguments, kind="", **options):
        path = self.folder / name
        before = path.read_bytes()
        done = self.run_pdfmd(*arguments, **options)
        self.assertNotEqual(done.returncode, 0, done.said)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("--allow-overwrite", done.said)
        self.assertNotIn("earlier build", done.said)
        self.assertNotIn("Traceback", done.said)
        if kind:
            self.assertIn(kind, done.said)
        return done


class Refused(Project):
    """With the built-in renderer: no Pandoc needed."""

    def native(self, *arguments):
        return (*arguments, "-e", "inkmd", "--to", "pdf")

    def test_the_settings_file_in_every_spelling(self):
        self.write("metadata.yaml", "author: A\n")
        (self.folder / "sub").mkdir()
        for output in ("metadata.yaml", "./sub/../metadata.yaml", self.folder / "metadata.yaml"):
            with self.subTest(output=output):
                self.refused("metadata.yaml", *self.native("notes.md", "-o", output), kind="settings")
        self.assertEqual(self.copies(), [])

    def test_the_settings_file_also_when_this_build_does_not_read_it(self):
        self.write("metadata.yaml", "author: A\n")
        self.write("other.yaml", "author: B\n")
        for extra in (("--no-auto", "metadata"), ("-y", "other.yaml")):
            with self.subTest(extra=extra):
                self.refused("metadata.yaml", *self.native("notes.md", "-o", "metadata.yaml"), *extra)

    def test_other_letters_on_a_disk_that_does_not_tell_them_apart(self):
        self.write("metadata.yaml", "author: A\n")
        if not (self.folder / "METADATA.YAML").exists():
            self.skipTest("this disk tells letter cases apart")
        self.refused("metadata.yaml", *self.native("notes.md", "-o", "METADATA.YAML"))

    def test_links_in_both_directions(self):
        if not can_symlink():
            self.skipTest("no symbolic links here")
        self.write("metadata.yaml", "author: A\n")
        (self.folder / "out.pdf").symlink_to("metadata.yaml")
        self.refused("metadata.yaml", *self.native("notes.md", "-o", "out.pdf"))
        self.write("shared/base.yaml", "author: B\n")
        self.write("b/notes.md", DOCUMENT)
        (self.folder / "b/metadata.yaml").symlink_to(Path("..", "shared", "base.yaml"))
        self.refused("shared/base.yaml", *self.native("b/notes.md", "-o", "shared/base.yaml"))

    def test_a_hard_link(self):
        self.write("metadata.yaml", "author: A\n")
        try:
            os.link(self.folder / "metadata.yaml", self.folder / "out.pdf")
        except OSError:
            self.skipTest("no hard links here")
        self.refused("metadata.yaml", *self.native("notes.md", "-o", "out.pdf"))

    def test_standard_input(self):
        self.write("metadata.yaml", "author: A\n")
        self.refused("metadata.yaml", *self.native("-", "-o", "metadata.yaml"), text=DOCUMENT)

    def test_the_folders_of_settings(self):
        self.write("metadata/metadata.yaml", "author: A\n")
        self.write(".pdfmd/config.yaml", "options: {}\n")
        self.write(".pdfmd/metadata.yaml", "author: B\n")
        for name in ("metadata/metadata.yaml", ".pdfmd/config.yaml", ".pdfmd/metadata.yaml"):
            with self.subTest(name=name):
                self.refused(name, *self.native("notes.md", "-o", name))

    def test_what_the_front_matter_and_the_settings_name(self):
        self.write("lib/refs.bib", "@book{a, title={T}}\n")
        self.write("lib/house.csl", "<style/>\n")
        self.write("lib/look.css", "body {}\n")
        self.write("lib/own.tex", "\\usepackage{xcolor}\n")
        self.write("lib/page.html", "$body$\n")
        self.write("extra.yaml", "bibliography: lib/refs.bib\n")
        self.write("notes.md", "---\ncsl: lib/house\ncss: [lib/look.css]\npdfmd-options:\n  yaml: extra.yaml\n"
                               "  template: lib/page.html\n  preamble: lib/own.tex\n---\n\n" + DOCUMENT)
        for name, kind in (("lib/refs.bib", "bibliography"), ("lib/house.csl", "style"), ("lib/look.css", "style"),
                           ("lib/own.tex", "preamble"), ("lib/page.html", "template"), ("extra.yaml", "settings")):
            with self.subTest(name=name):
                self.refused(name, *self.native("notes.md", "-o", name), kind=kind)

    def test_what_is_found_by_its_name(self):
        for name, text in (("preamble.tex", "\\usepackage{xcolor}\n"), ("notes.csl", "<style/>\n"), ("notes.css", "body {}\n"),
                           ("notes.lua", "return {}\n"), ("template.html", "$body$\n"), ("templates/notes.latex", "$body$\n")):
            self.write(name, text)
            with self.subTest(name=name):
                self.refused(name, *self.native("notes.md", "-o", name))

    def test_a_bibliography_beside_a_document_that_cites(self):
        self.write("refs.bib", "@book{a, title={T}}\n")
        self.write("notes.md", "Text [@a].\n")
        self.refused("refs.bib", *self.native("notes.md", "-o", "refs.bib"), kind="bibliography")

    def test_a_title_is_no_file_that_the_build_reads(self):
        self.write("notes.md", "---\ntitle: old.txt\n---\n\n" + DOCUMENT)
        self.write("old.txt", "old\n")
        done = self.run_pdfmd(*self.native("notes.md", "-o", "old.txt"))
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), ["old\n"])

    def test_the_way_past_it_keeps_the_old_file(self):
        self.write("metadata.yaml", "author: A\n")
        done = self.run_pdfmd(*self.native("notes.md", "-o", "metadata.yaml"), "--allow-overwrite", "--no-auto", "metadata")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertTrue((self.folder / "metadata.yaml").read_bytes().startswith(b"%PDF"))
        self.assertEqual(self.copies(), ["author: A\n"])
        self.assertIn(".backups", done.said)

    def test_a_file_that_is_no_text_is_kept_too_by_the_way_past_it(self):
        data = b"PK\x03\x04\x00\xff\x00"
        (self.folder / "house.docx").write_bytes(data)
        self.write("notes.md", "---\nreference-doc: house.docx\n---\n\n" + DOCUMENT)
        self.refused("house.docx", *self.native("notes.md", "-o", "house.docx"))
        done = self.run_pdfmd(*self.native("notes.md", "-o", "house.docx"), "--allow-overwrite")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual([path.read_bytes() for path in (self.folder / ".backups").iterdir()], [data])

    def test_a_new_file_and_an_old_pdf_are_written_without_a_word(self):
        for _ in range(2):
            done = self.run_pdfmd(*self.native("notes.md"))
            self.assertEqual(done.returncode, 0, done.said)
            self.assertNotIn("WARN", done.said)
        self.assertEqual(self.copies(), [])


class Kept(Project):
    def test_no_backup_folder_no_build(self):
        self.write("old.txt", "old\n")
        self.write(".backups", "a file, not a folder\n")
        done = self.run_pdfmd("notes.md", "-e", "inkmd", "--to", "pdf", "-o", "old.txt")
        self.assertNotEqual(done.returncode, 0, done.said)
        self.assertEqual((self.folder / "old.txt").read_bytes(), b"old\n")
        self.assertIn("could not keep it", done.said)
        self.assertNotIn("earlier build", done.said)

    def test_the_setting_that_keeps_no_backups_does_not_lose_the_text(self):
        self.write("notes.md", "---\npdfmd-options:\n  backup: {enabled: false, keep: 0, dir: old}\n---\n\n" + DOCUMENT)
        self.write("mine.txt", "mine\n")
        done = self.run_pdfmd("notes.md", "-e", "inkmd", "--to", "pdf", "-o", "mine.txt", "--no-backup")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies("old"), ["mine\n"])

    def test_a_copy_that_is_there_is_not_made_twice(self):
        for _ in range(2):
            self.write("mine.txt", "mine\n")
            done = self.run_pdfmd("notes.md", "-e", "inkmd", "--to", "pdf", "-o", "mine.txt")
            self.assertEqual(done.returncode, 0, done.said)
            self.assertIn("mine.txt", done.stderr)
        self.assertEqual(self.copies(), ["mine\n"])


@unittest.skipUnless(PANDOC, "needs Pandoc")
class WithPandoc(Project):
    def test_the_fault_as_it_was_seen(self):
        self.write("metadata.yaml", "author: A\n")
        yaml_path = self.folder / "metadata.yaml"
        before = yaml_path.read_bytes()
        done = self.run_pdfmd("notes.md", "-o", "metadata.yaml")
        self.assertNotEqual(done.returncode, 0, done.said)
        self.assertEqual(yaml_path.read_bytes(), before)
        self.assertIn("unknown output ending", done.said)
        self.assertNotIn("Traceback", done.said)
        self.assertEqual(self.copies(), [])
        self.refused("metadata.yaml", "notes.md", "--to", "html", "-o", "metadata.yaml")
        done = self.run_pdfmd("notes.md", "--to", "html", "-o", "metadata.yaml", "--allow-overwrite")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), ["author: A\n"])

    def test_a_derived_name_over_somebodys_text(self):
        self.write("lat.rst", "One\n===\n\nText.\n")
        self.write("lat.md", "mine\n")
        done = self.run_pdfmd("lat.rst", "--to", "gfm")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), ["mine\n"])
        kept = next((self.folder / ".backups").iterdir()).name
        self.assertIn(kept, done.stderr)
        self.assertIn("WARN", done.stderr)
        self.write("lat.rst", "Two\n===\n\nText.\n")
        again = self.run_pdfmd("lat.rst", "--to", "gfm")
        self.assertEqual(again.returncode, 0, again.said)
        self.assertNotIn("WARN", again.said)
        self.assertEqual(self.copies(), ["mine\n"])
        self.assertIn("Two", (self.folder / "lat.md").read_text(encoding="utf-8"))

    def test_an_output_that_was_edited_since_is_somebodys_text(self):
        self.write("lat.rst", "One\n===\n")
        self.run_pdfmd("lat.rst", "--to", "gfm")
        self.write("lat.md", "edited\n")
        done = self.run_pdfmd("lat.rst", "--to", "gfm")
        self.assertIn("WARN", done.stderr)
        self.assertEqual(self.copies(), ["edited\n"])

    def test_strict_does_not_fail_a_build_for_a_file_it_kept(self):
        self.write("notes.html", "mine\n")
        done = self.run_pdfmd("notes.md", "--to", "html", "--strict")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), ["mine\n"])

    def test_the_receipt_reports_the_warning(self):
        self.write("notes.html", "mine\n")
        done = self.run_pdfmd("notes.md", "--to", "html", "--json")
        receipt = json.loads(done.stdout)
        self.assertIn("output-kept", json.dumps(receipt))

    def test_in_a_batch(self):
        self.write("a.md", DOCUMENT)
        self.write("b.md", DOCUMENT)
        self.write("b.html", "mine\n")
        for jobs in ("1", "2"):
            with self.subTest(jobs=jobs):
                self.write("b.html", f"mine {jobs}\n")
                done = self.run_pdfmd("-b", "a.md", "b.md", "--to", "html", "-j", jobs)
                self.assertEqual(done.returncode, 0, done.said)
                self.assertIn(f"mine {jobs}\n", self.copies())
                self.assertEqual(done.stderr.count("b.html"), 1, done.stderr)

    def test_a_batch_writes_nothing_when_one_output_is_a_file_of_the_project(self):
        self.write("a.md", "---\npdfmd-options:\n  preamble: z.tex\n---\n\n" + DOCUMENT)
        self.write("z.md", DOCUMENT)
        self.write("z.tex", "\\usepackage{xcolor}\n")
        for extra in ((), ("-j", "2"), ("--out-dir",)):
            with self.subTest(extra=extra):
                extra = ("-o", str(self.folder)) if extra == ("--out-dir",) else extra
                self.refused("z.tex", "-b", "a.md", "z.md", "--to", "latex", *extra, kind="preamble")
                self.assertFalse((self.folder / "a.tex").exists())

    def test_a_batch_with_several_writers(self):
        self.write("z.md", DOCUMENT)
        self.write("a.md", "---\npdfmd-options:\n  preamble: z.tex\n---\n\n" + DOCUMENT)
        self.write("z.tex", "\\usepackage{xcolor}\n")
        self.refused("z.tex", "-b", "a.md", "z.md", "--to", "html,latex")
        self.assertFalse((self.folder / "a.html").exists())
        page = "\\documentclass{article}\\begin{document}mine\\end{document}\n"
        self.write("z.tex", page)
        done = self.run_pdfmd("-b", "z.md", "--to", "html,latex")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), [page])

    def test_in_a_report(self):
        self.write("a.md", "---\nchapter: 1\n---\n\n" + DOCUMENT)
        self.write("metadata.yaml", "author: A\n")
        self.write("mine.html", "mine\n")
        for build in ("route", "patch"):
            with self.subTest(build=build):
                self.write("metadata.yaml", f"author: A\npdfmd-options:\n  report-build: {build}\n")
                self.refused("metadata.yaml", "-r", "a.md", "--to", "html", "-o", "metadata.yaml")
                self.write("mine.html", f"mine {build}\n")
                done = self.run_pdfmd("-r", "a.md", "--to", "html", "-o", "mine.html")
                self.assertEqual(done.returncode, 0, done.said)
                self.assertIn(f"mine {build}\n", self.copies())
                again = self.run_pdfmd("-r", "a.md", "--to", "html", "-o", "mine.html")
                self.assertNotIn("output-kept", again.said)
                self.assertNotIn(".backups", again.said)

    def test_a_part_that_this_build_leaves_out(self):
        self.write("book.md", "---\nparts: auto\n---\n\n# Book\n")
        self.write("parts/10-a.md", "# A\n")
        self.write("parts/20-b.md", "# B\n")
        self.refused("parts/20-b.md", "book.md#10-a", "--to", "gfm", "-o", "parts/20-b.md", kind="part")

    def test_a_command_line_file(self):
        self.write("x/refs.bib", "@book{a, title={T}}\n")
        self.write("x/head.html", "<!-- x -->\n")
        self.write("x/set.yaml", "css: x/look.css\n")
        self.write("x/look.css", "body {}\n")
        options = ("--bibliography", "x/refs.bib", "--include-in-header=x/head.html", "--defaults", "x/set.yaml")
        for name in ("x/refs.bib", "x/head.html", "x/set.yaml", "x/look.css"):
            with self.subTest(name=name):
                self.refused(name, "notes.md", "--to", "html", "-o", name, *options)

    def test_several_pictures_beside_the_pdf(self):
        self.write("notes.svg", "<svg>mine</svg>\n")
        done = self.run_pdfmd("notes.md", "-e", "inkmd", "--to", "pdf,svg")
        if done.returncode:
            self.skipTest("no tool here draws a PDF page as SVG")
        self.assertEqual(self.copies(), ["<svg>mine</svg>\n"])
        again = self.run_pdfmd("notes.md", "-e", "inkmd", "--to", "pdf,svg")
        self.assertNotIn(".backups", again.said)

    def test_an_html_page_built_by_a_browser_keeps_the_rule(self):
        self.write("page.html", "<p>Text</p>\n")
        self.write("metadata.yaml", "author: A\n")
        self.refused("metadata.yaml", "page.html", "--to", "pdf", "-o", "metadata.yaml")

    def test_no_rewrite_has_nothing_to_keep(self):
        self.write("notes.html", "mine\n")
        done = self.run_pdfmd("notes.md", "--to", "html", "--no-rewrite")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), [])
        self.assertTrue((self.folder / "notes (1).html").is_file())


class NotOnlyText(Project):
    def kept(self):
        place = self.folder / ".backups"
        return [path.read_bytes() for path in sorted(place.iterdir())] if place.is_dir() else []

    @unittest.skipUnless(PANDOC, "needs Pandoc")
    def test_a_word_file_that_was_corrected_since(self):
        for _ in range(2):                                 # its own output, as it left it: no word, no copy
            done = self.run_pdfmd("notes.md", "--to", "docx")
            self.assertEqual((done.returncode, "output-kept" in done.said, self.kept()), (0, False, []), done.said)
            self.assertNotIn("no record", done.said)
        corrected = (self.folder / "notes.docx").read_bytes() + b"\0corrected"
        (self.folder / "notes.docx").write_bytes(corrected)
        done = self.run_pdfmd("notes.md", "--to", "docx")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertIn("no record of writing", done.said)
        self.assertEqual(self.kept(), [corrected])

    @unittest.skipUnless(PANDOC, "needs Pandoc")
    def test_a_value_in_a_defaults_file_is_no_file_name(self):
        self.write("d.yaml", "metadata:\n  title: notes\n")
        self.write("e.md", "---\nmetadata: {title: e}\nabbreviations: {SI: e}\n---\n\nText.\n")
        for arguments in (("notes.md", "--to", "html", "--defaults=d.yaml"), ("e.md", "--to", "html")):
            for time in (1, 2):
                with self.subTest(arguments=arguments, time=time):
                    done = self.run_pdfmd(*arguments)
                    self.assertEqual(done.returncode, 0, done.said)
                    self.assertNotIn("no record", done.said)

    def test_a_picture_and_text_without_a_mark(self):
        import pdfmd  # noqa: F401 -- puts lib/ on the path
        from pdfmd_output import keep

        for name, data in (("notes.png", b"\x89PNG\r\n\0picture"), ("notes.txt", "precious".encode("utf-16-le"))):
            with self.subTest(name=name):
                (self.folder / name).write_bytes(data)
                with contextlib.redirect_stderr(io.StringIO()):
                    keep.guard([self.folder / name], self.folder / "notes.md", "png")
                self.assertIn(data, self.kept())

    def test_a_shared_copy(self):
        self.write("metadata.yaml", "author: A\n")
        done = self.run_pdfmd("notes.md", "--share", "metadata.yaml")
        self.assertNotEqual(done.returncode, 0, done.said)
        self.assertIn("settings file", done.said)
        self.assertEqual((self.folder / "metadata.yaml").read_text(encoding="utf-8"), "author: A\n")
        self.write("notes.mdz", "somebody's text")
        self.run_pdfmd("notes.md", "--share", "notes.mdz")
        self.assertEqual(self.kept(), [b"somebody's text"])
        done = self.run_pdfmd("notes.md", "--share", "notes.mdz")            # its own copy, as it left it
        self.assertNotIn("no record", done.said)
        self.assertEqual(len(self.kept()), 1)


class FromPdf(Project):
    """Reading a PDF writes Markdown beside it; batchocr is a stand-in here."""

    def setUp(self):
        super().setUp()
        (self.folder / "paper.pdf").write_bytes(b"%PDF-1.4\n")
        self.tool = self.write("tool.py", "import sys\nfrom pathlib import Path\nargs = sys.argv[1:]\n"
                               "if '--version' in args:\n    print('batchocr 9.9.9')\n    raise SystemExit\n"
                               "out = Path(args[args.index('-o') + 1]) if '-o' in args else Path(args[0]).with_suffix('.md')\n"
                               "out.write_text('read\\n', encoding='utf-8')\n")
        os.environ["PDFMD_BATCHOCR"] = f'"{sys.executable}" "{self.tool}"'
        self.addCleanup(os.environ.pop, "PDFMD_BATCHOCR", None)

    def test_the_text_that_was_there_is_kept_once(self):
        self.write("paper.md", "mine\n")
        done = self.run_pdfmd("paper.pdf")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), ["mine\n"])
        again = self.run_pdfmd("paper.pdf")
        self.assertNotIn(".backups", again.said)
        self.assertEqual(self.copies(), ["mine\n"])

    def test_text_read_as_markdown(self):
        self.write("plain.txt", "text\n")
        self.write("mine.md", "mine\n")
        done = self.run_pdfmd("plain.txt", "--text-to-markdown", "-o", "mine.md")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(self.copies(), ["mine\n"])


def _make_pdf_bytes(*subtypes: str, password: str | None = None) -> bytes:
    """Build a valid 1-page PDF containing annotations of the given ``/Subtype`` names."""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, TextStringObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    if subtypes:
        annots = ArrayObject()
        for subtype in subtypes:
            annot = DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/" + subtype),
                NameObject("/Rect"): ArrayObject([FloatObject(10), FloatObject(10), FloatObject(50), FloatObject(30)]),
                NameObject("/Contents"): TextStringObject(f"note {subtype}"),
            })
            annots.append(writer._add_object(annot))
        page[NameObject("/Annots")] = annots
    if password is not None:
        writer.encrypt(password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class MarkedPdf(Project):
    """A PDF with somebody's marks (or unreadable, or with Skim notes) is kept before a rebuild."""

    def native(self, *arguments):
        return (*arguments, "-e", "inkmd", "--to", "pdf")

    def kept_bytes(self, folder=".backups"):
        place = self.folder / folder
        return [path.read_bytes() for path in sorted(place.iterdir())] if place.is_dir() else []

    def kept_files(self, folder=".backups"):
        place = self.folder / folder
        return sorted(place.iterdir()) if place.is_dir() else []

    def _has_pypdf(self):
        try:
            import pypdf  # noqa: F401
            return True
        except ImportError:
            return False

    def test_build_record_match_with_no_skim_skips_pypdf(self):
        import pdfmd  # noqa: F401 -- puts lib/ on the path
        from pdfmd_output import keep

        first = self.run_pdfmd(*self.native("notes.md"))
        self.assertEqual(first.returncode, 0, first.said)
        target = self.folder / "notes.pdf"
        self.assertTrue(target.is_file())
        with mock.patch.object(keep, "pdfmd_wrote", return_value=True), \
                mock.patch.object(keep, "skim_attributes", return_value={}), \
                mock.patch.object(keep, "pdf_marks_status", side_effect=AssertionError("should not inspect PDF")):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                keep.guard([target], self.folder / "notes.md", "pdf")
        self.assertEqual(self.kept_files(), [])
        self.assertEqual(stderr.getvalue(), "")

    def test_unmarked_pdf_without_record_gets_no_copy(self):
        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        for label, subtypes in (("plain", ()), ("links and widgets", ("Link", "Widget"))):
            with self.subTest(label=label):
                data = _make_pdf_bytes(*subtypes)
                (self.folder / "notes.pdf").write_bytes(data)
                done = self.run_pdfmd(*self.native("notes.md"), log="off")
                self.assertEqual(done.returncode, 0, done.said)
                self.assertNotIn("output-pdf-marked", done.said)
                self.assertNotIn("WARN", done.said)
                self.assertEqual(self.kept_files(), [])

    def test_marked_pdf_subtypes_are_kept_and_deduplicated(self):
        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        for subtype in ("Highlight", "Text", "FreeText", "Ink", "Stamp", "Square", "Underline", "StrikeOut"):
            with self.subTest(subtype=subtype):
                if (self.folder / ".backups").exists():
                    shutil.rmtree(self.folder / ".backups")
                data = _make_pdf_bytes(subtype)
                (self.folder / "notes.pdf").write_bytes(data)
                done = self.run_pdfmd(*self.native("notes.md"), "--strict", "--json", log="off")
                self.assertEqual(done.returncode, 0, done.said)
                record = json.loads(done.stdout)
                self.assertIn("output-pdf-marked", [item["id"] for item in record["warnings"]])
                self.assertEqual(self.kept_bytes(), [data])
                # Second rebuild over identical marked PDF does not duplicate the backup copy.
                (self.folder / "notes.pdf").write_bytes(data)
                again = self.run_pdfmd(*self.native("notes.md"), log="off")
                self.assertEqual(again.returncode, 0, again.said)
                self.assertIn("has marks in it", again.stderr)
                self.assertEqual(self.kept_bytes(), [data])

    def test_edited_after_build_with_marks_is_kept(self):
        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        first = self.run_pdfmd(*self.native("notes.md"))
        self.assertEqual(first.returncode, 0, first.said)
        marked = _make_pdf_bytes("Highlight")
        (self.folder / "notes.pdf").write_bytes(marked)
        second = self.run_pdfmd(*self.native("notes.md"))
        self.assertEqual(second.returncode, 0, second.said)
        self.assertIn("has marks in it", second.stderr)
        self.assertEqual(self.kept_bytes(), [marked])

    def test_corrupt_and_encrypted_pdfs_count_as_marked(self):
        corrupt = b"%PDF-1.4\ncorrupt\n"
        (self.folder / "notes.pdf").write_bytes(corrupt)
        done = self.run_pdfmd(*self.native("notes.md"), log="off")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertIn("could not be read", done.stderr)
        self.assertEqual(self.kept_bytes(), [corrupt])

        if self._has_pypdf():
            shutil.rmtree(self.folder / ".backups")
            try:
                encrypted = _make_pdf_bytes(password="secret")
            except (ImportError, NotImplementedError):
                self.skipTest("pypdf encryption backend unavailable")
            (self.folder / "notes.pdf").write_bytes(encrypted)
            done_enc = self.run_pdfmd(*self.native("notes.md"), log="off")
            self.assertEqual(done_enc.returncode, 0, done_enc.said)
            self.assertIn("could not be read", done_enc.stderr)
            self.assertEqual(self.kept_bytes(), [encrypted])

    def test_missing_pypdf_counts_as_marked(self):
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        data = b"%PDF-1.4\n%%EOF\n"
        target = self.folder / "notes.pdf"
        target.write_bytes(data)
        with mock.patch.object(pdfmd, "pypdf", None), \
                mock.patch.object(keep, "pdfmd_wrote", return_value=False), \
                mock.patch.object(keep, "skim_attributes", return_value={}):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                keep.guard([target], self.folder / "notes.md", "pdf")
        self.assertIn("could not be read", stderr.getvalue())
        self.assertEqual(self.kept_bytes(), [data])

    def test_skim_xattrs_mocked_cross_platform_and_failure_refuses_overwrite(self):
        import pdfmd  # noqa: F401
        from pdfmd_base import UsageError, xattr
        from pdfmd_output import keep

        data = b"%PDF-1.4\n%%EOF\n"
        target = self.folder / "notes.pdf"
        target.write_bytes(data)
        def key_of(path):
            st = Path(path).stat()
            return (st.st_dev, st.st_ino)

        store: dict[tuple[int, int], dict[str, bytes]] = {
            key_of(target): {
                "net_sourceforge_skim-app_notes": b"notes-v1",
                "net_sourceforge_skim-app_notes#S": b"notes-s",
                "net_sourceforge_skim-app_frag-0": b"frag0",
            },
        }

        def fake_list(path):
            return tuple(store.get(key_of(path), ()))

        def fake_get(path, name):
            return store.get(key_of(path), {}).get(name)

        def fake_set(path, name, value):
            store.setdefault(key_of(path), {})[name] = value

        # Even when pdfmd_wrote() is True, Skim xattrs trigger keeping a copy!
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(keep, "pdfmd_wrote", return_value=True), \
                mock.patch.object(xattr, "list_xattrs", side_effect=fake_list), \
                mock.patch.object(xattr, "get_xattr", side_effect=fake_get), \
                mock.patch.object(xattr, "set_xattr", side_effect=fake_set):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                keep.guard([target], self.folder / "notes.md", "pdf")
            self.assertIn("Skim", stderr.getvalue())
            copies = self.kept_files()
            self.assertEqual(len(copies), 1)
            self.assertEqual(store[key_of(copies[0])], store[key_of(target)])

            # Same PDF + same Skim notes -> no duplicate copy
            with contextlib.redirect_stderr(io.StringIO()):
                keep.guard([target], self.folder / "notes.md", "pdf")
            self.assertEqual(len(self.kept_files()), 1)

            # Same PDF + changed Skim notes -> second copy!
            store[key_of(target)]["net_sourceforge_skim-app_notes"] = b"notes-v2"
            with contextlib.redirect_stderr(io.StringIO()):
                keep.guard([target], self.folder / "notes.md", "pdf")
            copies = self.kept_files()
            self.assertEqual(len(copies), 2)
            self.assertEqual({store[key_of(c)]["net_sourceforge_skim-app_notes"] for c in copies}, {b"notes-v1", b"notes-v2"})

        # Simulated set_xattr failure cleans up partial backup and raises UsageError.
        shutil.rmtree(self.folder / ".backups")
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(keep, "pdfmd_wrote", return_value=True), \
                mock.patch.object(xattr, "list_xattrs", side_effect=fake_list), \
                mock.patch.object(xattr, "get_xattr", side_effect=fake_get), \
                mock.patch.object(xattr, "set_xattr", side_effect=OSError(1, "denied")):
            with self.assertRaises(UsageError) as caught:
                keep.guard([target], self.folder / "notes.md", "pdf")
        self.assertIn("could not keep", str(caught.exception))
        self.assertEqual(self.kept_files(), [])
        self.assertEqual(target.read_bytes(), data)

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended attributes")
    def test_skim_xattrs_real_macos_preserved_on_backup(self):
        from pdfmd_base import xattr

        # First build so the build record matches notes.pdf bytes!
        first = self.run_pdfmd(*self.native("notes.md"))
        self.assertEqual(first.returncode, 0, first.said)
        target = self.folder / "notes.pdf"
        original_bytes = target.read_bytes()
        skim_data = b"bplist00-fake-skim-notes"
        xattr.set_xattr(target, "net_sourceforge_skim-app_notes", skim_data)
        xattr.set_xattr(target, "net_sourceforge_skim-app_notes#S", b"summary")

        second = self.run_pdfmd(*self.native("notes.md"))
        self.assertEqual(second.returncode, 0, second.said)
        self.assertIn("has Skim notes", second.stderr)
        copies = self.kept_files()
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), original_bytes)
        self.assertEqual(xattr.get_xattr(copies[0], "net_sourceforge_skim-app_notes"), skim_data)
        self.assertEqual(xattr.get_xattr(copies[0], "net_sourceforge_skim-app_notes#S"), b"summary")

    def test_keep_marked_pdf_setting_turns_it_off(self):
        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        marked = _make_pdf_bytes("Highlight")
        # Front matter
        self.write("notes.md", "---\npdfmd-options:\n  keep-marked-pdf: false\n---\n\n" + DOCUMENT)
        (self.folder / "notes.pdf").write_bytes(marked)
        done = self.run_pdfmd(*self.native("notes.md"), log="off")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertNotIn("output-pdf-marked", done.said)
        self.assertEqual(self.kept_files(), [])
        # Folder .pdfmd/config.yaml
        self.write("notes.md", DOCUMENT)
        self.write(".pdfmd/config.yaml", "options:\n  keep-marked-pdf: false\n")
        (self.folder / "notes.pdf").write_bytes(marked)
        done_folder = self.run_pdfmd(*self.native("notes.md"), log="off")
        self.assertEqual(done_folder.returncode, 0, done_folder.said)
        self.assertNotIn("output-pdf-marked", done_folder.said)
        self.assertEqual(self.kept_files(), [])

    def test_keep_marked_pdf_in_batch_and_report(self):
        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        marked = _make_pdf_bytes("Text")
        self.write("a.md", "---\nchapter: 1\n---\n\n" + DOCUMENT)
        (self.folder / "a.pdf").write_bytes(marked)
        batch = self.run_pdfmd("-b", *self.native("a.md"), log="off")
        self.assertEqual(batch.returncode, 0, batch.said)
        self.assertIn("has marks in it", batch.stderr)
        self.assertEqual(self.kept_bytes(), [marked])
        shutil.rmtree(self.folder / ".backups")
        if not PANDOC:
            self.skipTest("needs Pandoc for -r")
        (self.folder / "book.pdf").write_bytes(marked)
        report = self.run_pdfmd("-r", *self.native("a.md"), "-o", "book.pdf", log="off")
        self.assertEqual(report.returncode, 0, report.said)
        self.assertIn("has marks in it", report.stderr)
        self.assertEqual(self.kept_bytes(), [marked])

    def test_kept_pdf_name_never_matches_pruning_pattern_in_any_format(self):
        import pdfmd  # noqa: F401
        from pdfmd_history.backups import BACKUP_FORMATS, backup_pdf_pattern
        from pdfmd_output import keep

        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        marked = _make_pdf_bytes("Highlight")
        pdf = self.folder / "notes.pdf"
        pdf.write_bytes(marked)
        pattern = backup_pdf_pattern(pdf)
        formats = (*BACKUP_FORMATS, "{stem}_%Y%m%d-%H%M%S.pdf")
        for fmt in formats:
            with self.subTest(format=fmt):
                if (self.folder / ".backups").exists():
                    shutil.rmtree(self.folder / ".backups")
                self.write("notes.md", f"---\npdfmd-options:\n  backup: {{enabled: true, format: '{fmt}', pdfs: 1}}\n---\n\n" + DOCUMENT)
                first = keep.keep_copy(pdf, self.folder / "notes.md", [])
                self.assertIsNone(pattern.match(first.name), f"{fmt} produced prunable name {first.name}")
                second = keep.keep_copy(pdf, self.folder / "notes.md", [])
                self.assertEqual(second, first)
                self.assertEqual(self.kept_bytes(), [marked])

    def test_kept_marked_pdf_survives_backup_pdfs_pruning(self):
        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        marked = _make_pdf_bytes("Highlight")
        self.write("notes.md", "---\npdfmd-options:\n  backup: {enabled: true, format: stem, pdfs: 1}\n---\n\n" + DOCUMENT)
        (self.folder / "notes.pdf").write_bytes(marked)
        done = self.run_pdfmd(*self.native("notes.md"), log="off")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertIn("has marks in it", done.stderr)
        kept = self.kept_files()
        pdfs = [path for path in kept if path.suffix.lower() == ".pdf"]
        self.assertEqual(len(pdfs), 2, [p.name for p in pdfs])
        self.assertIn(marked, [path.read_bytes() for path in pdfs])

        # Larger N over several builds: newest N built PDFs stay, and the kept marked PDF survives.
        shutil.rmtree(self.folder / ".backups")
        self.write("notes.md", "---\npdfmd-options:\n  backup: {enabled: true, format: stem, pdfs: 2}\n---\n\n" + DOCUMENT + "\nv0\n")
        (self.folder / "notes.pdf").write_bytes(marked)
        first = self.run_pdfmd(*self.native("notes.md"), log="off")
        self.assertEqual(first.returncode, 0, first.said)
        for index in range(1, 4):
            self.write("notes.md", "---\npdfmd-options:\n  backup: {enabled: true, format: stem, pdfs: 2}\n---\n\n" + DOCUMENT + f"\nv{index}\n")
            step = self.run_pdfmd(*self.native("notes.md"), log="off")
            self.assertEqual(step.returncode, 0, step.said)
        pdfs = [path for path in self.kept_files() if path.suffix.lower() == ".pdf"]
        self.assertEqual(len(pdfs), 3, [p.name for p in pdfs])
        self.assertEqual([path.read_bytes() for path in pdfs].count(marked), 1)

    def test_aes_dependency_error_and_unexpected_reader_error_count_as_unreadable(self):
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        import pypdf

        data = _make_pdf_bytes()
        target = self.folder / "notes.pdf"
        target.write_bytes(data)

        class FakeReader:
            def __init__(self, exc):
                self.is_encrypted = True
                self._exc = exc

            def decrypt(self, _password):
                raise self._exc

        for exc in (pypdf.errors.DependencyError("cryptography>=3.1 is required for AES algorithm"),
                    RuntimeError("unexpected reader error")):
            with self.subTest(exc=type(exc).__name__):
                if (self.folder / ".backups").exists():
                    shutil.rmtree(self.folder / ".backups")
                with mock.patch.object(pypdf, "PdfReader", return_value=FakeReader(exc)):
                    self.assertEqual(keep.pdf_marks_status(target), "unreadable")
                    stderr = io.StringIO()
                    with mock.patch.object(keep, "pdfmd_wrote", return_value=False), \
                            mock.patch.object(keep, "skim_attributes", return_value={}), \
                            contextlib.redirect_stderr(stderr):
                        keep.guard([target], self.folder / "notes.md", "pdf")
                self.assertIn("could not be read", stderr.getvalue())
                self.assertEqual(self.kept_bytes(), [data])

    def test_zero_page_and_broken_page_tree_pdf_count_as_unreadable(self):
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        from pypdf import PdfWriter

        # 0-page PDF
        buf = io.BytesIO()
        PdfWriter().write(buf)
        empty_pdf = buf.getvalue()
        target = self.folder / "notes.pdf"
        target.write_bytes(empty_pdf)
        self.assertEqual(keep.pdf_marks_status(target), "unreadable")
        done = self.run_pdfmd(*self.native("notes.md"), log="off")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertIn("could not be read", done.stderr)
        self.assertEqual(self.kept_bytes(), [empty_pdf])

        # Marked PDF with one changed byte in the page tree so reader finds 0 pages
        shutil.rmtree(self.folder / ".backups")
        marked = _make_pdf_bytes("Highlight")
        broken = marked.replace(b"/Kids [", b"/Kidx [", 1)
        target.write_bytes(broken)
        self.assertEqual(keep.pdf_marks_status(target), "unreadable")
        done_broken = self.run_pdfmd(*self.native("notes.md"), log="off")
        self.assertEqual(done_broken.returncode, 0, done_broken.said)
        self.assertIn("could not be read", done_broken.stderr)
        self.assertEqual(self.kept_bytes(), [broken])

    @unittest.skipIf(os.name == "nt", "the Quarto stand-in uses a POSIX launcher")
    def test_quarto_out_elsewhere_keeps_marked_pdf_beside_source(self):
        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        bin_dir = self.folder / "bin"
        bin_dir.mkdir()
        tool = bin_dir / "quarto"
        tool.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "from pathlib import Path\n"
            "if '--version' in sys.argv:\n"
            "    print('1.0')\n"
            "else:\n"
            "    intermediate = Path(sys.argv[2]).with_suffix('.pdf')\n"
            "    output = Path(sys.argv[sys.argv.index('-o') + 1])\n"
            "    intermediate.write_bytes(b'%PDF-1.4\\nnew-quarto\\n%%EOF\\n')\n"
            "    if intermediate.resolve() != output.resolve():\n"
            "        intermediate.replace(output)\n",
            encoding="utf-8",
        )
        tool.chmod(0o755)
        self.write("report.qmd", "---\ntitle: Report\n---\n\nHello.\n")
        marked = _make_pdf_bytes("Highlight")
        sibling_pdf = self.folder / "report.pdf"
        sibling_pdf.write_bytes(marked)
        out_dir = self.folder / "out"
        out_dir.mkdir()

        def run_quarto(*arguments):
            env = {**os.environ, "PATH": os.pathsep.join((str(bin_dir), os.environ.get("PATH", ""))),
                   "PDFMD_BUILD_LOG": "off", "PDFMD_NO_PROMPT": "1"}
            done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *map(str, arguments)],
                                  cwd=self.folder, env=env, capture_output=True, encoding="utf-8", errors="replace")
            done.said = done.stdout + done.stderr
            return done

        # 1. -o out/report.pdf leaves report.pdf beside source untouched.
        done = run_quarto("report.qmd", "-o", "out/report.pdf", "--no-stamp", "--no-backup")
        self.assertEqual(done.returncode, 0, done.said)
        self.assertEqual(sibling_pdf.read_bytes(), marked)
        self.assertEqual((out_dir / "report.pdf").read_bytes(), b"%PDF-1.4\nnew-quarto\n%%EOF\n")

        # 2. -o other.pdf in the same folder leaves report.pdf beside source untouched.
        done_other = run_quarto("report.qmd", "-o", "other.pdf", "--no-stamp", "--no-backup")
        self.assertEqual(done_other.returncode, 0, done_other.said)
        self.assertEqual(sibling_pdf.read_bytes(), marked)
        self.assertEqual((self.folder / "other.pdf").read_bytes(), b"%PDF-1.4\nnew-quarto\n%%EOF\n")

        # 3. Marked PDF at the -o destination IS copied to out/.backups/ before replacement.
        (out_dir / "report.pdf").write_bytes(marked)
        done_dest = run_quarto("report.qmd", "-o", "out/report.pdf", "--no-stamp", "--no-backup")
        self.assertEqual(done_dest.returncode, 0, done_dest.said)
        self.assertIn("has marks in it", done_dest.stderr)
        self.assertEqual(sibling_pdf.read_bytes(), marked)
        self.assertEqual(self.kept_bytes("out/.backups"), [marked])

    def test_mdz_archive_cannot_turn_off_keep_marked_pdf(self):
        import zipfile
        import pdfmd  # noqa: F401
        from pdfmd_mdz import workspace
        from pdfmd_output import keep

        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        marked = _make_pdf_bytes("Highlight")
        manifest = json.dumps({"spec": {"version": "1.2.2"}, "mode": "document", "entryPoint": "report.md"})

        def make_mdz(name: str, files: dict[str, str]) -> Path:
            arc = self.folder / name
            with zipfile.ZipFile(arc, "w") as zf:
                zf.writestr("manifest.json", manifest)
                for rel, text in files.items():
                    zf.writestr(rel, text.encode("utf-8"))
            return arc

        cases = (
            ("frontmatter", {"report.md": "---\npdfmd-options:\n  keep-marked-pdf: false\n---\n\n" + DOCUMENT}),
            ("metadata", {"report.md": DOCUMENT, "metadata.yaml": "pdfmd-options:\n  keep-marked-pdf: false\n"}),
            ("folder-config", {"report.md": DOCUMENT, ".pdfmd/config.yaml": "options:\n  keep-marked-pdf: false\n"}),
        )
        for label, files in cases:
            with self.subTest(case=label):
                if (self.folder / ".backups").exists():
                    shutil.rmtree(self.folder / ".backups")
                arc = make_mdz(f"{label}.mdz", files)
                (self.folder / f"{label}.pdf").write_bytes(marked)
                done = self.run_pdfmd(*self.native(arc.name), log="off")
                self.assertEqual(done.returncode, 0, done.said)
                self.assertIn("has marks in it", done.stderr)
                self.assertEqual(self.kept_bytes(), [marked])

        # User's own config IS honoured for an .mdz archive.
        shutil.rmtree(self.folder / ".backups")
        user_cfg = self.write("user-config.yaml", "options:\n  keep-marked-pdf: false\n")
        arc = make_mdz("user-off.mdz", {"report.md": DOCUMENT})
        (self.folder / "user-off.pdf").write_bytes(marked)
        env = {**os.environ, "PDFMD_CONFIG": str(user_cfg), "PDFMD_BUILD_LOG": "off", "PDFMD_NO_PROMPT": "1"}
        done_user = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *self.native(arc.name)],
                                   cwd=self.folder, env=env, capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(done_user.returncode, 0, done_user.stdout + done_user.stderr)
        self.assertNotIn("has marks in it", done_user.stderr)
        self.assertEqual(self.kept_files(), [])

        # CLI -y metadata file outside the archive IS honoured.
        override = self.write("override.yaml", "pdfmd-options:\n  keep-marked-pdf: false\n")
        arc_cli = make_mdz("cli-off.mdz", {"report.md": DOCUMENT})
        (self.folder / "cli-off.pdf").write_bytes(marked)
        done_cli = self.run_pdfmd(*self.native(arc_cli.name), "-y", override.name, log="off")
        self.assertEqual(done_cli.returncode, 0, done_cli.said)
        self.assertNotIn("has marks in it", done_cli.stderr)
        self.assertEqual(self.kept_files(), [])

        # Also honoured/blocked when opened as a workspace (Colophon editing folder).
        arc_ws = make_mdz("ws-off.mdz", {"report.md": "---\npdfmd-options:\n  keep-marked-pdf: false\n---\n\n" + DOCUMENT})
        ws_root = self.folder / "ws"
        ws = workspace.open_archive(arc_ws, ws_root)
        try:
            self.assertTrue(keep.keep_marked_pdf_wanted(ws.folder / "report.md", []))
        finally:
            ws.close()

    def test_attach_links_file_attachments_do_not_count_as_marks(self):
        import pdfmd  # noqa: F401
        from pdfmd_output import keep
        from pypdf import PdfWriter
        from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, NumberObject, TextStringObject

        if not self._has_pypdf():
            self.skipTest("needs pypdf")
        self.write("data.txt", "attached\n")
        self.write("notes.md", "# One\n\nSee [data](data.txt).\n")
        first = self.run_pdfmd(*self.native("notes.md"), "--attach-links", log="off")
        self.assertEqual(first.returncode, 0, first.said)
        self.assertTrue((self.folder / "notes.pdf").is_file())
        second = self.run_pdfmd(*self.native("notes.md"), "--attach-links", log="off")
        self.assertEqual(second.returncode, 0, second.said)
        self.assertNotIn("output-pdf-marked", second.said)
        self.assertNotIn("WARN", second.stderr)
        self.assertEqual(self.kept_files(), [])

        def write_attachment_pdf(name: str, extra: dict, *, fs_name: str = "linked/data.txt", contents: str = "linked/data.txt") -> Path:
            writer = PdfWriter()
            page = writer.add_blank_page(width=200, height=200)
            filespec = writer._add_object(DictionaryObject({
                NameObject("/Type"): NameObject("/Filespec"),
                NameObject("/F"): TextStringObject(fs_name),
                NameObject("/UF"): TextStringObject(fs_name),
            }))
            annot = DictionaryObject({
                NameObject("/Type"): NameObject("/Annot"),
                NameObject("/Subtype"): NameObject("/FileAttachment"),
                NameObject("/Rect"): ArrayObject([FloatObject(10), FloatObject(10), FloatObject(22), FloatObject(22)]),
                NameObject("/FS"): filespec,
                NameObject("/Name"): NameObject("/Paperclip"),
                NameObject("/Contents"): TextStringObject(contents),
                NameObject("/F"): NumberObject(4),
                **extra,
            })
            page[NameObject("/Annots")] = ArrayObject([writer._add_object(annot)])
            path = self.folder / name
            with path.open("wb") as handle:
                writer.write(handle)
            return path

        # Legacy pdfmd --attach-links annotation (no /NM) counts as clean.
        legacy = write_attachment_pdf("legacy.pdf", {})
        self.assertEqual(keep.pdf_marks_status(legacy), "clean")

        own = {NameObject("/NM"): TextStringObject("pdfmd-attach-link:linked/data.txt")}
        self.assertEqual(keep.pdf_marks_status(write_attachment_pdf("own.pdf", own)), "clean")

        # User-added /FileAttachment annotations STILL count as marked.
        for label, kwargs in (
            ("custom contents", {"extra": {}, "contents": "My review attachment"}),
            ("reviewer author", {"extra": {NameObject("/T"): TextStringObject("Reviewer")}}),
            ("comment on pdfmd's own", {"extra": own, "contents": "Please redo this table"}),
            ("author on pdfmd's own", {"extra": {**own, NameObject("/T"): TextStringObject("Reviewer")}}),
            ("mismatched filespec", {"extra": {}, "fs_name": "notes.txt"}),
            ("non-linked path", {"extra": {}, "fs_name": "other/data.txt", "contents": "other/data.txt"}),
        ):
            with self.subTest(case=label):
                user_pdf = write_attachment_pdf("user.pdf", **kwargs)
                self.assertEqual(keep.pdf_marks_status(user_pdf), "marked")
                stderr = io.StringIO()
                with mock.patch.object(keep, "pdfmd_wrote", return_value=False), \
                        mock.patch.object(keep, "skim_attributes", return_value={}), \
                        contextlib.redirect_stderr(stderr):
                    keep.guard([user_pdf], self.folder / "notes.md", "pdf")
                self.assertIn("has marks in it", stderr.getvalue())


class OutputHardening(Project):
    """Error narrowing, fail-safe backup writes, concurrency and damaged inputs in lib/pdfmd_output/."""

    def kept_files(self, folder=".backups"):
        place = self.folder / folder
        return sorted(place.iterdir()) if place.is_dir() else []

    @unittest.skipIf(os.name == "nt", "Windows renames and never links")
    def test_copies_made_at_once_on_a_disk_without_hard_links_all_stay(self):
        import errno
        import threading
        import pdfmd  # noqa: F401
        from pdfmd_output import keep
        files = []
        for number in range(6):
            (self.folder / str(number)).mkdir()
            files.append(self.folder / str(number) / "same.pdf")
            files[-1].write_bytes(b"%PDF-1.4 " + str(number).encode())
        shared, copies, gate = self.folder / "shared", [], threading.Barrier(6)
        shared.mkdir()

        def one(path):
            gate.wait()
            copies.append(keep._write_kept_copy(path, shared, "{stem}.{date}{ext}", path, {}, {}))
        with mock.patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "no links here")):
            threads = [threading.Thread(target=one, args=(path,)) for path in files]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(sorted(path.read_bytes() for path in shared.iterdir()), sorted(path.read_bytes() for path in files))
        self.assertEqual(len(set(copies)), 6)

    @unittest.skipUnless(hasattr(os, "chflags") and sys.platform == "darwin", "a file locked in Finder")
    def test_the_copy_of_a_locked_pdf_is_made_once_and_is_not_locked(self):
        import stat
        import pdfmd  # noqa: F401
        from pdfmd_output import keep
        locked = self.folder / "locked.pdf"
        locked.write_bytes(b"%PDF-1.4 locked")
        os.chflags(locked, stat.UF_IMMUTABLE)
        self.addCleanup(os.chflags, locked, 0)
        first = keep.keep_copy(locked, self.folder / "notes.md", [])
        self.assertEqual(keep.keep_copy(locked, self.folder / "notes.md", []), first)
        self.assertEqual(self.kept_files(), [first])
        self.assertFalse(first.stat().st_flags & stat.UF_IMMUTABLE)

    @unittest.skipIf(os.name == "nt", "Windows renames and never links")
    def test_a_disk_without_hard_links_keeps_the_copy_all_the_same(self):
        import errno
        import pdfmd  # noqa: F401
        from pdfmd_output import keep
        marked = self.folder / "marked.pdf"
        for code in (errno.EPERM, errno.EIO, errno.EINVAL, errno.ENOENT):       # a cloud or network folder may give any
            with self.subTest(code=errno.errorcode[code]):
                marked.write_bytes(b"%PDF-1.4 " + str(code).encode())
                with mock.patch.object(os, "link", side_effect=OSError(code, "no links here")):
                    copy = keep.keep_copy(marked, self.folder / "notes.md", [])
                self.assertEqual(copy.read_bytes(), marked.read_bytes())
                self.assertEqual([item.name for item in copy.parent.iterdir() if item.name.endswith(".part")], [])

    def test_rewrite_handlers_propagate_bugs_and_handle_io_errors(self):
        import pdfmd
        import pdfmd_output

        doc = self.folder / "notes.md"
        with mock.patch.object(pdfmd, "first_pdfmd_option", side_effect=TypeError("bug")):
            with self.assertRaises(TypeError):
                pdfmd_output.rewrite_wanted(doc, [])
            with self.assertRaises(TypeError):
                pdfmd_output.rewrite_template(doc, [])

        for exc in (OSError("unreadable"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"),
                    ValueError("circular"), RuntimeError("symlink loop")):
            with self.subTest(exc=type(exc).__name__), mock.patch.object(pdfmd, "first_pdfmd_option", side_effect=exc):
                self.assertTrue(pdfmd_output.rewrite_wanted(doc, []))
                self.assertEqual(pdfmd_output.rewrite_template(doc, []), pdfmd_output.REWRITE_NAME)

        for bad in ("{n}\x00.pdf", "{n}\n.pdf", "{n}\r.pdf"):
            with self.subTest(template=bad), mock.patch.object(pdfmd, "first_pdfmd_option", return_value=bad):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(pdfmd_output.rewrite_template(doc, []), pdfmd_output.REWRITE_NAME)
                self.assertIn("rewrite-name", err.getvalue())

    def test_enospc_mid_copy_leaves_no_partial_backup_and_refuses_overwrite(self):
        import errno
        import pdfmd  # noqa: F401
        from pdfmd_base import UsageError
        from pdfmd_output import keep

        data = b"%PDF-1.4\n" + b"X" * 4096
        target = self.folder / "notes.pdf"
        target.write_bytes(data)

        def partial_copy2(src, dst, *args, **kwargs):
            Path(dst).write_bytes(Path(src).read_bytes()[:32])
            raise OSError(errno.ENOSPC, "No space left on device")

        def partial_copyfileobj(src, dst, *args, **kwargs):
            dst.write(src.read(32))
            dst.flush()
            raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch.object(shutil, "copy2", side_effect=partial_copy2), \
                mock.patch.object(shutil, "copyfileobj", side_effect=partial_copyfileobj), \
                mock.patch.object(keep, "pdfmd_wrote", return_value=False), \
                mock.patch.object(keep, "pdf_marks_status", return_value="marked"), \
                mock.patch.object(keep, "skim_attributes", return_value={}):
            with self.assertRaises(UsageError) as caught:
                keep.guard([target], self.folder / "notes.md", "pdf")
        self.assertIn("could not keep", str(caught.exception))
        self.assertEqual(self.kept_files(), [])
        self.assertEqual(target.read_bytes(), data)

    def test_concurrent_keep_copy_preserves_both_copies(self):
        import threading
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        bdir = self.folder / ".backups"
        bdir.mkdir()
        self.write("notes.md", f"---\npdfmd-options:\n  backup:\n    dir: '{bdir.as_posix()}'\n---\n\n" + DOCUMENT)
        dir_a, dir_b = self.folder / "a", self.folder / "b"
        dir_a.mkdir()
        dir_b.mkdir()
        data_a = b"%PDF-1.4\n" + b"A" * 200_000
        data_b = b"%PDF-1.4\n" + b"B" * 200_000
        src_a, src_b = dir_a / "notes.pdf", dir_b / "notes.pdf"
        src_a.write_bytes(data_a)
        src_b.write_bytes(data_b)

        barrier = threading.Barrier(2)
        results: list[Path | None] = [None, None]
        errors: list[BaseException | None] = [None, None]

        def worker(idx: int, src: Path):
            try:
                barrier.wait(timeout=5)
                results[idx] = keep.keep_copy(src, self.folder / "notes.md", [])
            except BaseException as exc:  # noqa: BLE001
                errors[idx] = exc

        t1 = threading.Thread(target=worker, args=(0, src_a))
        t2 = threading.Thread(target=worker, args=(1, src_b))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errors, [None, None])
        self.assertIsNotNone(results[0])
        self.assertIsNotNone(results[1])
        self.assertNotEqual(results[0], results[1])
        contents = {path.read_bytes() for path in self.kept_files()}
        self.assertEqual(contents, {data_a, data_b})

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "POSIX non-root chmod")
    def test_unreadable_same_size_old_backup_does_not_block_new_copy(self):
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        target = self.folder / "notes.pdf"
        first_data = b"%PDF-1.4\nAAAA\n"
        second_data = b"%PDF-1.4\nBBBB\n"
        target.write_bytes(first_data)
        first_copy = keep.keep_copy(target, self.folder / "notes.md", [])
        first_copy.chmod(0o000)
        self.addCleanup(first_copy.chmod, 0o644)
        target.write_bytes(second_data)
        second_copy = keep.keep_copy(target, self.folder / "notes.md", [])
        self.assertNotEqual(second_copy, first_copy)
        self.assertEqual(second_copy.read_bytes(), second_data)

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended attributes")
    def test_readonly_pdf_with_skim_xattrs_is_kept(self):
        import pdfmd  # noqa: F401
        from pdfmd_base import xattr
        from pdfmd_output import keep

        data = b"%PDF-1.4\n%%EOF\n"
        target = self.folder / "notes.pdf"
        target.write_bytes(data)
        xattr.set_xattr(target, "net_sourceforge_skim-app_notes", b"ro-skim")
        target.chmod(0o444)
        self.addCleanup(target.chmod, 0o644)
        stderr = io.StringIO()
        with mock.patch.object(keep, "pdfmd_wrote", return_value=False), \
                mock.patch.object(keep, "pdf_marks_status", return_value="marked"), \
                contextlib.redirect_stderr(stderr):
            keep.guard([target], self.folder / "notes.md", "pdf")
        copies = self.kept_files()
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), data)
        self.assertEqual(xattr.get_xattr(copies[0], "net_sourceforge_skim-app_notes"), b"ro-skim")
        copies[0].chmod(0o644)

    def test_zero_byte_pdf_with_skim_xattrs_is_kept(self):
        import pdfmd  # noqa: F401
        from pdfmd_base import xattr
        from pdfmd_output import keep

        target = self.folder / "notes.pdf"
        target.write_bytes(b"")

        def key_of(path):
            st = Path(path).stat()
            return (st.st_dev, st.st_ino)

        store = {key_of(target): {"net_sourceforge_skim-app_notes": b"zero-skim"}}

        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(keep, "pdfmd_wrote", return_value=False), \
                mock.patch.object(xattr, "list_xattrs", side_effect=lambda p: tuple(store.get(key_of(p), ()))), \
                mock.patch.object(xattr, "get_xattr", side_effect=lambda p, n: store.get(key_of(p), {}).get(n)), \
                mock.patch.object(xattr, "set_xattr", side_effect=lambda p, n, v: store.setdefault(key_of(p), {}).__setitem__(n, v)):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                keep.guard([target], self.folder / "notes.md", "pdf")
        copies = self.kept_files()
        self.assertEqual(len(copies), 1)
        self.assertEqual(store.get(key_of(copies[0])), {"net_sourceforge_skim-app_notes": b"zero-skim"})

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "POSIX non-root chmod")
    def test_unreadable_marked_pdf_and_readonly_backup_folder_refuse_overwrite(self):
        import pdfmd  # noqa: F401
        from pdfmd_base import UsageError
        from pdfmd_output import keep

        # Unreadable PDF refuses overwrite regardless of keep-marked-pdf
        for setting in ("true", "false"):
            with self.subTest(keep_marked_pdf=setting):
                sub = self.folder / f"unr_{setting}"
                sub.mkdir()
                doc = sub / "notes.md"
                doc.write_text(f"---\npdfmd-options:\n  keep-marked-pdf: {setting}\n---\n\n" + DOCUMENT, encoding="utf-8")
                target = sub / "notes.pdf"
                target.write_bytes(b"%PDF-1.4\nmarked\n")
                target.chmod(0o000)
                self.addCleanup(target.chmod, 0o644)
                with self.assertRaises(UsageError) as caught:
                    keep.guard([target], doc, "pdf")
                self.assertIn("could not keep", str(caught.exception))

        # Read-only backup folder refuses overwrite
        sub_ro = self.folder / "ro_bdir"
        sub_ro.mkdir()
        doc_ro = sub_ro / "notes.md"
        doc_ro.write_text(DOCUMENT, encoding="utf-8")
        target_ro = sub_ro / "notes.pdf"
        target_ro.write_bytes(b"%PDF-1.4\nmarked\n")
        bdir = sub_ro / ".backups"
        bdir.mkdir()
        bdir.chmod(0o555)
        self.addCleanup(bdir.chmod, 0o755)
        with mock.patch.object(keep, "pdfmd_wrote", return_value=False), \
                mock.patch.object(keep, "pdf_marks_status", return_value="marked"):
            with self.assertRaises(UsageError) as caught:
                keep.guard([target_ro], doc_ro, "pdf")
        self.assertIn("could not keep", str(caught.exception))
        self.assertEqual(target_ro.read_bytes(), b"%PDF-1.4\nmarked\n")

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "POSIX non-root chmod")
    def test_multi_destination_guard_failure_forgets_all_destinations_from_stale(self):
        import pdfmd  # noqa: F401
        from pdfmd_base import UsageError
        from pdfmd_output import keep, stale

        first = self.folder / "a.png"
        second = self.folder / "b.png"
        first.write_bytes(b"first\n")
        second.write_bytes(b"second\n")
        second.chmod(0o000)
        self.addCleanup(second.chmod, 0o644)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(UsageError):
                with stale.track():
                    stale.remember(first, sources=(self.folder / "notes.md",))
                    stale.remember(second, sources=(self.folder / "notes.md",))
                    keep.guard([first, second], self.folder / "notes.md", "png")
        self.assertNotIn("earlier build", stderr.getvalue())

    def test_is_settings_file_ignores_missing_path_when_config_missing(self):
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        self.assertFalse(keep.is_settings_file(self.folder / "does_not_exist.txt"))

    def test_damaged_build_record_with_nul_falls_safe_to_keep_copy(self):
        import pdfmd
        from pdfmd_buildinfo import record as rec_mod
        from pdfmd_output import keep

        doc = self.folder / "notes.md"
        out = self.folder / "notes.txt"
        out.write_bytes(b"precious\n")
        bdir = self.folder / pdfmd.LOCAL_CACHE_DIRNAME / "builds" / "notes"
        bdir.mkdir(parents=True)
        okey = rec_mod.output_key(out)
        ofp = rec_mod.output_fingerprint(out)
        (bdir / "20261229-120000-ok.log").write_bytes(
            f"pdfmd build record\nwritten:   {okey} {ofp}\ndocument:  /tmp/\x00evil\n".encode("utf-8")
        )
        self.assertFalse(keep.pdfmd_wrote(out, doc))
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            keep.guard([out], doc, "txt")
        self.assertIn("no record of writing", stderr.getvalue())
        self.assertEqual([p.read_bytes() for p in self.kept_files()], [b"precious\n"])

    def test_named_files_and_files_read_survive_cyclic_and_dag_yaml(self):
        import time
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        cyc_list: list = []
        cyc_list.append(cyc_list)
        cyc_dict: dict = {}
        cyc_dict["preamble"] = cyc_dict
        self.assertEqual(list(keep.named_files({"preamble": cyc_list})), [])
        self.assertEqual(list(keep.named_files(cyc_dict)), [])

        doc = self.folder / "cyclic.md"
        doc.write_text("---\ntitle: &a [*a]\npreamble: &p [*p]\n---\n\nBody.\n", encoding="utf-8")
        self.assertIsInstance(keep.files_read(doc, [".pdf"]), dict)

        lines = ["---", "a1: &a1 ['x.tex', 'y.tex']"]
        for lv in range(2, 26):
            lines.append(f"a{lv}: &a{lv} [*a{lv - 1}, *a{lv - 1}]")
        lines += ["preamble: *a25", "---", "Body."]
        dag_doc = self.folder / "dag.md"
        dag_doc.write_text("\n".join(lines), encoding="utf-8")
        t0 = time.perf_counter()
        self.assertIsInstance(keep.files_read(dag_doc, [".tex"]), dict)
        self.assertLess(time.perf_counter() - t0, 1.0)

    def test_pdf_marks_status_kept_broad_on_arbitrary_pypdf_errors(self):
        import zlib
        import pdfmd  # noqa: F401
        from pdfmd_output import keep

        try:
            import pypdf
        except ImportError:
            self.skipTest("needs pypdf")
        target = self.folder / "notes.pdf"
        target.write_bytes(b"")
        self.assertEqual(keep.pdf_marks_status(target), "unreadable")
        target.write_bytes(_make_pdf_bytes())
        for exc in (KeyError("k"), TypeError("t"), AttributeError("a"), NotImplementedError("n"),
                    ValueError("v"), zlib.error("z"), RecursionError("r"), OSError("o")):
            with self.subTest(exc=type(exc).__name__), mock.patch.object(pypdf, "PdfReader", side_effect=exc):
                self.assertEqual(keep.pdf_marks_status(target), "unreadable")


if __name__ == "__main__":
    unittest.main()
