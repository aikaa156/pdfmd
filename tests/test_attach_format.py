"""v3.28.45: the manifest of an attached source is format 2; a pdfmd that reads up to 1 refuses it, this one reads 1 and 2.
v3.31.36: format 3 is written only for a source with folder layers (a plain one stays 2); this one reads up to 3."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pdfmd  # noqa: E402
from env_support import can_symlink  # noqa: E402

try:
    import pypdf
except ImportError:                                      # pragma: no cover
    pypdf = None


@unittest.skipIf(pypdf is None, "needs pypdf")
class Format(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.md = self.root / "doc.md"
        self.md.write_text("---\ntitle: T\n---\n\nText.\n", encoding="utf-8")
        self.pdf = self.root / "doc.pdf"
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=100, height=100)
        with self.pdf.open("wb") as handle:
            writer.write(handle)
        with contextlib.redirect_stdout(io.StringIO()):
            self.attachments, _, self.manifest = pdfmd.source_attachments(self.md, self.pdf, [], [], [], None)

    def restore(self, manifest: dict, out: str) -> int:
        attachments = dict(self.attachments)
        attachments[pdfmd.ATTACH_MANIFEST] = json.dumps(manifest).encode("utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            return pdfmd.restore_attachments_in_place(self.pdf, attachments, self.root / out, False)

    def test_a_plain_manifest_is_format_2_and_this_pdfmd_reads_up_to_3(self):
        self.assertEqual((pdfmd.ATTACH_FORMAT, pdfmd.ATTACH_FORMAT_PLAIN), (3, 2))
        self.assertEqual(self.manifest["format"], 2)

    def test_format_1_2_and_3_all_restore(self):
        for number in (1, 2, 3):
            status = self.restore({**self.manifest, "format": number}, f"out{number}")
            self.assertEqual(status, 0)
            self.assertIn("Text.", (self.root / f"out{number}" / "doc.md").read_text(encoding="utf-8"))

    def test_restore_budget_counts_each_also_output_before_writing(self):
        data = b"x" * 383 + b"\n"
        block = pdfmd.render_embedded_file("data.txt", "data.txt", data)
        block = block.replace("path: data.txt\n", "path: data.txt\nalso: first.txt\nalso: second.txt\n")
        source = self.attachments[pdfmd.ATTACH_SOURCE].decode("utf-8") + "\n" + block
        self.attachments[pdfmd.ATTACH_SOURCE] = source.encode("utf-8")
        manifest = {**self.manifest, "sha256": pdfmd.sha256_text(source)}
        with mock.patch.object(pdfmd, "config_options", return_value={"bundle-max-mb": 0.001}), \
                mock.patch.object(pdfmd, "atomic_write_bytes", wraps=pdfmd.atomic_write_bytes) as write, \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.restore(manifest, "too-large"), 1)
            self.assertIn("bundle-max-mb", errors.getvalue())
            self.assertFalse((self.root / "too-large").exists())
            write.assert_not_called()
        with mock.patch.object(pdfmd, "config_options", return_value={"bundle-max-mb": 0.002}):
            self.assertEqual(self.restore(manifest, "fits"), 0)
        for name in ("data.txt", "first.txt", "second.txt"):
            self.assertEqual((self.root / "fits" / name).read_bytes(), data)

    def test_restore_budget_counts_the_source_with_attachment_bytes(self):
        payload = b"x" * 1048
        name = "data.bin"
        self.attachments[pdfmd.extra_key(name)] = payload
        manifest = {**self.manifest, "extras": [
            {"path": name, "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()},
        ]}
        with mock.patch.object(pdfmd, "config_options", return_value={"bundle-max-mb": 0.001}), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.restore(manifest, "too-large"), 1)
            self.assertIn("restore exceeds bundle-max-mb", errors.getvalue())
            self.assertFalse((self.root / "too-large").exists())

    def test_pdf_budget_counts_decoded_attachments_before_layout(self):
        attachments = {**self.attachments, "unreferenced.bin": b"x" * 8192}
        pdfmd.write_pdf_attachments(self.pdf, attachments)
        with mock.patch.object(pdfmd, "config_options", return_value={"bundle-max-mb": 0.004}), \
                mock.patch("pdfmd_restore.layout_from_source", side_effect=AssertionError("entered restore scratch")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(pdfmd.restore_from_pdf(self.pdf, self.root / "too-large"), 1)
            self.assertIn("restore exceeds bundle-max-mb", errors.getvalue())
        self.assertFalse((self.root / "too-large").exists())

    def test_pdf_budget_checks_reported_sizes_before_decoding(self):
        if not hasattr(pypdf.PdfReader, "attachment_list"):
            self.skipTest("needs pypdf's attachment list")
        pdfmd.write_pdf_attachments(self.pdf, {**self.attachments, "data.bin": b"x" * 8192})
        with mock.patch.object(pdfmd, "config_options", return_value={"bundle-max-mb": 0.004}), \
                mock.patch("pypdf.generic.EmbeddedFile.content", new_callable=mock.PropertyMock,
                           side_effect=AssertionError("decoded an attachment")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(pdfmd.restore_from_pdf(self.pdf, self.root / "too-large"), 1)
            self.assertIn("restore exceeds bundle-max-mb", errors.getvalue())

    def test_chunk_padding_is_bounded_before_creating_scratch(self):
        chunk = self.manifest["chunks"][0]
        manifest = {**self.manifest, "chunks": [
            {**chunk, "lead": 10**30}, {**chunk, "path": "part.md", "lead": 0},
        ]}
        with mock.patch("pdfmd_restore.mkdtemp", side_effect=AssertionError("created restore scratch")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.restore(manifest, "too-large"), 1)
            self.assertIn("restore exceeds bundle-max-mb", errors.getvalue())
        self.assertFalse((self.root / "too-large").exists())

    def test_malformed_pdf_picture_records_are_reported(self):
        for record in ([1], {"kind": "image"}, {"kind": "image", "sha256": "a", "width": "bad", "height": 1}):
            with self.subTest(record=record), contextlib.redirect_stderr(io.StringIO()) as errors, \
                    mock.patch("pdfmd_restore.extract_pdf_images", side_effect=AssertionError("read pictures")):
                manifest = {**self.manifest, "images": [{"path": "a.svg", "pdf": record}]}
                self.assertEqual(self.restore(manifest, "invalid"), 1)
                self.assertIn("invalid source manifest (invalid image pdf)", errors.getvalue())
                self.assertFalse((self.root / "invalid").exists())

    def test_a_picture_without_a_digest_does_not_trigger_pdf_extraction(self):
        record = {"kind": "image", "sha256": "", "width": -1, "height": -2}
        manifest = {**self.manifest, "images": [{"path": "a.svg", "pdf": record}]}
        with mock.patch("pdfmd_pdfimages.pdf_pictures") as pictures, \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.restore(manifest, "restored"), 0)
        pictures.assert_not_called()
        self.assertIn("a.svg: invalid PDF picture record", errors.getvalue())
        self.assertIn("Text.", (self.root / "restored" / "doc.md").read_text(encoding="utf-8"))

    def test_matching_pdf_picture_digest_still_restores_with_negative_width(self):
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

        samples = b"\xff\x00\x80"
        image = DecodedStreamObject()
        image.set_data(samples)
        image.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(1),
            NameObject("/Height"): NumberObject(1),
            NameObject("/BitsPerComponent"): NumberObject(8),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
        })
        writer = pypdf.PdfWriter()
        page = writer.add_blank_page(width=100, height=100)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): writer._add_object(image)}),
        })
        with self.pdf.open("wb") as handle:
            writer.write(handle)

        record = {"kind": "image", "sha256": hashlib.sha256(samples).hexdigest(), "width": -1, "height": 1}
        manifest = {**self.manifest, "images": [{"path": "picture.png", "pdf": record}]}
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.restore(manifest, "restored"), 0)
        self.assertIn("picture.png: invalid PDF picture record; will try the recorded digest", errors.getvalue())
        self.assertEqual((self.root / "restored" / "picture.png").read_bytes(),
                         pdfmd.encode_png(1, 1, 8, 2, samples))

    def test_embedded_binary_is_capped_before_scratch_and_restores_its_alias(self):
        payload = b"\xff\x00" * 256
        block = pdfmd.render_embedded_file("data.bin", "data.bin", payload)
        block = block.replace("path: data.bin\n", "path: data.bin\nalso: second.bin\n")
        source = self.attachments[pdfmd.ATTACH_SOURCE].decode("utf-8") + "\n" + block
        self.attachments[pdfmd.ATTACH_SOURCE] = source.encode("utf-8")
        manifest = {**self.manifest, "sha256": pdfmd.sha256_text(source)}
        with mock.patch.object(pdfmd, "config_options", return_value={"bundle-max-mb": 0.0004}), \
                mock.patch("pdfmd_restore.mkdtemp", side_effect=AssertionError("created restore scratch")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.restore(manifest, "too-large"), 1)
            self.assertIn("restore exceeds bundle-max-mb", errors.getvalue())
        with mock.patch.object(pdfmd, "config_options", return_value={"bundle-max-mb": 0.004}):
            self.assertEqual(self.restore(manifest, "fits"), 0)
        for name in ("data.bin", "second.bin"):
            self.assertEqual((self.root / "fits" / name).read_bytes(), payload)

    def test_malformed_manifest_types_are_reported(self):
        for updates in ({"format": "3"}, {"source": []}, {"extras": ["a.txt"]}, {"layers": []}):
            with self.subTest(updates=updates), contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(self.restore({**self.manifest, **updates}, "invalid"), 1)
                self.assertIn("invalid source manifest", errors.getvalue())
                self.assertFalse((self.root / "invalid").exists())

    def test_a_newer_format_is_refused_with_the_versions(self):
        with self.assertRaises(SystemExit) as raised:
            self.restore({**self.manifest, "format": 4, "pdfmd": "9.9.9"}, "out4")
        text = str(raised.exception)
        for word in ("newer pdfmd", "pdfmd 9.9.9", "format 4", f"reads up to {pdfmd.ATTACH_FORMAT}", "upgrade pdfmd"):
            self.assertIn(word, text)
        self.assertFalse((self.root / "out4").exists())

    def test_truthy_resource_data_must_be_a_mapping(self):
        source = self.attachments[pdfmd.ATTACH_SOURCE].decode("utf-8")
        source += "\n" + pdfmd.render_embedded_block("bibliography", "refs.bib", "@book{test, title={Example}}\n")
        self.attachments[pdfmd.ATTACH_SOURCE] = source.encode("utf-8")
        manifest = {**self.manifest, "sha256": pdfmd.sha256_text(source)}
        for i, invalid in enumerate((7, True, "refs.bib", ["refs.bib"])):
            with self.subTest(invalid=invalid), contextlib.redirect_stderr(io.StringIO()) as errors:
                out = f"out{i}"
                self.assertEqual(self.restore({**manifest, "resource_data": invalid}, out), 1)
                self.assertIn("resource_data must be a mapping", errors.getvalue())
                self.assertFalse((self.root / out).exists())

    def test_restore_refuses_windows_reserved_payload_names_on_every_host(self):
        data = b"Payload\n"
        digest = hashlib.sha256(data).hexdigest()
        for index, name in enumerate(("NUL.txt", "nested/con", "prn.md", "AuX.txt", "COM1.log", "com9",
                     "LPT1", "lpt9.txt", "NUL .txt", "COM\u00b9.txt", "note.txt:stream", "a:stream",
                     "dir./notes.txt", "notes.txt ", "note?.txt")):
            with self.subTest(name=name):
                entry = {"path": name, "size": len(data), "sha256": digest}
                self.attachments[pdfmd.extra_key(name)] = data
                manifest = {**self.manifest, "extras": [entry]}
                out = f"out{index}"
                with self.assertRaisesRegex(SystemExit, "Windows-reserved") as raised:
                    self.restore(manifest, out)
                self.assertIn(repr(name), str(raised.exception))
                self.assertFalse((self.root / out).exists())

    def test_restore_refuses_an_embedded_windows_device_name_in_scratch(self):
        source = self.attachments[pdfmd.ATTACH_SOURCE].decode("utf-8")
        source += "\n" + pdfmd.render_embedded_block("bibliography", "NUL.bib", "@book{test, title={Example}}\n")
        self.attachments[pdfmd.ATTACH_SOURCE] = source.encode("utf-8")
        manifest = {**self.manifest, "sha256": pdfmd.sha256_text(source), "resource_data": {"NUL.bib": True}}
        with self.assertRaisesRegex(SystemExit, r"NUL\.bib.*Windows-reserved"):
            self.restore(manifest, "out")
        self.assertFalse((self.root / "out").exists())

    def test_restore_accepts_com10(self):
        self.assertEqual(self.restore({**self.manifest, "name": "COM10/doc.md"}, "out"), 0)
        self.assertIn("Text.", (self.root / "out" / "COM10" / "doc.md").read_text(encoding="utf-8"))

    @unittest.skipUnless(can_symlink(), "needs symbolic links")
    def test_restore_refuses_linked_default_and_explicit_roots(self):
        for kind, attachments in (("source", self.attachments), ("hybrid", {"Original.odt": b"fixture"})):
            for explicit in (False, True):
                with self.subTest(kind=kind, explicit=explicit):
                    folder = self.root / f"{kind}-{explicit}"
                    outside = folder / "outside"
                    outside.mkdir(parents=True)
                    pdf = folder / "doc.pdf"
                    pdf.write_bytes(self.pdf.read_bytes())
                    pdfmd.write_pdf_attachments(pdf, attachments)
                    out = folder / "doc.restored"
                    out.symlink_to(outside, target_is_directory=True)
                    command = [sys.executable, str(ROOT / "scripts" / "pdfmd"), "--restore", str(pdf)]
                    if explicit:
                        command += ["-o", str(out)]
                    listing = subprocess.run([*command, "--list"], capture_output=True, encoding="utf-8")
                    self.assertEqual(listing.returncode, 0, listing.stderr)
                    commands = [command]
                    if kind == "source":
                        commands.append([*command[:2], *command[3:]])  # a PDF with source restores when given as input
                    for restore in commands:
                        restored = subprocess.run(restore, capture_output=True, encoding="utf-8")
                        self.assertNotEqual(restored.returncode, 0, restored.stdout)
                        self.assertRegex(restored.stderr, r"doc\.restored.*symbolic link.*-o")
                    self.assertTrue(out.is_symlink())
                    self.assertEqual(list(outside.iterdir()), [])

    @unittest.skipUnless(can_symlink(), "needs symbolic links")
    def test_restore_refuses_to_read_folder_settings_outside_the_destination(self):
        outside = self.root / "config.yaml"
        outside.write_text("options: {paper: letter}\n", encoding="utf-8")
        out = self.root / "out"
        settings = out / ".pdfmd" / "config.yaml"
        settings.parent.mkdir(parents=True)
        settings.symlink_to(outside)
        manifest = {**self.manifest, "format": 3, "layers": {"options": {"paper": "a4"}}}
        with mock.patch.object(pdfmd, "folder_file_data", wraps=pdfmd.folder_file_data) as read:
            with self.assertRaisesRegex(SystemExit, r"\.pdfmd/config\.yaml.*outside"):
                self.restore(manifest, out.name)
        read.assert_not_called()
        self.assertFalse((out / "doc.md").exists())

    @unittest.skipUnless(can_symlink(), "needs symbolic links")
    def test_restore_refuses_a_destination_link_outside_before_writing(self):
        outside = self.root / "outside"
        outside.mkdir()
        out = self.root / "out"
        out.mkdir()
        link = out.resolve() / "doc.md"
        link.symlink_to(outside / "doc.md")
        resolve = type(link).resolve

        def legacy_resolve(path, *args, **kwargs):
            # Older Windows pathlib can stop at a dangling file link.
            if path == link:
                return link
            return resolve(path, *args, **kwargs)

        for legacy in (False, True):
            with self.subTest(legacy=legacy), mock.patch.object(type(link), "resolve", legacy_resolve if legacy else resolve):
                with self.assertRaisesRegex(SystemExit, r"doc\.md.*outside"):
                    self.restore(self.manifest, "out")
                self.assertTrue(link.is_symlink())
                self.assertEqual(list(outside.iterdir()), [])

    @unittest.skipUnless(can_symlink(), "needs symbolic links")
    def test_restore_refuses_a_destination_parent_link_outside(self):
        outside = self.root / "outside"
        outside.mkdir()
        out = self.root / "out"
        out.mkdir()
        (out / "nested").symlink_to(outside, target_is_directory=True)
        manifest = {**self.manifest, "name": "nested/doc.md"}
        with self.assertRaisesRegex(SystemExit, r"doc\.md.*outside"):
            self.restore(manifest, "out")
        self.assertFalse((outside / "doc.md").exists())


class RestoreErrorHandlers(unittest.TestCase):
    """Regression coverage for lib/pdfmd_restore/ (item 7b): broad pypdf guards,
    safe_load_settings() YAML readers, cyclic anchors, hostile manifests and write safety."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()

    def _base_manifest(self, merged: str) -> dict:
        return {
            "format": 2,
            "pdfmd": pdfmd.PDFMD_VERSION,
            "kind": "source",
            "mode": "document",
            "name": "doc.md",
            "source": pdfmd.ATTACH_SOURCE,
            "sha256": pdfmd.sha256_text(merged),
            "comments_stripped": [],
            "no_auto": None,
            "chunks": [{"path": "doc.md", "head": "", "lead": 0, "lines": 1,
                        "sha256": pdfmd.sha256_text("Hello.\n"), "front_matter": True}],
            "layout": [],
            "data_files": [],
            "images": [],
        }

    def test_all_eight_yaml_readers_use_safe_load_settings(self):
        import pdfmd_restore

        bad_payloads = (
            "x: !!timestamp foo\n",
            'x: !!timestamp ""\n',
            "x: !!bool foo\n",
            'x: !!int ""\n',
            "x: !!int foo\n",
            "x: !!float foo\n",
            "x: " + "[" * 1200 + "]" * 1200 + "\n",
        )
        for ybody in bad_payloads:
            with self.subTest(ybody=ybody[:32]):
                src = f"---\npdfmd-assembled: true\n{ybody}---\n\nHello.\n"
                manifest = {
                    **self._base_manifest(src),
                    "front_matter_text": f"---\n{ybody}---\n",
                    "layout": [{"kind": "metadata", "path": "metadata.yaml"}],
                    "metadata_texts": {"metadata.yaml": ybody},
                }
                self.assertIsInstance(pdfmd_restore.restore_front_matter(src, manifest), str)
                self.assertIsInstance(
                    pdfmd_restore.original_metadata_text(manifest, {"kind": "metadata", "path": "metadata.yaml"}, ybody, unedited=True),
                    str,
                )
                self.assertIsInstance(
                    pdfmd_restore.original_metadata_text(manifest, {"kind": "metadata", "path": "metadata.yaml"}, ybody, unedited=False),
                    str,
                )
                self.assertFalse(pdfmd_restore.text_holds_parts(ybody))
                self.assertIsInstance(pdfmd_restore.assembled_origin(src), dict)

        # Impossible date and >4300-digit int stay text rather than raising ValueError.
        for special in ("date: 2026-13-45\n", "big: " + "9" * 5000 + "\n"):
            with self.subTest(special=special[:24]):
                src = f"---\n{special}---\n\nHello.\n"
                manifest = {**self._base_manifest(src), "front_matter_text": f"---\n{special}---\n"}
                restored = pdfmd_restore.restore_front_matter(src, manifest)
                self.assertIn(special.strip(), restored)

        # Global metadata entry fallback in layout_from_source (line 805) handles wrong tags cleanly.
        bad_global = "x: !!timestamp foo\n"
        src_g = (
            "---\npdfmd-assembled: true\ntitle: T\n"
            "pdfmd-options:\n  embedded: [metadata]\n  origin:\n    document: [title]\n"
            "    files:\n      metadata.yaml: [x]\n---\n\nBody.\n"
        )
        m_g = {
            **self._base_manifest(src_g),
            "layout": [{"kind": "metadata", "path": "../pdfmd/metadata.yaml", "global": True}],
        }
        # Patch unpack_assembled to emit a global metadata.yaml with wrong YAML tag.
        def fake_unpack(assembled, unpacked, **_kwargs):
            unpacked.mkdir(parents=True, exist_ok=True)
            (unpacked / "metadata.yaml").write_bytes(bad_global.encode("utf-8"))
            return 0

        with mock.patch.object(pdfmd, "unpack_assembled", side_effect=fake_unpack), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            files = pdfmd_restore.layout_from_source(src_g, m_g, Path("doc.md"))
        self.assertIn("doc.md", files)

    def test_comparable_front_matter_and_holds_front_matter_guard_cyclic_anchors(self):
        import pdfmd_restore
        from pdfmd_yaml_support import safe_load_settings, yaml

        cyc_list: list = []
        cyc_list.append(cyc_list)
        cyc_list2: list = []
        cyc_list2.append(cyc_list2)
        cyc_dict: dict = {}
        cyc_dict["self"] = cyc_dict
        cyc_dict2: dict = {}
        cyc_dict2["self"] = cyc_dict2

        self.assertEqual(
            pdfmd_restore.comparable_front_matter({"a": cyc_list}),
            pdfmd_restore.comparable_front_matter({"a": cyc_list2}),
        )
        self.assertEqual(
            pdfmd_restore.comparable_front_matter({"a": cyc_dict}),
            pdfmd_restore.comparable_front_matter({"a": cyc_dict2}),
        )
        self.assertNotEqual(
            pdfmd_restore.comparable_front_matter({"a": cyc_list}),
            pdfmd_restore.comparable_front_matter({"a": [None]}),
        )
        self.assertTrue(pdfmd_restore.holds_front_matter({"a": cyc_list}, {"a": cyc_list2}))
        self.assertTrue(pdfmd_restore.holds_front_matter({"header-includes": cyc_list}, {"header-includes": cyc_list2}))

        # Shared non-cyclic YAML alias still compares equal to the expanded form.
        aliased = safe_load_settings(yaml, "x: &a [1, 2]\ny: *a\n")
        expanded = safe_load_settings(yaml, "x: [1, 2]\ny: [1, 2]\n")
        self.assertEqual(pdfmd_restore.comparable_front_matter(aliased), pdfmd_restore.comparable_front_matter(expanded))

        # restore_front_matter and original_metadata_text survive cyclic anchors without RecursionError.
        for cyc_yaml in ("a: &a [*a]\n", "a: &a\n  b: *a\n", "header-includes: &h [*h]\n"):
            with self.subTest(cyc_yaml=cyc_yaml.strip()):
                src = f"---\npdfmd-assembled: true\n{cyc_yaml}---\n\nBody.\n"
                manifest = {
                    **self._base_manifest(src),
                    "front_matter_text": f"---\n{cyc_yaml}---\n",
                    "metadata_texts": {"m.yaml": cyc_yaml},
                }
                self.assertIsInstance(pdfmd_restore.restore_front_matter(src, manifest), str)
                self.assertIsInstance(
                    pdfmd_restore.original_metadata_text(manifest, {"kind": "metadata", "path": "m.yaml"}, cyc_yaml, unedited=False),
                    str,
                )

    def test_hostile_manifest_keys_paths_and_non_utf8_source_refused_without_traceback(self):
        import pdfmd_restore

        merged = "---\npdfmd-assembled: true\ntitle: T\n---\n\nHello.\n"
        dummy = self.root / "dummy.pdf"
        dummy.write_bytes(b"%PDF-1.4\n")

        # Non-UTF-8 attached source is refused cleanly with restore-manifest-invalid.
        err = io.StringIO()
        atts = {
            pdfmd.ATTACH_MANIFEST: json.dumps(self._base_manifest(merged)).encode("utf-8"),
            pdfmd.ATTACH_SOURCE: b"\xff\xfe\x00not-utf8",
        }
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = pdfmd_restore.restore_attachments(dummy, atts, self.root / "out-nonutf8", False)
        self.assertEqual(rc, 1)
        self.assertIn("not valid UTF-8", err.getvalue())
        self.assertFalse((self.root / "out-nonutf8").exists())

        # Hostile pdfmd-options.origin types in attached source do not raise TypeError/AttributeError.
        for bad_origin in (
            "files: 123\n",
            "files: [a.yaml]\n",
            "files:\n  a.yaml: [title]\nglobal: [a.yaml]\n",
            "files:\n  g.yaml: 123\nglobal: g.yaml\n",
        ):
            with self.subTest(bad_origin=bad_origin.splitlines()[0]):
                src = "---\npdfmd-assembled: true\npdfmd-options:\n  origin:\n" + "".join(
                    f"    {line}\n" for line in bad_origin.splitlines()
                ) + "---\n\nBody.\n"
                m = self._base_manifest(src)
                atts = {pdfmd.ATTACH_MANIFEST: json.dumps(m).encode("utf-8"), pdfmd.ATTACH_SOURCE: src.encode("utf-8")}
                out = self.root / f"origin-{abs(hash(bad_origin))}"
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    rc = pdfmd_restore.restore_attachments(dummy, atts, out, False)
                self.assertEqual(rc, 0)
                self.assertTrue((out / "doc.md").is_file())

        # Wrong types across manifest keys, huge numbers, absolute paths and '..' never raise uncaught tracebacks.
        hostile_manifests = [
            b"{",
            b"[1, 2, 3]",
            b"[" * 1200 + b"]" * 1200,
            json.dumps({**self._base_manifest(merged), "format": "2"}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "chunks": "bad"}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "chunks": [{"path": "a.md", "lead": 10**100, "lines": 1}, {"path": "b.md", "lead": 0, "lines": 1}]}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "extras": [{"path": "/etc/passwd", "sha256": "0" * 64, "size": 1}]}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "extras": [{"path": "../escape.txt", "sha256": "0" * 64, "size": 1}]}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "extras": [{"path": "C:/evil.txt", "sha256": "0" * 64, "size": 1}]}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "chain": [".."]}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "chain": ["/etc"]}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "kits": [{"name": "k", "carried": 5}]}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "layers": {"options": "bad"}}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "requirements": {"tex": [{"kind": 1, "name": "x"}]}}).encode("utf-8"),
            json.dumps({**self._base_manifest(merged), "resource_data": ["not-a-dict"]}).encode("utf-8"),
        ]
        for idx, raw_m in enumerate(hostile_manifests):
            with self.subTest(idx=idx):
                out = self.root / f"hostile-{idx}"
                atts = {pdfmd.ATTACH_MANIFEST: raw_m, pdfmd.ATTACH_SOURCE: merged.encode("utf-8")}
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    try:
                        rc = pdfmd_restore.restore_attachments(dummy, atts, out, False)
                        self.assertIn(rc, (0, 1))
                    except SystemExit:
                        pass

    def test_restore_from_markdown_handles_non_utf8_unreadable_and_damaged_trailers(self):
        import os
        import pdfmd_restore

        bad_utf8 = self.root / "bad.md"
        bad_utf8.write_bytes(b"# Hi\n\xff\xfe\n")
        with self.assertRaisesRegex(SystemExit, "not a UTF-8 text file"):
            pdfmd_restore.restore_from_markdown(bad_utf8, self.root / "out-utf8")

        cut_zip = self.root / "cut.md"
        cut_zip.write_bytes(b"PK\x03\x04truncated")
        with self.assertRaisesRegex(SystemExit, "keeps no pdfmd source"):
            pdfmd_restore.restore_from_markdown(cut_zip, self.root / "out-zip")

        future = self.root / "future.md"
        future.write_bytes(b"# Hi\n\n<!-- pdfmd-source 99\nencoding: packed\n\nAAAA\n-->\n")
        with self.assertRaisesRegex(SystemExit, "format 99"):
            pdfmd_restore.restore_from_markdown(future, self.root / "out-future")

        locked = self.root / "locked.md"
        locked.write_bytes(b"# Hi\n")
        locked.chmod(0o000)
        self.addCleanup(locked.chmod, 0o644)
        if not os.access(locked, os.R_OK):
            with self.assertRaisesRegex(SystemExit, "cannot read file"):
                pdfmd_restore.restore_from_markdown(locked, self.root / "out-locked")

    def test_existing_files_are_not_lost_or_half_written_on_clash_or_enospc(self):
        import errno
        import pdfmd_restore

        merged = "---\npdfmd-assembled: true\ntitle: T\n---\n\nHello.\n"
        dummy = self.root / "dummy.pdf"
        dummy.write_bytes(b"%PDF-1.4\n")
        atts = {
            pdfmd.ATTACH_MANIFEST: json.dumps(self._base_manifest(merged)).encode("utf-8"),
            pdfmd.ATTACH_SOURCE: merged.encode("utf-8"),
        }

        # Existing file in target folder stops restore before any write.
        out = self.root / "existing"
        out.mkdir()
        keep_bytes = b"pre-existing content\n"
        (out / "doc.md").write_bytes(keep_bytes)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "nothing was written"):
                pdfmd_restore.restore_attachments(dummy, atts, out, False)
        self.assertEqual((out / "doc.md").read_bytes(), keep_bytes)

        # Full disk on write leaves no half-written file or .part file behind.
        out_disk = self.root / "diskfull"
        with mock.patch.object(pdfmd, "write_text_lf", side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                pdfmd_restore.restore_attachments(dummy, atts, out_disk, False)
        self.assertFalse((out_disk / "doc.md").exists())
        self.assertEqual(list(out_disk.glob("*.part")), [])

    @unittest.skipIf(pypdf is None, "needs pypdf")
    def test_kept_broad_pypdf_handlers_and_check_source_hostile_manifests(self):
        import pdfmd_restore
        from pypdf.generic import ByteStringObject, TextStringObject

        damaged = self.root / "damaged.pdf"
        damaged.write_bytes(b"%PDF-1.4\ntruncated garbage")

        # H1 & H2 (kept broad): damaged PDF and arbitrary pypdf errors never raise tracebacks.
        out_s = io.StringIO()
        with contextlib.redirect_stdout(out_s):
            self.assertFalse(pdfmd_restore.check_source_command([damaged]))
        self.assertIn("not readable as a PDF", out_s.getvalue())

        with self.assertRaisesRegex(SystemExit, "not readable as a PDF"):
            pdfmd_restore.restore_from_pdf(damaged, self.root / "out-damaged")

        for exc in (KeyError("/CFM"), AttributeError("no get_data"), TypeError("NumberObject"),
                    NotImplementedError("V=99"), ValueError("bad xref")):
            with self.subTest(exc=type(exc).__name__), \
                    mock.patch.object(pdfmd, "read_pdf_attachments", side_effect=exc):
                out_s = io.StringIO()
                with contextlib.redirect_stdout(out_s):
                    self.assertFalse(pdfmd_restore.check_source_command([damaged]))
                self.assertIn("not readable as a PDF", out_s.getvalue())
                with self.assertRaisesRegex(SystemExit, "not readable as a PDF"):
                    pdfmd_restore.restore_from_pdf(damaged, self.root / "out-err")

        # Hostile manifest JSON in check_source_command (list, int, null, deep JSON, unhashable source).
        for raw in (b"[1, 2]", b"42", b"null", b"[" * 1200 + b"]" * 1200,
                    json.dumps({"source": [1, 2]}).encode("utf-8"),
                    json.dumps({"source": {"a": 1}}).encode("utf-8")):
            with self.subTest(raw=raw[:20]):
                atts = {pdfmd.ATTACH_MANIFEST: raw, pdfmd.ATTACH_SOURCE: b"Hello\n"}
                with mock.patch.object(pdfmd, "read_pdf_attachments", return_value=atts), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertTrue(pdfmd_restore.check_source_command([damaged]))

        # Mixed ByteStringObject and TextStringObject keys from pypdf do not crash sorted().
        mixed = {ByteStringObject(b"bin.dat"): b"x", TextStringObject("other.txt"): b"y"}
        with mock.patch.object(pdfmd, "read_pdf_attachments", return_value=mixed), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(pdfmd_restore.check_source_command([damaged]))
            with self.assertRaisesRegex(SystemExit, "carries no pdfmd source"):
                pdfmd_restore.restore_from_pdf(damaged, self.root / "out-mixed")


if __name__ == "__main__":
    unittest.main()
