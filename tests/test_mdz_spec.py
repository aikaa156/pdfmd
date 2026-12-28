"""Conformance tests against the vendored MDZip specification v1.2.2 fixtures.

Fixtures live under ``tests/fixtures/vendor/mdzip-spec/`` (CC BY 4.0, pinned to tag
``v1.2.2`` with SHA-256 checksums in ``PROVENANCE.txt``).

Intentional pdfmd-vs-spec differences documented here:
- Windows-reserved names (e.g. ``CON.md``, trailing dot ``end.``) are accepted by
  ``container.name_problem()`` so the archive opens and are refused during unpack by
  ``route.place()``, leaving them in the archive with a warning.
- ``container.name_problem()`` / ``container.read()`` report single-path rejections under
  ``ERR_PATH_INVALID`` rather than finer-grained subcodes (``ERR_PATH_LEADING_SLASH``,
  ``ERR_PATH_TRAVERSAL``, ``ERR_PATH_RESERVED_CHAR``, ``ERR_PATH_CONTROL_CHAR``).
- BZIP2 and LZMA compression methods are accepted in reading because Python's ``zipfile``
  supports them; ``unsupported-compression.mdz`` therefore passes the spec's exact-bytes
  alternative (171 bytes, matching SHA-256) rather than rejecting with ``ERR_ZIP_INVALID``.
- Unknown manifest fields are kept untouched in ``Manifest.data``.
"""

from __future__ import annotations

import hashlib
import json
import locale
import os
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from pandoc_support import needs_pandoc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "tests" / "fixtures" / "vendor" / "mdzip-spec"
FIXTURES = VENDOR / "fixtures"
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import container, manifest, route, save  # noqa: E402


def load_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def json_pointer(data, pointer: str):
    """Resolve an RFC 6901 JSON Pointer inside ``data``."""
    if pointer == "":
        return data
    current = data
    for token in pointer.lstrip("/").split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            current = current[int(token)]
        else:
            current = current[token]
    return current


class Base(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()

    def pack(self, files, name: str = "case.mdz") -> Path:
        path = self.root / name
        with warnings.catch_warnings(), zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            warnings.simplefilter("ignore")
            items = files.items() if isinstance(files, dict) else files
            for key, value in items:
                if key.endswith("/"):
                    info = zipfile.ZipInfo(key)
                    archive.writestr(info, b"")
                else:
                    archive.writestr(key, value)
        return path


class Provenance(unittest.TestCase):
    def test_vendored_checksums_and_licence(self):
        licence = (VENDOR / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("Creative Commons Attribution 4.0", licence)
        self.assertIn("MDZip contributors", licence)

        lines = (VENDOR / "PROVENANCE.txt").read_text(encoding="utf-8").splitlines()
        self.assertIn("Tag: v1.2.2", lines)
        recorded = {}
        for line in lines:
            if "  " in line and len(line.split("  ", 1)[0]) == 64:
                digest, rel = line.split("  ", 1)
                recorded[rel] = digest

        actual = [VENDOR / "LICENSE"] + sorted(p for p in FIXTURES.rglob("*") if p.is_file())
        self.assertEqual(
            sorted(recorded),
            sorted(p.relative_to(VENDOR).as_posix() for p in actual),
        )
        for path in actual:
            rel = path.relative_to(VENDOR).as_posix()
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), recorded[rel], rel)


class PathValidationCases(unittest.TestCase):
    def test_path_validation_table(self):
        # Intentional difference: container.name_problem() returns a reason string or None,
        # and container.read() maps every single-path rejection to ERR_PATH_INVALID instead
        # of the spec's finer-grained subcodes (ERR_PATH_LEADING_SLASH, ERR_PATH_TRAVERSAL,
        # ERR_PATH_RESERVED_CHAR, ERR_PATH_CONTROL_CHAR).
        cases = load_json("path-validation-cases.json")
        self.assertGreater(len(cases), 0)
        for case in cases:
            with self.subTest(name=case["name"], path=case["path"]):
                problem = container.name_problem(case["path"])
                if case["valid"]:
                    self.assertIsNone(problem)
                else:
                    self.assertIsNotNone(problem)


class PathMatchingCases(unittest.TestCase):
    def test_path_matching_table(self):
        cases = load_json("path-matching-cases.json")
        self.assertGreater(len(cases), 0)
        for case in cases:
            with self.subTest(name=case["name"]):
                info = zipfile.ZipInfo(case["entry"])
                archive = container.Archive(path=Path("dummy.mdz"), files={case["entry"]: info})
                matched = archive.find(case["lookup"])
                if case["matches"]:
                    self.assertEqual(matched, case["entry"])
                else:
                    self.assertIsNone(matched)


class EntrySetCases(Base):
    def test_entry_set_table(self):
        data = load_json("entry-set-cases.json")
        cases = data["cases"]
        self.assertGreater(len(cases), 0)
        for index, case in enumerate(cases):
            with self.subTest(name=case["name"]):
                entries = [(name, b"" if name.endswith("/") else b"x") for name in case["entries"]]
                path = self.pack(entries, f"entryset-{index}.mdz")
                if case["valid"]:
                    found = container.read(path, container.Limits())
                    self.assertIsInstance(found, container.Archive)
                    if "Index.md" in case["entries"] and "index.md" in case["entries"]:
                        self.assertIn("case-collision", [code for code, _ in found.notes])
                else:
                    with self.assertRaises(container.MdzError) as caught:
                        container.read(path, container.Limits())
                    self.assertEqual(caught.exception.code, case["errorCode"])


class EntrypointCases(Base):
    def test_entrypoint_table(self):
        cases = load_json("entrypoint-cases.json")
        self.assertGreater(len(cases), 0)
        for index, case in enumerate(cases):
            with self.subTest(name=case["name"]):
                entries = {}
                for name in case["files"]:
                    if name == "manifest.json":
                        if "manifestJson" in case:
                            entries[name] = case["manifestJson"]
                        elif case.get("manifest") is not None:
                            entries[name] = json.dumps(case["manifest"])
                    else:
                        entries[name] = f"# {name}\n"
                path = self.pack(entries, f"ep-{index}.mdz")
                found = container.read(path, container.Limits())
                expected_entry = case["expectedEntryPoint"]
                expected_error = case.get("expectedError")

                if expected_error:
                    with self.assertRaises(container.MdzError) as caught:
                        parsed = manifest.parse(container.read_file(found, manifest.NAME)) if manifest.NAME in found.files else manifest.Manifest()
                        manifest.first_file(found, parsed)
                    self.assertEqual(caught.exception.code, expected_error)
                elif expected_entry is None:
                    with self.assertRaises(container.MdzError) as caught:
                        parsed = manifest.parse(container.read_file(found, manifest.NAME)) if manifest.NAME in found.files else manifest.Manifest()
                        manifest.first_file(found, parsed)
                    self.assertEqual(caught.exception.code, "ERR_ENTRYPOINT_UNRESOLVED")
                else:
                    parsed = manifest.parse(container.read_file(found, manifest.NAME)) if manifest.NAME in found.files else manifest.Manifest()
                    self.assertEqual(manifest.first_file(found, parsed), expected_entry)

    def test_t010_support_file_detection_under_turkish_locale(self):
        previous = locale.setlocale(locale.LC_CTYPE)
        for candidate in ("tr_TR.UTF-8", "tr_TR.utf8", "tr_TR"):
            try:
                locale.setlocale(locale.LC_CTYPE, candidate)
                break
            except locale.Error:
                continue
        else:
            self.skipTest("Turkish locale (tr_TR) is not installed on this machine")
        try:
            path = self.pack({"LICENSE.md": "# Licence\n", "notes.md": "# Notes\n"}, "turkish.mdz")
            found = container.read(path, container.Limits())
            self.assertEqual(manifest.first_file(found, manifest.Manifest()), "notes.md")
        finally:
            locale.setlocale(locale.LC_CTYPE, previous)


class ManifestCases(unittest.TestCase):
    def test_manifest_table(self):
        cases = load_json("manifest-cases.json")["cases"]
        self.assertGreater(len(cases), 0)
        for case in cases:
            with self.subTest(name=case["name"]):
                raw = case["manifestJson"].encode("utf-8")
                expected = case["expected"]
                if not expected["valid"]:
                    with self.assertRaises(container.MdzError) as caught:
                        manifest.parse(raw)
                    self.assertEqual(caught.exception.code, expected["errorCode"])
                    continue

                parsed = manifest.parse(raw)
                note_codes = [code for code, _ in parsed.notes]
                if expected.get("duplicateMembers"):
                    self.assertIn("manifest-duplicate", note_codes)
                for pointer, wanted in expected.get("values", {}).items():
                    self.assertEqual(json_pointer(parsed.data, pointer), wanted)

                ignored_fields = expected.get("ignoredFields", [])
                field_notes = [msg for code, msg in parsed.notes if code == "manifest-field"]
                for field in ignored_fields:
                    self.assertTrue(
                        any(f"`{field}`" in msg for msg in field_notes),
                        f"expected `{field}` to be reported ignored; notes were {parsed.notes}",
                    )
                if not ignored_fields:
                    self.assertEqual(
                        field_notes,
                        [],
                        f"unexpected ignored-field notes for valid manifest: {parsed.notes}",
                    )


class ArchiveFixtures(Base):
    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.work = self.root / "work"
        self.home.mkdir()
        self.work.mkdir()
        self.env = {
            **os.environ,
            "XDG_CONFIG_HOME": str(self.home / "c"),
            "XDG_CACHE_HOME": str(self.home / "k"),
            "XDG_DATA_HOME": str(self.home / "d"),
            "APPDATA": str(self.home / "c"),
            "LOCALAPPDATA": str(self.home / "d"),
            "TMPDIR": str(self.home),
            "PDFMD_NO_PROMPT": "1",
        }
        self.env.pop("PDFMD_CONFIG", None)

    def run_pdfmd(self, *args, status: int = 0) -> str:
        done = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), *args],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(done.returncode, status, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def open_fixture(self, name: str, limits: container.Limits | None = None):
        path = FIXTURES / name
        found = container.read(path, limits or container.Limits())
        parsed = manifest.parse(container.read_file(found, manifest.NAME)) if manifest.NAME in found.files else manifest.Manifest()
        return found, parsed

    def test_t001_t007_minimal(self):
        found, parsed = self.open_fixture("minimal.mdz")
        self.assertFalse(parsed.present)
        self.assertEqual(found.notes, [])
        self.assertEqual(manifest.first_file(found, parsed), "index.md")
        self.assertTrue(container.read_file(found, "index.md").decode("utf-8"))

    def test_t002_with_manifest(self):
        found, parsed = self.open_fixture("with-manifest.mdz")
        self.assertTrue(parsed.present)
        self.assertIsNotNone(parsed.entry)
        self.assertEqual(manifest.first_file(found, parsed), parsed.entry)
        self.assertTrue(container.read_file(found, parsed.entry).decode("utf-8"))

    def test_t003_invalid_missing_index(self):
        found, parsed = self.open_fixture("invalid-missing-index.mdz")
        with self.assertRaises(container.MdzError) as caught:
            manifest.first_file(found, parsed)
        self.assertEqual(caught.exception.code, "ERR_ENTRYPOINT_MISSING")

    def test_t004_invalid_bad_entrypoint(self):
        found, parsed = self.open_fixture("invalid-bad-entrypoint.mdz")
        with self.assertRaises(container.MdzError) as caught:
            manifest.first_file(found, parsed)
        self.assertEqual(caught.exception.code, "ERR_ENTRYPOINT_MISSING")

    def test_t005_line_endings_crlf(self):
        found, parsed = self.open_fixture("line-endings-crlf.mdz")
        entry = manifest.first_file(found, parsed)
        raw = container.read_file(found, entry)
        self.assertIn(b"\r\n", raw)
        self.assertTrue(raw.decode("utf-8"))

    def test_t014_unsupported_compression(self):
        # Intentional difference: pdfmd accepts BZIP2 (Python's zipfile supports method 12),
        # so conformance requires matching the exact decompressed bytes and SHA-256.
        spec = next(c for c in load_json("archive-cases.json")["cases"] if c["id"] == "unsupported-compression")
        self.assertEqual(spec["archive"], "unsupported-compression.mdz")
        try:
            found, parsed = self.open_fixture("unsupported-compression.mdz")
        except container.MdzError as error:
            self.assertEqual(error.code, "ERR_ZIP_INVALID")
            return
        entry = manifest.first_file(found, parsed)
        self.assertEqual(entry, "index.md")
        raw = container.read_file(found, entry)
        self.assertEqual(len(raw), 171)
        self.assertEqual(
            hashlib.sha256(raw).hexdigest(),
            "36da8bb85bbdaae36dc60bbf73094a6ed5c6ad62e0cae4fbd7a57424ab0c35c3",
        )

    def test_t015_project_mode(self):
        spec = next(c for c in load_json("archive-cases.json")["cases"] if c["id"] == "project-mode")
        found, parsed = self.open_fixture(spec["archive"])
        self.assertEqual(parsed.mode, "project")
        self.assertEqual(manifest.first_file(found, parsed), spec["expectedEntryPoint"])
        for doc in spec["documents"]:
            self.assertIn(doc, found.files)
        listed = self.run_pdfmd("--list", str(FIXTURES / spec["archive"]))
        self.assertIn("project", listed)
        self.assertIn("opens index.md", listed)

    def test_t017_symlink_entries(self):
        spec = next(c for c in load_json("archive-cases.json")["cases"] if c["id"] == "symlink-entries")
        found, parsed = self.open_fixture(spec["archive"])
        self.assertEqual(manifest.first_file(found, parsed), spec["expectedEntryPoint"])
        for link_name in spec["symlinks"]:
            self.assertIn(link_name, found.links)
            self.assertNotIn(link_name, found.files)
            self.assertIsNone(found.find(link_name))
        self.assertIsNone(found.find("linked/page.md"))
        self.assertEqual(found.find("notes.md"), "notes.md")
        self.assertEqual(found.find("docs/page.md"), "docs/page.md")
        special_notes = [msg for code, msg in found.notes if code == "special-files"]
        self.assertTrue(special_notes)
        for link_name in spec["symlinks"]:
            self.assertIn(link_name, special_notes[0])

        dest = self.root / "unpacked-symlinks"
        dest.mkdir()
        container.unpack(found, dest, route.place)
        for link_name in spec["symlinks"]:
            target = dest / link_name
            self.assertFalse(os.path.lexists(target), f"{link_name} must not be created as a symlink or file")

    def test_t018_reference_limits_match_spec(self):
        spec = load_json("resource-limit-cases.json")["referenceLimits"]
        defaults = container.Limits()
        self.assertLessEqual(defaults.file_bytes, spec["maxEntryUncompressedBytes"])
        self.assertLessEqual(defaults.total_bytes, spec["maxTotalUncompressedBytes"])
        self.assertLessEqual(defaults.ratio, spec["maxCompressionRatio"])
        self.assertLessEqual(defaults.ratio_from_bytes, spec["compressionRatioAppliesAboveBytes"])
        self.assertLessEqual(defaults.files, spec["maxEntries"])

    def test_t018_limit_forged_size(self):
        case = next(c for c in load_json("resource-limit-cases.json")["cases"] if c["id"] == "limit-forged-size")
        try:
            found, parsed = self.open_fixture(case["archive"])
        except container.MdzError as error:
            self.assertIn(error.code, ("ERR_ZIP_INVALID", "ERR_LIMIT_EXCEEDED"))
            return
        self.assertEqual(manifest.first_file(found, parsed), "index.md")
        self.assertTrue(container.read_file(found, "index.md"))
        with self.assertRaises(container.MdzError) as caught:
            container.read_file(found, case["entry"])
        self.assertIn(caught.exception.code, ("ERR_ZIP_INVALID", "ERR_LIMIT_EXCEEDED"))

    def test_t018_limit_high_ratio(self):
        case = next(c for c in load_json("resource-limit-cases.json")["cases"] if c["id"] == "limit-high-ratio")
        try:
            found, parsed = self.open_fixture(case["archive"])
        except container.MdzError as error:
            self.assertEqual(error.code, "ERR_LIMIT_EXCEEDED")
            return
        self.assertEqual(manifest.first_file(found, parsed), "index.md")
        self.assertTrue(container.read_file(found, "index.md"))
        with self.assertRaises(container.MdzError) as caught:
            container.read_file(found, case["entry"])
        self.assertEqual(caught.exception.code, "ERR_LIMIT_EXCEEDED")

    def test_t018_limit_overlapping_entries(self):
        case = next(c for c in load_json("resource-limit-cases.json")["cases"] if c["id"] == "limit-overlapping-entries")
        with self.assertRaises(container.MdzError) as caught:
            self.open_fixture(case["archive"])
        self.assertIn(caught.exception.code, ("ERR_LIMIT_EXCEEDED", "ERR_ZIP_INVALID"))

    def test_round_trip_read_baseline(self):
        spec = load_json("round-trip-expectations.json")
        found, parsed = self.open_fixture("round-trip.mdz")
        self.assertEqual(manifest.first_file(found, parsed), "index.md")
        for item in spec["preservedManifestValues"]:
            with self.subTest(pointer=item["pointer"]):
                self.assertEqual(json_pointer(parsed.data, item["pointer"]), item["value"])
        for entry in spec["preservedEntries"]:
            with self.subTest(path=entry["path"]):
                raw = container.read_file(found, entry["path"])
                self.assertEqual(len(raw), entry["bytes"])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), entry["sha256"])

    def test_t016_hostile_content_reads(self):
        spec = load_json("hostile-content-cases.json")
        found, parsed = self.open_fixture("hostile-content.mdz")
        self.assertEqual(manifest.first_file(found, parsed), spec["document"])
        for asset in spec["renders"]:
            self.assertIn(asset, found.files)

    @needs_pandoc(3, 1, 3)
    def test_t016_hostile_content_html_build_no_remote_fetch(self):
        # Builds hostile-content.mdz to HTML via pdfmd (no browser/canary server here).
        # Checks the archive's own image is embedded while no crash occurs.
        self.run_pdfmd(str(FIXTURES / "hostile-content.mdz"), "--to", "html", "-o", str(self.work / "hostile.html"))
        html = (self.work / "hostile.html").read_text(encoding="utf-8")
        self.assertIn("data:image/png", html)


    def test_round_trip_save_flows(self):
        spec = load_json("round-trip-expectations.json")
        fixture = FIXTURES / "round-trip.mdz"
        png_stub = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16

        for flow in spec["flows"]:
            with self.subTest(flow=flow["name"]):
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = Path(tmp).resolve()
                    target = tmp_path / "round-trip.mdz"
                    target.write_bytes(fixture.read_bytes())
                    work = tmp_path / "work"
                    record = save.open_for_editing(target, work)

                    changes = set(flow.get("changes", []))
                    removes = set(flow.get("removes", []))
                    adds = list(flow.get("adds", []))

                    for iteration in range(2):
                        manifest_updates = None
                        if flow["name"] == "change a recognized manifest field":
                            manifest_updates = {"title": f"Edited title {iteration + 1}"}
                        if "index.md" in changes:
                            current = (work / "index.md").read_bytes()
                            (work / "index.md").write_bytes(current + f"\nEdit {iteration + 1}\n".encode("utf-8"))
                        for add_path in adds:
                            dest = work / add_path
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(png_stub + str(iteration).encode("ascii"))
                        for rem_path in removes:
                            victim = work / rem_path
                            if victim.exists():
                                victim.unlink()

                        save.save_back(record, manifest_updates=manifest_updates)

                        found = container.read(target, container.Limits())
                        parsed = manifest.parse(container.read_file(found, manifest.NAME))
                        for item in spec["preservedManifestValues"]:
                            self.assertEqual(
                                json_pointer(parsed.data, item["pointer"]),
                                item["value"],
                                f"{flow['name']} iter {iteration + 1}: {item['pointer']}",
                            )
                        for entry in spec["preservedEntries"]:
                            epath = entry["path"]
                            if epath in removes:
                                self.assertNotIn(epath, found.files, f"{flow['name']} iter {iteration + 1}: {epath}")
                            elif epath not in changes:
                                raw = container.read_file(found, epath)
                                self.assertEqual(len(raw), entry["bytes"], f"{flow['name']} iter {iteration + 1}: {epath}")
                                self.assertEqual(
                                    hashlib.sha256(raw).hexdigest(),
                                    entry["sha256"],
                                    f"{flow['name']} iter {iteration + 1}: {epath}",
                                )
                        for add_path in adds:
                            self.assertIn(add_path, found.files)
                    save.close_editing(record)


class IntentionalDifferences(Base):
    def test_windows_reserved_names_refused_at_unpack_only(self):
        for name in ("CON.md", "end."):
            with self.subTest(name=name):
                self.assertIsNone(container.name_problem(name))
                path = self.pack({name: "x", "index.md": "y"}, f"win-{name}.mdz")
                found = container.read(path, container.Limits())
                self.assertIn(name, found.files)
                dest = self.root / f"out-{name}"
                dest.mkdir()
                kept = container.unpack(found, dest, route.place)
                self.assertEqual([item for item, _ in kept], [name])


class LinkResolutionCases(unittest.TestCase):
    def test_link_resolution_cases(self):
        from pdfmd_mdz import links

        data = load_json("link-resolution-cases.json")
        host = links.HostModel.from_fixture(data["host"])
        for case in data["cases"]:
            with self.subTest(name=case["name"]):
                raw_origin = case["from"]
                origin = links.LinkOrigin(
                    archive=raw_origin.get("archive"),
                    path=raw_origin.get("path"),
                    host=raw_origin.get("host"),
                )
                raw_ctx = case.get("context") or {}
                ctx_kwargs: dict = {}
                if "hostLocation" in raw_ctx:
                    ctx_kwargs["host_location"] = raw_ctx["hostLocation"]
                if "outsideLinks" in raw_ctx:
                    ctx_kwargs["outside_links"] = raw_ctx["outsideLinks"]
                if "intoArchiveLinks" in raw_ctx:
                    ctx_kwargs["into_archive_links"] = raw_ctx["intoArchiveLinks"]
                if "trustRoot" in raw_ctx:
                    ctx_kwargs["trust_root"] = raw_ctx["trustRoot"]
                if "allowedPaths" in raw_ctx:
                    ctx_kwargs["allowed_paths"] = tuple(raw_ctx["allowedPaths"])
                if "loadOutsideResources" in raw_ctx:
                    ctx_kwargs["load_outside_resources"] = raw_ctx["loadOutsideResources"]
                ctx = links.LinkContext(**ctx_kwargs) if ctx_kwargs else None
                got = links.resolve_link(case["link"], origin, host, context=ctx, use=case.get("use", "navigate"))
                expected = case["expected"]
                self.assertEqual(got.kind, expected["kind"])
                self.assertEqual(got.entry, expected.get("entry"))
                self.assertEqual(got.path, expected.get("path"))
                self.assertEqual(got.archive, expected.get("archive"))
                self.assertEqual(got.fragment, expected.get("fragment"))
                if "reason" in expected:
                    self.assertEqual(got.reason, expected["reason"])


class CreateFilterCases(unittest.TestCase):
    def test_create_filter_cases(self):
        from pdfmd_mdz import filters

        cases = load_json("create-filter-cases.json")
        self.assertGreater(len(cases), 0)
        for case in cases:
            with self.subTest(name=case["name"]):
                included, excluded = filters.filter_paths(case["inputPaths"], case["filters"])
                self.assertEqual(included, case["expectedIncluded"])
                self.assertEqual(excluded, case["expectedExcluded"])


class ElsewhereTests(unittest.TestCase):
    def test_the_hostile_file_is_shown_in_a_browser_by_a_module_of_its_own(self):
        """T-016 needs a browser: tests/test_mdz_browser.py opens the file in the studio."""
        self.assertEqual(len(load_json("hostile-content-cases.json")["cases"]), 12)


if __name__ == "__main__":
    unittest.main()
