"""Pasting a picture beside a Markdown text in Studio."""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401

from test_outside import Core, Folder, PNG, ROOT, command  # noqa: E402


class Paste(Folder):
    def setUp(self):
        super().setUp()
        self.root = self.top / "project"
        (self.root / "Chapter").mkdir(parents=True)
        self.note = self.root / "Chapter/notes.md"
        self.note.write_text("hello", encoding="utf-8")
        self.core = Core(self.root, build_command=command)
        self.addCleanup(self.core.close)

    def paste(self, data=PNG, status=201, **options):
        query = urlencode({"path": "Chapter/notes.md", **options})
        code, result = self.core.handle("POST", "/api/paste-picture?" + query, data)
        self.assertEqual(code, status, result)
        return result

    def test_a_new_file_each_time(self):
        first = self.paste()
        self.assertEqual(first["text"], "![](images/notes-1.png)")
        self.assertEqual(first["path"], "Chapter/images/notes-1.png")
        (self.root / first["path"]).write_bytes(b"changed")
        self.assertEqual(self.paste()["text"], "![](images/notes-2.png)")
        self.assertEqual((self.root / first["path"]).read_bytes(), b"changed")
        self.assertEqual((self.root / "Chapter/images/notes-2.png").read_bytes(), PNG)

    def test_paste_uses_the_same_names_as_insert_image(self):
        folder = self.note.parent / "images"
        folder.mkdir()
        (folder / "NOTES-1.jpg").write_bytes(b"keep")
        self.assertEqual(self.paste()["text"], "![](images/notes-2.png)")
        self.assertEqual(self.paste(pattern="{name}")["text"], "![](images/picture.png)")

    def test_included_text_links_from_the_document(self):
        self.core.document_of = lambda note: self.root / "book.md"
        result = self.paste()
        self.assertEqual(result["path"], "images/notes-1.png")
        self.assertEqual(result["text"], "![](images/notes-1.png)")

    def test_settings_and_escaped_links(self):
        result = self.paste(folder="My pics", pattern="({number}) {document}")
        self.assertEqual(result["text"], "![](My%20pics/%281%29%20notes.png)")
        self.assertEqual((self.root / "Chapter/My pics/(1) notes.png").read_bytes(), PNG)
        self.assertRegex(self.paste(pattern="{time}")["text"], r"images/[0-9]{14}\.png")

    def test_bad_data_or_path_creates_nothing(self):
        self.paste(b"not a picture", 400)
        self.paste(path="Chapter/missing.md", status=404)
        for options in ({"folder": "../outside"}, {"folder": "/tmp"}, {"folder": "C:/other"},
                        {"pattern": "../{number}"}, {"pattern": "x:stream"}, {"folder": ".git"}):
            with self.subTest(options=options):
                self.paste(status=400, **options)
        self.assertEqual(list(self.note.parent.iterdir()), [self.note])

    def test_vault_paths(self):
        config = self.root / ".obsidian"
        config.mkdir()
        first = self.paste()
        self.assertRegex(first["text"], r"^!\[\[Pasted image [0-9]{14}\.png\]\]$")
        self.assertTrue((self.root / first["path"]).is_file())
        for setting, expected in [("Assets", "Assets/"), ("Assets/", "Assets/"), ("./Media", "Chapter/Media/"),
                                  ("./", "Chapter/"), (".", "Chapter/"), ("/", "")]:
            (config / "app.json").write_text(json.dumps({"attachmentFolderPath": setting}), encoding="utf-8")
            result = self.paste()
            self.assertEqual(result["path"], expected + result["text"][3:-2])
            self.assertTrue((self.root / result["path"]).is_file())

    def test_trailing_slash_existing_case_folder_and_symlink_refusal(self):
        (self.note.parent / "Images").mkdir()
        result = self.paste(folder="images/")
        self.assertEqual(result["text"], "![](images/notes-1.png)")
        self.assertTrue((self.root / result["path"]).is_file())
        outside = self.top / "outside-pics"
        outside.mkdir()
        link = self.note.parent / "linked"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            return
        self.paste(folder="linked", status=403)
        self.assertEqual(list(outside.iterdir()), [])

    def test_copy_in_keeps_the_caption_and_uses_a_markdown_address_in_a_vault(self):
        (self.root / ".obsidian").mkdir()
        result = self.paste(copy="The harbour.png")
        self.assertEqual(result["link"], "../The%20harbour.png")
        self.assertEqual(result["path"], "The harbour.png")
        again = self.paste(copy="The harbour.png")
        self.assertEqual(again["link"], "../The%20harbour-2.png")
        self.paste(copy="../read.png", status=400)

    def test_vault_cannot_write_outside(self):
        config = self.root / ".obsidian"
        config.mkdir()
        (config / "app.json").write_text('{"attachmentFolderPath":"../escape"}', encoding="utf-8")
        self.paste(status=400)
        self.assertFalse((self.top / "escape").exists())

    def test_protected_archive(self):
        self.core.archive = SimpleNamespace(protected=True, archive=self.root / "book.mdz")
        try:
            self.assertEqual(self.paste(status=403)["code"], "protected")
        finally:
            self.core.archive = None

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_outside_picture_js_handles_attributes_and_file_urls(self):
        script = r"""
const assert = require("node:assert/strict"), fs = require("node:fs"), vm = require("node:vm");
const sandbox = { window: {} };
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
const { local, destination } = sandbox.window.AppOutsidePicture;
assert.deepEqual({ ...local("file:///C:/Photos/harbour.png", "report.md") },
  { name: "harbour.png", folder: "C:/Photos", src: "file:///C:/Photos/harbour.png" });
assert.deepEqual({ ...local("file://localhost/tmp/harbour.png", "report.md") },
  { name: "harbour.png", folder: "/tmp", src: "file://localhost/tmp/harbour.png" });
const lines = [
  '![cap](/tmp/harbour.png "Bay"){width=50%}',
  '![ref][p]{#fig:p}',
];
const starts = [0, lines[0].length + 1];
const r1 = destination({ dataset: { pos: `doc.md@1:1-1:${lines[0].length + 1}` }, title: "Bay" }, "/tmp/harbour.png", lines, starts);
assert.equal(lines[0].slice(r1.from, r1.to), "/tmp/harbour.png");
const r2 = destination({ dataset: { pos: `doc.md@2:1-2:${lines[1].length + 1}` }, title: "" }, "/tmp/harbour.png", lines, starts);
assert.equal(r2.reference, true);
assert.equal(lines[1].slice(r2.from - starts[1], r2.to - starts[1]), "[p]");
"""
        done = subprocess.run(["node", "-e", script, str(ROOT / "gui/web/js/outside-picture.js")],
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
