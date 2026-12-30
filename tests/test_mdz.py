"""`.mdz` read by pdfmd (docs/design/mdz.md, step 1): the container, the manifest, the first file, and code that stays where it is."""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
import warnings
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from pandoc_support import needs_pandoc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import HELD, container, manifest, route  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def entry(name: str, mode: int = 0, flags: int = 0) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = mode << 16
    info.flag_bits |= flags
    return info


class Base(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()

    def pack(self, files, name="x.mdz") -> Path:
        """``files``: a mapping, or a list of (name or ZipInfo, contents) for names that a mapping cannot hold twice."""
        path = self.root / name
        with warnings.catch_warnings(), zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            warnings.simplefilter("ignore")                          # (Python warns about a name written twice)
            for key, value in files.items() if isinstance(files, dict) else files:
                archive.writestr(key, json.dumps(value) if isinstance(value, dict) else value)
        return path

    def refused(self, files, code, limits=None, lenient=False):
        with self.assertRaises(container.MdzError) as caught:
            found = container.read(self.pack(files), limits or container.Limits(), lenient)
            target = self.root / "out"
            target.mkdir(exist_ok=True)
            container.unpack(found, target, route.place)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)


class Names(Base):
    def test_names_that_may_not_stand_in_an_archive(self):
        for name in ("/a.md", "../a.md", "a/../b.md", "./a.md", "a//b.md", "a\\b.md", "C:a.md", "a?.md", "a*.md", 'a".md', "a<b.md", "a|b.md", "a\x07.md",
                     "a\x7f.md"):
            with self.subTest(name=name):
                self.assertIsNotNone(container.name_problem(name))
        for name in ("a.md", "a/b c/d.md", "CON.md", "end.", ".hidden", "é.md", "..a.md"):
            with self.subTest(name=name):
                self.assertIsNone(container.name_problem(name))

    def test_a_bad_name_refuses_the_archive_and_lenient_leaves_that_file_out(self):
        files = {"index.md": "x", "../out.md": "y"}
        self.assertIn("leads out", self.refused(files, "ERR_PATH_INVALID"))
        found = container.read(self.pack(files), container.Limits(), lenient=True)
        self.assertEqual((list(found.files), [name for name, _ in found.left_out]), (["index.md"], ["../out.md"]))

    def test_twice_the_same_name_also_in_another_unicode_form(self):
        self.refused([("a.md", "1"), ("a.md", "2")], "ERR_DUPLICATE_PATH")
        self.refused([("é.md", "1"), (unicodedata.normalize("NFD", "é.md"), "2")], "ERR_DUPLICATE_PATH")

    def test_a_file_that_is_also_a_folder_in_either_order(self):
        self.refused([("a", "1"), ("a/b.md", "2")], "ERR_PATH_CONFLICT")
        self.refused([("a/b.md", "2"), ("a", "1")], "ERR_PATH_CONFLICT")
        self.refused([("a", "1"), ("a/", "")], "ERR_PATH_CONFLICT")
        self.refused([("a/b/c.md", "1"), ("a/b", "2")], "ERR_PATH_CONFLICT")
        self.refused([("a/b/c.md", "1"), ("a/b/c.md/d.md", "2")], "ERR_PATH_CONFLICT")

    def test_folders_that_only_names_make_count_and_cost_no_time(self):
        """Unpacking makes every folder of a name. A small archive of very long names must neither take minutes to read nor make a million folders."""
        deep = [(f"{n}/" + "a/" * 9000 + "x.md", "") for n in range(20)]
        started = time.monotonic()
        self.refused(deep, "ERR_LIMIT_EXCEEDED")
        self.assertLess(time.monotonic() - started, 5)
        few = [("a/b/c/one.md", "1"), ("a/b/c/two.md", "2"), ("a/b/", "")]
        self.refused(few, "ERR_LIMIT_EXCEEDED", container.Limits(files=2))
        self.assertEqual(len(container.read(self.pack(few), container.Limits(files=3)).files), 2, "a folder counts once")

    def test_folders_may_be_named_or_not(self):
        found = container.read(self.pack([("a/", ""), ("a/b.md", "x"), ("c/d.md", "y")]), container.Limits())
        self.assertEqual((list(found.files), found.folders), (["a/b.md", "c/d.md"], ["a"]))

    def test_names_that_differ_in_case_are_told_and_never_written_over(self):
        found = container.read(self.pack({"A.md": "one", "a.md": "two"}), container.Limits())
        self.assertEqual([code for code, _ in found.notes], ["case-collision"])
        kept = container.unpack(found, self.root, route.place)
        self.assertEqual((self.root / "A.md").read_text(encoding="utf-8"), "one")
        self.assertEqual([name for name, _ in kept], [] if len(list(self.root.glob("*.md"))) == 2 else ["a.md"])

    def test_a_utf8_name_without_its_flag(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("caf\u00e9.md", "x")
        raw = bytearray(data.getvalue())
        for mark, place in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):          # the flag stands in the file's own header and in the directory
            at = raw.index(mark) + place
            raw[at + 1] &= ~0x08
        path = self.root / "x.mdz"
        path.write_bytes(raw)
        found = container.read(path, container.Limits())
        self.assertEqual(list(found.files), ["caf\u00e9.md"])
        self.assertEqual(container.read_file(found, "caf\u00e9.md"), b"x")

    def test_the_directory_has_the_last_word_on_a_name(self):
        """MDZip's specification, 4: a consumer uses the name in the central directory when a file's own header says another one."""
        for name, other in (("index.md", b"other.md"), ("index.md", b"\xff\xfe\x80aa.md"), ("caf\u00e9.md", b"cafe1.md"), ("cafe.md", b"caf\xe9.md")):
            with self.subTest(name=name, other=other):
                path = self.pack({name: "# Text\n", "b.md": "# B\n"})
                raw = bytearray(path.read_bytes())
                stored = name.encode("utf-8")
                self.assertEqual((bytes(raw[30:30 + len(stored)]), len(other)), (stored, len(stored)))      # the first header of the file
                raw[30:30 + len(stored)] = other
                path.write_bytes(raw)
                found = container.read(path, container.Limits())
                self.assertEqual(sorted(found.files), sorted([name, "b.md"]))
                self.assertEqual(container.read_file(found, name), b"# Text\n")
                with container.open_zip(path) as archive:                                            # what a save reads
                    self.assertEqual(archive.read("b.md"), b"# B\n")
                out = self.root / f"out-{other.hex()}"
                out.mkdir()
                self.assertEqual(container.unpack(found, out, route.place), [])
                self.assertEqual((out / name).read_bytes(), b"# Text\n")

    def test_a_header_that_is_not_there_is_still_an_error(self):
        for name, at, wrong in (("index.md", 0, b"nope"), ("caf\u00e9.md", 33, b"\xff\xff")):              # the second: marked as UTF-8, and it is not
            with self.subTest(name=name):
                path = self.pack({name: "# Text\n"})
                raw = bytearray(path.read_bytes())
                raw[at:at + len(wrong)] = wrong
                path.write_bytes(raw)
                found = container.read(path, container.Limits())
                with self.assertRaises(container.MdzError) as caught:
                    container.read_file(found, name)
                self.assertEqual(caught.exception.code, "ERR_ZIP_INVALID")

    def test_what_windows_cannot_hold_stays_in_the_archive(self):
        found = container.read(self.pack({"CON.md": "x", "index.md": "y"}), container.Limits())
        self.assertEqual([name for name, _ in container.unpack(found, self.root, route.place)], ["CON.md"])

    def test_a_link_is_named_and_not_made(self):
        found = container.read(self.pack([(entry("l.md", stat.S_IFLNK | 0o777), "/etc/hosts"), ("index.md", "x")]), container.Limits())
        self.assertEqual((found.links, list(found.files)), (["l.md"], ["index.md"]))
        container.unpack(found, self.root, route.place)
        self.assertFalse(os.path.lexists(self.root / "l.md"))


class Sizes(Base):
    def test_no_zip(self):
        path = self.root / "x.mdz"
        path.write_bytes(b"7z\xbc\xaf\x27\x1c0000")
        with self.assertRaises(container.MdzError) as caught:
            container.read(path, container.Limits())
        self.assertEqual(caught.exception.code, "ERR_ZIP_INVALID")
        self.assertIn("7z", str(caught.exception))

    def test_every_limit_and_zero_is_none(self):
        files = {"a.md": "x" * 5000, "b.md": "y" * 5000}
        for values in ({"files": 1}, {"file_bytes": 4999}, {"total_bytes": 9999}, {"ratio": 10, "ratio_from_bytes": 1000}):
            with self.subTest(values=values):
                self.refused(files, "ERR_LIMIT_EXCEEDED", container.Limits(**values))
        open_ended = container.Limits(files=0, file_bytes=0, total_bytes=0, ratio=0)
        self.assertEqual(len(container.read(self.pack(files), open_ended).files), 2)

    def test_the_growth_counts_from_a_size_on(self):
        files = {"a.md": "x" * 5000}
        self.assertEqual(len(container.read(self.pack(files), container.Limits(ratio=10, ratio_from_bytes=5000)).files), 1)

    def lying(self, size: int) -> Path:
        """An archive whose directory gives ``a.md`` another size than it has."""
        path = self.pack({"a.md": "x" * 5000})
        raw = bytearray(path.read_bytes())
        at = raw.index(b"PK\x01\x02") + 24
        raw[at:at + 4] = size.to_bytes(4, "little")
        path.write_bytes(raw)
        return path

    def test_a_size_that_is_not_true(self):
        for size in (100, 9000):
            with self.subTest(size=size), self.assertRaises(container.MdzError) as caught:
                container.read_file(container.read(self.lying(size), container.Limits()), "a.md")
            self.assertIn(caught.exception.code, ("ERR_LIMIT_EXCEEDED", "ERR_ZIP_INVALID"))

    def test_encrypted(self):
        path = self.pack({"a.md": "x"})
        raw = bytearray(path.read_bytes())
        raw[raw.index(b"PK\x01\x02") + 8] |= 1
        path.write_bytes(raw)
        with self.assertRaises(container.MdzError) as caught:
            container.read(path, container.Limits())
        self.assertEqual(caught.exception.code, "ERR_ZIP_ENCRYPTED")


class Damaged(Base):
    def test_a_damaged_lzma_member_is_said_and_not_thrown(self):
        path = Path(tempfile.mkdtemp()) / "x.mdz"
        self.addCleanup(lambda: (path.unlink(), path.parent.rmdir()))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_LZMA) as archive:
            archive.writestr("index.md", "text " * 500)
        data = bytearray(path.read_bytes())
        at = data.index(b"index.md") + len("index.md")
        data[at + 4:at + 9] = b"\xff" * 5                   # the settings of the packed text
        path.write_bytes(data)
        with self.assertRaises(container.MdzError) as caught:
            container.read_file(container.read(path, container.Limits()), "index.md")
        self.assertEqual(caught.exception.code, "ERR_ZIP_INVALID")


class Manifests(Base):
    def code(self, text) -> str:
        with self.assertRaises(container.MdzError) as caught:
            manifest.parse(text if isinstance(text, bytes) else text.encode())
        return caught.exception.code

    def test_what_is_wrong_is_never_passed_over(self):
        for text in ("[]", "{", "", b"\xff\xfe{}", '{"spec": "1"}', '{"spec": {"version": 1}}', '{"spec": {"version": "1.0"}}', '{"spec": null}',
                     '{"mode": null}', '{"mode": 3}', '{"a": NaN}', '{"a": Infinity}', "[" * 200000):
            with self.subTest(text=text[:40]):
                self.assertEqual(self.code(text), "ERR_MANIFEST_INVALID")
        self.assertEqual(self.code('{"spec": {"version": "2.0.0"}}'), "ERR_VERSION_UNSUPPORTED")
        for mode in ("book", "Document"):
            self.assertEqual(self.code(json.dumps({"mode": mode})), "ERR_MODE_UNSUPPORTED")
        for name in (None, 3, "", "a.txt", "/a.md", "../a.md", "a/", "a\\b.md", "././a.md"):
            with self.subTest(entry=name):
                self.assertEqual(self.code(json.dumps({"entryPoint": name})), "ERR_ENTRYPOINT_INVALID")

    def test_what_is_right(self):
        for data in ({}, {"spec": {}}, {"spec": {"version": "1.99.3"}}, {"spec": {"version": "1.0.0-rc.1+b"}}, {"unknown": [1]}):
            with self.subTest(data=data):
                found = manifest.parse(json.dumps(data).encode())
                self.assertEqual((found.data, found.notes, found.mode), (data, [], "document"))
        self.assertEqual(manifest.parse(b'{"entryPoint": "./a/B.Markdown"}').entry, "a/B.Markdown")

    def test_what_is_told(self):
        def codes(text):
            return [code for code, _ in manifest.parse(text.encode()).notes]
        self.assertEqual(codes('{"title": "a", "title": "b"}'), ["manifest-duplicate"])
        many = "{" + ", ".join(f'"k{number}": 1' for number in range(200_000)) + ', "k7": 2}'
        began = time.monotonic()
        self.assertEqual(codes(many), ["manifest-duplicate"])
        self.assertLess(time.monotonic() - began, 20, "a long manifest took minutes")
        self.assertEqual(codes('{"title": 3, "keywords": "a", "author": "b"}'), ["manifest-field"] * 3)
        self.assertEqual(codes('{"spec": {"version": "0.9.0"}}'), ["spec-old"])
        self.assertEqual(codes('\ufeff{}'), ["manifest-bom"])


class FirstFile(Base):
    def first(self, names, data=None):
        found = container.read(self.pack({name: "x" for name in names}), container.Limits())
        return manifest.first_file(found, manifest.parse(json.dumps(data or {}).encode()))

    def test_the_four_rules(self):
        for names, wanted in ((["index.md", "a.md"], "index.md"), (["README.md", "a.md"], "a.md"), (["readme.markdown", "b/c.md"], "readme.markdown"),
                              (["License.md", "CHANGELOG.md", "one.md", "sub/two.md"], "one.md"), (["index.md", "Index.md"], "index.md")):
            with self.subTest(names=names):
                self.assertEqual(self.first(names), wanted)
        self.assertEqual(self.first(["index.md", "b/two.md"], {"entryPoint": "b/two.md"}), "b/two.md")

    def test_no_guess(self):
        for names in (["a.md", "b.md"], ["README.md", "AGENTS.md"], ["sub/a.md"], ["a.txt"], ["INDEX.md", "a.md"]):
            with self.subTest(names=names), self.assertRaises(container.MdzError) as caught:
                self.first(names)
            self.assertEqual(caught.exception.code, "ERR_ENTRYPOINT_UNRESOLVED")

    def test_a_named_file_that_is_not_there_is_no_reason_to_take_another(self):
        for name in ("b.md", "Index.md"):
            with self.subTest(name=name), self.assertRaises(container.MdzError) as caught:
                self.first(["index.md"], {"entryPoint": name})
            self.assertEqual(caught.exception.code, "ERR_ENTRYPOINT_MISSING")

    def test_a_name_in_another_unicode_form_is_the_same_name(self):
        plain = unicodedata.normalize("NFD", "é.md")
        self.assertEqual(self.first([plain, "a.md"], {"entryPoint": "é.md"}), plain)


class Runs(Base):
    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.work = self.root / "work"
        self.home.mkdir()
        self.work.mkdir()
        self.env = {**os.environ, "XDG_CONFIG_HOME": str(self.home / "c"), "XDG_CACHE_HOME": str(self.home / "k"), "XDG_DATA_HOME": str(self.home / "d"),
                    "APPDATA": str(self.home / "c"), "LOCALAPPDATA": str(self.home / "d"),
                    "TMPDIR": str(self.home), "PDFMD_NO_PROMPT": "1"}
        self.env.pop("PDFMD_CONFIG", None)

    def pack(self, files, name="x.mdz"):
        path = super().pack(files, name)
        return path.replace(self.work / name) if self.work.is_dir() else path

    def config(self, text: str) -> None:
        folder = self.home / "c" / "pdfmd"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.yaml").write_text(text, encoding="utf-8")

    def run_pdfmd(self, *args, status=0) -> str:
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *args], cwd=self.work, env=self.env, capture_output=True, text=True,
                              encoding="utf-8", stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, status, done.stdout + done.stderr)
        return done.stdout + done.stderr


class Commands(Runs):
    def test_list_check_and_unpack(self):
        self.pack({"manifest.json": {"entryPoint": "docs/a.md", "title": 3}, "docs/a.md": "# A\n", "p.png": PNG, ".latexmkrc": "1;"})
        listed = self.run_pdfmd("x.mdz", "--list")
        self.assertIn("docs/a.md  (opens first)", listed)
        self.assertIn("4 files", listed)
        self.assertIn("`title` in manifest.json is not a text", self.run_pdfmd("--check", "x.mdz"))
        self.run_pdfmd("--unpack", "x.mdz")
        self.assertEqual((self.work / "x" / "p.png").read_bytes(), PNG)
        self.assertTrue((self.work / "x" / ".latexmkrc").is_file())          # unpacked, a file like any other
        self.assertIn("nothing is written over", self.run_pdfmd("--unpack", "x.mdz", status=1))
        self.run_pdfmd("--unpack", "x.mdz", "-o", "other")
        self.assertTrue((self.work / "other" / "docs" / "a.md").is_file())

    def test_refusals_name_the_way_on(self):
        self.pack({"a.md": "# A\n", "b.md": "# B\n"})
        for args in (("x.mdz",), ("--check", "x.mdz")):
            self.assertIn("--entry NAME opens one: a.md, b.md", self.run_pdfmd(*args, status=1))
        self.assertIn("no such file in it", self.run_pdfmd("x.mdz", "--entry", "c.md", status=1))
        self.pack({"index.md": "# A\n", "manifest.json": "{"}, "m.mdz")
        self.assertIn("--mdz-lenient", self.run_pdfmd("--check", "m.mdz", status=1))
        self.assertIn("as if it had no manifest", self.run_pdfmd("--check", "m.mdz", "--mdz-lenient"))
        self.pack({"index.md": "x", "../o.md": "y"}, "n.mdz")
        self.assertIn("leaves such files out", self.run_pdfmd("--unpack", "n.mdz", status=1))
        self.run_pdfmd("--unpack", "n.mdz", "--mdz-lenient")
        self.assertEqual([path.name for path in (self.work / "n").rglob("*")], ["index.md"])

    def test_the_wrong_company(self):
        self.pack({"index.md": "x"})
        (self.work / "a.md").write_text("# A\n", encoding="utf-8")
        for args in (("x.mdz", "a.md"), ("-r", "x.mdz"), ("x.mdz", "--watch"), ("--history", "x.mdz"), ("a.md", "--entry", "b.md"), ("a.md", "--mdz-lenient"),
                     ("none.mdz",)):
            with self.subTest(args=args):
                self.run_pdfmd(*args, status=1)
        self.run_pdfmd("x.mdz", "--profile", "agent", status=2)

    def test_limits_are_the_persons_own_settings(self):
        self.pack({"index.md": "x", "b.txt": "y"})
        self.config("options: {mdz-max-files: 1}\n")
        self.assertIn("mdz-max-files", self.run_pdfmd("--check", "x.mdz", status=1))
        self.pack({"index.md": "x" * 90000, "manifest.json": {"title": "t" * 3000}}, "big.mdz")
        for name, value in (("mdz-max-file-mb", 0.01), ("mdz-max-total-mb", 0.01), ("mdz-max-manifest-mb", 0.001)):
            self.config(f"options: {{{name}: {value}}}\n")
            self.assertIn(f"({name})", self.run_pdfmd("--check", "big.mdz", status=1))
        self.config("options: {mdz-max-ratio: 10, mdz-ratio-from-mb: 0.01}\n")
        self.assertIn("(mdz-max-ratio)", self.run_pdfmd("--check", "big.mdz", status=1))
        self.config("options: {mdz-max-ratio: 10}\n")                       # (from 1 MB on)
        self.run_pdfmd("--check", "big.mdz")
        self.config("options: {mdz-max-files: 0}\n")
        self.run_pdfmd("--check", "x.mdz")
        self.config("options: {mdz-max-files: many}\n")
        self.assertIn("100000 is used", self.run_pdfmd("--check", "x.mdz"))

    @needs_pandoc(3, 1, 3)
    def test_a_build(self):
        self.pack({"manifest.json": {"title": "The guide", "language": "fr", "author": {"name": "A. Writer"}, "entryPoint": "docs/a.md",
                                     "pandoc": {"bibliography": "refs.bib", "csl": "../none.csl"}},
                   "docs/a.md": "# A\nA list right after a line:\n- one\n- two\n\n![p](../p.png)\n\n[@doe] ==plain== %%kept%%\n", "p.png": PNG,
                   "refs.bib": "@book{doe, title={Book}, author={Doe, Jane}, year={2020}}"})
        said = self.run_pdfmd("x.mdz", "--to", "html")
        page = (self.work / "x.html").read_text(encoding="utf-8")
        for part in ("<li>one</li>", "data:image/png", "Doe 2020", "==plain==", "%%kept%%", "The guide", 'lang="fr"', "A. Writer"):
            self.assertIn(part, page)
        self.assertNotIn("pdfmd-mdz-", said)                                 # the scratch folder is not shown
        self.assertEqual([path for path in self.home.glob("pdfmd-mdz-*")], [])

    @needs_pandoc(3, 1, 3)
    def test_the_text_has_the_last_word_and_a_project_of_pdfmds_own_its_flavour(self):
        files = {"manifest.json": {"title": "Below"}, "index.md": "---\ntitle: Above\n---\n\n==marked==\n"}
        self.pack(files)
        self.run_pdfmd("x.mdz", "--to", "html")
        page = (self.work / "x.html").read_text(encoding="utf-8")
        self.assertIn("Above", page)
        self.assertNotIn("Below", page)
        self.assertIn("==marked==", page)
        self.pack({**files, "manifest.json": {"pdfmd": {}}}, "own.mdz")
        self.run_pdfmd("own.mdz", "--to", "html")
        self.assertNotIn("==marked==", (self.work / "own.html").read_text(encoding="utf-8"))

    @needs_pandoc(3, 1, 3)
    def test_several_formats_a_folder_and_a_project(self):
        self.pack({"manifest.json": {"mode": "project", "entryPoint": "b.md"}, "a.md": "# A\n", "b.md": "# B\n", "p.png": PNG})
        said = self.run_pdfmd("x.mdz", "--to", "html,latex")
        self.assertIn("separate documents", said)
        self.assertIn("names pictures that stay in", said)
        (self.work / "o").mkdir()
        self.run_pdfmd("x.mdz", "--entry", "a.md", "--to", "html", "-o", "o")
        self.assertIn("A", (self.work / "o" / "x.html").read_text(encoding="utf-8"))
        self.assertTrue((self.work / "x.html").is_file() and (self.work / "x.tex").is_file())


class WithoutAName(Runs):
    """A bare `pdfmd` and `pdfmd NAME` find an archive where no Markdown file answers."""

    TEXT = "# {}\n\nText.\n"

    def setUp(self):
        super().setUp()
        self.env["PATH"] = str(self.home)                                    # no Pandoc: the built-in renderer is enough here

    def made(self) -> list[str]:
        return sorted(path.name for path in self.work.iterdir() if path.suffix == ".pdf")

    def test_the_only_archive_of_a_folder(self):
        self.pack({"index.md": self.TEXT.format("One")}, "report.mdz")
        self.assertIn("bare pdfmd builds report.mdz", self.run_pdfmd("--which"))
        said = self.run_pdfmd("--no-stamp")
        self.assertIn("AUTO MDZ   report.mdz", said)
        self.assertEqual(self.made(), ["report.pdf"])

    def test_a_bare_run_keeps_its_options(self):
        self.pack({"index.md": self.TEXT.format("One")}, "Two Words.MDZ")
        self.run_pdfmd("-o", "made.pdf", "--quiet")
        self.assertEqual(self.made(), ["made.pdf"])

    def test_the_record_of_a_bare_run(self):
        self.pack({"index.md": self.TEXT.format("One")}, "report.mdz")
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "--json"], cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8",
                              stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("report.pdf", json.dumps(json.loads(done.stdout)))

    def test_markdown_comes_first(self):
        self.pack({"index.md": self.TEXT.format("One")}, "report.mdz")
        (self.work / "notes.md").write_text(self.TEXT.format("Notes"), encoding="utf-8")
        self.run_pdfmd()
        self.assertEqual(self.made(), ["notes.pdf"])
        self.assertIn("report.mdz", self.run_pdfmd("--which", "report"))
        (self.work / "report.md").write_text(self.TEXT.format("Report"), encoding="utf-8")
        self.assertIn("report.md\n", self.run_pdfmd("--which", "report"))

    def test_a_name_without_its_ending(self):
        self.pack({"index.md": self.TEXT.format("One")}, "Report.v2.mdz")
        (self.work / "report.v2 old.md").write_text(self.TEXT.format("Old"), encoding="utf-8")      # begins so: a guess, and an exact name goes before it
        self.run_pdfmd("report.v2")
        self.assertEqual(self.made(), ["Report.v2.pdf"])
        self.assertIn("ARCHIVE", self.run_pdfmd("report.v2", "--check"))

    def test_what_is_no_name_of_an_archive(self):
        self.pack({"index.md": self.TEXT.format("One")}, "report.mdz")
        for name in ("report.md", "rep", "rep*", "report.docx"):
            with self.subTest(name=name):
                self.assertNotIn("ARCHIVE", self.run_pdfmd(name, status=1))
        self.assertEqual(self.made(), [])

    def test_several_archives(self):
        for age, name in enumerate(("draft of it.mdz", "report.mdz", "other.mdz")):
            path = self.pack({"index.md": self.TEXT.format(name)}, name)
            os.utime(path, (1_700_000_000 + age, 1_700_000_000 + age))
        said = self.run_pdfmd()
        self.assertEqual(self.made(), ["other.pdf"])
        self.assertIn("report.mdz", said)                                    # the others are named
        said = self.run_pdfmd("--no-auto", "priority", status=1)
        self.assertIn("Name one of them", said)

    def test_other_commands_open_nothing(self):
        self.pack({"index.md": self.TEXT.format("One")}, "report.mdz")
        for command in ("--kits", "--show-config", "--version"):
            with self.subTest(command=command):
                self.assertNotIn("ARCHIVE", self.run_pdfmd(command))


class Code(Runs):
    """What came in an archive does not run. Each piece leaves a file behind when it does."""

    def archive(self):
        def canary(name, value="{}"):
            return f'local f = io.open([[{(self.root / ("ran-" + name)).as_posix()}]], "w") f:write("x") f:close()\nreturn {value}\n'
        self.pack({"index.md": "---\npdfmd-options:\n  lua-filter: named.lua\n  office: {profile: prof.lua}\n---\n\nHello.\n",
                   "index.lua": canary("beside"), "named.lua": canary("named"), "prof.lua": canary("profile"),
                   ".latexmkrc": f'open(F, ">{(self.root / "ran-latexmk").as_posix()}"); print F "x"; close F;\n', "tools/lualatex.exe": "MZ"})

    def ran(self):
        return sorted(path.name for path in self.root.glob("ran-*"))

    @needs_pandoc(3, 1, 3)
    def test_filters_and_the_word_profile(self):
        self.archive()
        for target in ("html", "docx"):
            said = self.run_pdfmd("x.mdz", "--to", target)
            self.assertIn("came in the .mdz and was not run", said)
            self.assertIn(".latexmkrc, tools/lualatex.exe", said)
        self.assertEqual(self.ran(), [])

    @needs_pandoc(3, 1, 3)
    def test_nor_does_it_when_pdfmd_found_the_archive_by_itself(self):
        self.archive()
        for words in ((), ("x",)):
            with self.subTest(words=words):
                self.assertIn("came in the .mdz and was not run", self.run_pdfmd(*words, "--to", "html"))
        self.assertEqual(self.ran(), [])

    @needs_pandoc(3, 1, 3)
    def test_a_lasting_permission_was_not_given_to_this_archive(self):
        self.archive()
        self.config("options: {allow-document-tool-paths: true}\n")
        self.run_pdfmd("--trust", str(self.root))
        self.run_pdfmd("x.mdz", "--to", "docx")
        self.assertEqual(self.ran(), [])

    @needs_pandoc(3, 1, 3)
    def test_it_runs_when_asked(self):
        self.archive()
        self.run_pdfmd("x.mdz", "--to", "docx", "--trust-embedded")
        self.assertEqual(self.ran(), ["ran-beside", "ran-named", "ran-profile"])

    @needs_pandoc(3, 1, 3)
    @unittest.skipUnless(shutil.which("latexmk") and shutil.which("pdflatex"), "needs latexmk")
    def test_latexmk_does_not_read_the_archives_settings(self):
        self.archive()
        self.run_pdfmd("x.mdz", "-e", "latexmk")
        self.assertEqual(self.ran(), [])

    def test_a_quarto_file(self):
        self.pack({"a.qmd": "```{python}\nprint(1)\n```\n", "index.md": "x"})
        self.assertIn("whose code would run", self.run_pdfmd("x.mdz", "--entry", "a.qmd", status=1))

    def test_what_a_program_would_run_by_itself(self):
        for name in (".latexmkrc", "a/LatexMkRc", ".puppeteerrc.cjs", "puppeteer.config.js", "b/pandoc.EXE", "x.cmd"):
            self.assertTrue(route.runs_by_itself(name), name)
        for name in ("a.lua", "latexmkrc.md", "exe.md", "a.js"):
            self.assertFalse(route.runs_by_itself(name), name)

    def test_the_mark_is_on_the_folder_only(self):
        from unittest import mock

        from pdfmd_mdz import holds
        with mock.patch.dict(os.environ, {HELD: str(self.root / "in")}):
            self.assertTrue(holds(self.root / "in" / "a" / "f.lua"))
            self.assertFalse(holds(self.root / "inside.lua"))
        with mock.patch.dict(os.environ):
            os.environ.pop(HELD, None)
            self.assertFalse(holds(self.root / "in" / "f.lua"))


if __name__ == "__main__":
    unittest.main()
