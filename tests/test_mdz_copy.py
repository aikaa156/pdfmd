"""What the manifest of a new `.mdz` says and a copy keeps, and what a save tells (`lib/pdfmd_mdz/writer.py`, `save.py`)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from test_serve_mdz import Served  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import writer  # noqa: E402

FULL = {"spec": {"version": "1.2.2"}, "mode": "project", "entryPoint": "index.md", "title": "Notes of a team", "version": "2.1", "license": "MIT", "cover": "cover.png",
        "created": "2026-01-02T03:04:05Z", "author": {"name": "Ann", "url": "https://example.org"}, "producer": {"application": {"name": "Another"}, "core": {"name": "other"}},
        "x-other-app": {"keep": [1, None]}}


class Copies(Served):
    def manifest(self, archive: Path) -> dict:
        return json.loads(self.names(archive)["manifest.json"])

    def write(self, folder: Path, files: dict, name: str = "out.mdz") -> tuple[dict, str]:
        folder.mkdir(parents=True, exist_ok=True)
        for key, value in files.items():
            (folder / key).parent.mkdir(parents=True, exist_ok=True)
            (folder / key).write_bytes(value if isinstance(value, bytes) else value.encode("utf-8"))
        said = io.StringIO()
        with redirect_stdout(said), redirect_stderr(said):
            writer.write_mdz(folder / next(iter(files)), self.root / name, parts=[], metadata_files=[], skip_toc=True)
        return self.manifest(self.root / name), said.getvalue()

    def pdfmd(self, *words: str) -> str:
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *words], cwd=self.root, env=dict(os.environ), capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def assertKept(self, copy: dict, cover: bool = True) -> None:
        expected = {key: value for key, value in FULL.items() if key != "producer" and (cover or key != "cover")}
        self.assertEqual({key: value for key, value in copy.items() if key not in ("producer", "pdfmd")}, expected)
        self.assertEqual(copy["producer"], writer.producer())

    def test_a_copy_of_a_project_is_a_project_and_keeps_every_field(self):
        files = {"manifest.json": FULL, "index.md": "# Hi\n\n[a](b.md)\n", "b.md": "b\n", "cover.png": b"png"}
        archive = self.pack(files)
        self.pdfmd(str(archive), "-o", "copy.mdz")
        self.assertKept(self.manifest(self.root / "copy.mdz"))
        self.serve(archive)
        self.ask("PUT", "/api/mdz", {"editing": True})
        said = io.StringIO()
        with redirect_stdout(said), redirect_stderr(said):
            writer.write_mdz(self.space.folder / "index.md", self.root / "window.mdz", parts=[], metadata_files=[])
            writer.write_mdz(self.space.folder / "index.md", self.root / "bare.mdz", parts=[], metadata_files=[], skip_file=lambda rel, full: rel == "cover.png")
        self.assertKept(self.manifest(self.root / "window.mdz"))
        self.assertKept(self.manifest(self.root / "bare.mdz"), cover=False)

    def test_a_new_manifest_has_a_title_and_names_the_program(self):
        for text, title in (("---\nlang: en\n---\n\n```\n# no\n```\n\n## The *first* [heading](a.md) {#x .y}\n\n# Next\n", "The first heading"), ("only text\n", "report"),
                            ("Under a line\n============\n\ntext\n", "Under a line"), ("<!--\n# hidden\n-->\n# Snake_case \\# 1 ##\n", "Snake_case # 1"), ("---\ntitle: Its own\n---\n# Another\n", "Its own")):
            with self.subTest(text):
                made, _ = self.write(self.root / "p", {"report.md": text})
                self.assertEqual((made["title"], made["producer"]["application"]["name"]), (title, "pdfmd"))
                self.assertEqual(made["producer"]["application"]["version"], pdfmd.PDFMD_VERSION)

    def test_one_that_a_save_makes_names_the_program(self):
        archive = self.pack({"index.md": "# Hi there\n"})
        self.serve(archive)
        self.ask("PUT", "/api/mdz", {"editing": True})
        Served.write(self, "# Hi there\n\nmore\n", "index.md")
        self.ask("POST", "/api/mdz", {})
        made = self.manifest(archive)
        self.assertEqual((made.get("title"), made["producer"], made["entryPoint"]), (None, writer.producer(), "index.md"))

    def test_a_title_from_the_text_goes_with_it_and_is_not_put_above_it(self):
        from pdfmd_mdz import manifest, route

        made, _ = self.write(self.root / "p", {"report.md": "# Hi there\n"})
        told = lambda data: route.below_everything(manifest.parse(json.dumps(data).encode()), self.root).get("title")  # noqa: E731
        self.assertEqual((told(made), told({**made, "title": "By another program"})), (None, "By another program"))
        os.rename(self.root / "out.mdz", self.root / "report.mdz")
        self.serve(self.root / "report.mdz")
        self.ask("PUT", "/api/mdz", {"editing": True})
        Served.write(self, "# Another\n")
        self.ask("POST", "/api/mdz", {})
        self.assertEqual(self.manifest(self.root / "report.mdz")["title"], "Another")
        with redirect_stderr(io.StringIO()):
            writer.write_mdz(self.space.folder / "report.md", self.root / "copy.mdz", parts=[], metadata_files=[], skip_toc=True)
            Served.write(self, "---\ntitle: Its own\n---\n")
            writer.write_mdz(self.space.folder / "report.md", self.root / "own.mdz", parts=[], metadata_files=[], skip_toc=True)
        self.assertEqual(self.manifest(self.root / "copy.mdz")["title"], "Another")
        own = self.manifest(self.root / "own.mdz")
        self.assertEqual((own["title"], own["pdfmd"].get("title"), told(own)), ("Its own", None, "Its own"))

    def test_a_markdown_file_that_is_not_utf8_is_named(self):
        _, said = self.write(self.root / "p", {"a.md": "a\n", "sub/b.md": "é\n".encode("latin-1"), "c.txt": "é\n".encode("latin-1")})
        self.assertIn("sub/b.md is not UTF-8", said)
        self.assertNotIn("c.txt", said)

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "needs symbolic links")
    def test_a_folder_that_is_a_link_goes_in_with_its_files(self):
        from pdfmd_mdz import share

        away = self.root / "pictures"
        (away / "deep").mkdir(parents=True)
        (away / "deep" / "p.png").write_bytes(b"png")
        folder = self.root / "p"
        folder.mkdir()
        (folder / "linked").symlink_to(away, target_is_directory=True)
        (away / "back").symlink_to(folder, target_is_directory=True)
        _, said = self.write(folder, {"a.md": "![x](linked/deep/p.png)\n"})
        self.assertEqual(self.names(self.root / "out.mdz")["linked/deep/p.png"], b"png")
        self.assertIn("link to one that it lies in", said)
        self.assertNotIn("linked/back/a.md", self.names(self.root / "out.mdz"))
        with redirect_stderr(io.StringIO()):
            files, folders = share._collect_project_files(folder, None)
        self.assertEqual(([name for name, _, _ in files], folders), (["a.md", "linked/deep/p.png"], ["linked"]))

    def test_a_save_says_which_files_it_packed_again(self):
        archive = self.root / "report.mdz"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as packed:
            packed.writestr("report.md", "# Hi\n")
            packed.writestr("notes.md", "n\n", zipfile.ZIP_BZIP2)
        self.serve(archive)
        self.ask("PUT", "/api/mdz", {"editing": True})
        Served.write(self, "# Hi\n\nmore\n")
        self.assertEqual(self.ask("POST", "/api/mdz", {"main": "report.md"})["repacked"], ["notes.md"])
        with zipfile.ZipFile(archive) as packed:
            self.assertLessEqual({info.compress_type for info in packed.infolist()}, {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
        Served.write(self, "# Hi\n\nagain\n")
        self.assertEqual(self.ask("POST", "/api/mdz", {})["repacked"], [])


if __name__ == "__main__":
    unittest.main()
