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


if __name__ == "__main__":
    unittest.main()
