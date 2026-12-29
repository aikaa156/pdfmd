"""`pdfmd --edit`, the small full-screen editor: driven with scripted keys through prompt_toolkit's pipe input."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

os.environ["PDFMD_CONFIG"] = ""
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="pdfmd-test-config-")
os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"]

import pdfmd_edit  # noqa: E402

CTRL = {"S": "\x13", "B": "\x02", "X": "\x18", "G": "\x07", "W": "\x17", "K": "\x0b", "U": "\x15", "Z": "\x1a"}


class Helpers(unittest.TestCase):
    def test_find_wraps_and_is_case_blind_unless_the_needle_has_a_capital(self):
        text = "alpha Beta alpha"
        self.assertEqual(pdfmd_edit.find_from(text, "alpha", 1), 11)
        self.assertEqual(pdfmd_edit.find_from(text, "alpha", 12), 0)          # wrapped
        self.assertEqual(pdfmd_edit.find_from(text, "beta", 0), 6)
        self.assertIsNone(pdfmd_edit.find_from(text, "BETA", 0))
        self.assertIsNone(pdfmd_edit.find_from(text, "", 0))

    def test_save_replaces_the_file_whole_and_leaves_no_temporary(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "a.md"
            target.write_text("old", encoding="utf-8")
            pdfmd_edit.save_text(target, "new\nline\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "new\nline\n")
            self.assertEqual([item.name for item in Path(folder).iterdir()], ["a.md"])


@unittest.skipUnless(pdfmd_edit.available(), "prompt_toolkit is not installed")
class Editing(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "doc.md"
        self.path.write_text("# T\n\nline two\nline three\n", encoding="utf-8")
        self.built: list[str] = []

    def drive(self, keys: str, build=True) -> int:
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput

        def make(path: Path):
            self.built.append(path.read_text(encoding="utf-8"))
            return True, "OK    doc.md", path.with_suffix(".pdf")
        with create_pipe_input() as pipe:
            pipe.send_text(keys)
            return pdfmd_edit.run(self.path, build=make if build else None, opener=lambda target: None,
                                  input=pipe, output=DummyOutput())

    def test_go_to_line_type_find_save_and_build(self):
        status = self.drive(CTRL["G"] + "3\r" + "XX" + CTRL["W"] + "three\r" + "!" + CTRL["S"] + CTRL["B"] + CTRL["X"])
        self.assertEqual(status, 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "# T\n\nXXline two\nline !three\n")
        self.assertEqual(self.built, ["# T\n\nXXline two\nline !three\n"])

    def test_build_saves_first(self):
        self.drive("abc" + CTRL["B"] + CTRL["X"])
        self.assertTrue(self.path.read_text(encoding="utf-8").startswith("abc# T"))
        self.assertEqual(len(self.built), 1)

    def test_exit_waits_for_a_build_that_has_not_been_scheduled_yet(self):
        from unittest import mock

        class DeferredWorker:
            # Model a loaded machine: start accepts the work but the worker
            # receives no CPU until its caller waits for it. No timed sleeps.
            def __init__(self, *, target, daemon):
                self.target = target

            def start(self):
                pass

            def join(self):
                self.target()

        # Patch only the editor's module reference, leaving prompt_toolkit's
        # own threading intact. The existing save/build/exit test stays too.
        with mock.patch.object(pdfmd_edit, "threading", mock.Mock(Thread=DeferredWorker)):
            self.assertEqual(self.drive("abc" + CTRL["B"] + CTRL["X"]), 0)
        self.assertEqual(self.built, ["abc# T\n\nline two\nline three\n"])

    def test_leaving_with_unsaved_changes_asks_once(self):
        self.drive("zzz" + CTRL["X"] + CTRL["X"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "# T\n\nline two\nline three\n")      # not saved

    def test_cut_and_paste_a_line(self):
        self.drive(CTRL["G"] + "3\r" + CTRL["K"] + CTRL["G"] + "1\r" + CTRL["U"] + CTRL["S"] + CTRL["X"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "line two\n# T\n\nline three\n")

    def test_a_new_file_is_made_on_the_first_save(self):
        self.path = Path(self.folder.name) / "new.md"
        self.drive("hello" + CTRL["S"] + CTRL["X"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "hello")


class VsCode(unittest.TestCase):
    def test_init_vscode_writes_tasks_once_and_never_overwrites(self):
        import json
        import re
        with tempfile.TemporaryDirectory() as folder:
            env = {**os.environ, "XDG_CONFIG_HOME": os.environ["XDG_CONFIG_HOME"], "APPDATA": os.environ["XDG_CONFIG_HOME"]}
            first = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "--init-vscode"], cwd=folder,
                                   capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(first.returncode, 0, first.stderr)
            target = Path(folder) / ".vscode" / "tasks.json"
            data = json.loads(re.sub(r"^\s*//.*\n", "", target.read_text(encoding="utf-8"), flags=re.M))
            labels = [task["label"] for task in data["tasks"]]
            self.assertIn("pdfmd: build", labels)
            fix = next(task for task in data["tasks"] if task["label"] == "pdfmd: fix tables")
            self.assertEqual(fix["args"], ["--fix-tables", "${file}"])
            matcher = next(task for task in data["tasks"] if task["label"] == "pdfmd: check")["problemMatcher"]["pattern"]
            found = re.match(matcher["regexp"], "doc.md:7: error: image not found: a.png  [image-missing]")
            self.assertEqual(found.groups(), ("doc.md", "7", "error", "image not found: a.png  [image-missing]"))
            target.write_text("mine", encoding="utf-8")
            second = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "--init-vscode"], cwd=folder,
                                    capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(second.returncode, 1)
            self.assertEqual(target.read_text(encoding="utf-8"), "mine")

    def test_the_extension_declares_every_command_it_registers(self):
        import json
        manifest = json.loads((ROOT / "vscode" / "package.json").read_text(encoding="utf-8"))
        declared = {command["command"] for command in manifest["contributes"]["commands"]}
        source = (ROOT / "vscode" / "extension.js").read_text(encoding="utf-8")
        import re
        registered = set(re.findall(r'add\("(pdfmd\.[A-Za-z]+)"', source))
        self.assertEqual(declared, registered)


class CommandLine(unittest.TestCase):
    @unittest.skipIf(pdfmd_edit.available(), "prompt_toolkit is installed")
    def test_without_prompt_toolkit_it_says_how_to_get_it(self):
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "--edit"], capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "XDG_CONFIG_HOME": os.environ["XDG_CONFIG_HOME"], "APPDATA": os.environ["XDG_CONFIG_HOME"]})
        self.assertEqual(done.returncode, 1)
        self.assertIn("--install tui", done.stderr)


class EditSafetyAndErrorHandlers(unittest.TestCase):
    """Regression coverage for lib/pdfmd_edit/ (item 7b): write safety (CRLF, BOM, symlinks,
    read-only, external modification, ENOSPC), hostile manifests and kept broad handlers."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()

    def test_line_ends_of_a_long_document_are_put_back_without_a_wait(self):
        import time
        lines = ["" if number % 2 else ("| a | b |", "- item", f"word {number % 900}")[number % 3] for number in range(20000)]
        edited = [*lines[:6000], "changed", *lines[6001:12000], "more", *lines[12000:]]
        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                ends = ["\r\n"] * len(lines)
                if mixed:
                    ends[5], ends[-5] = "\n", "\n"
                old, eols, default, seen = pdfmd_edit.split_line_ends("".join(map("".join, zip(lines, ends))))
                self.assertEqual((default, seen), ("\r\n", mixed))
                before = time.monotonic()
                joined = pdfmd_edit.join_line_ends("\n".join(edited) + "\n", old, eols, default)
                self.assertLess(time.monotonic() - before, 5)          # it took half a minute
                self.assertEqual(joined.replace("\r\n", "\n"), "\n".join(edited) + "\n")
                found = pdfmd_edit.split_line_ends(joined)[1]
                self.assertEqual([number for number, end in enumerate(found) if end == "\n"], [5, len(found) - 5] if mixed else [])

    def test_untouched_lines_keep_their_ends_whatever_is_in_them(self):
        for raw in ("", "a", "a\r\nb\nc", "p\x0cq\r\nr\rs\nu\u2028v\r\n\n", "\n\r\n\n"):
            with self.subTest(raw=raw):
                self.assertEqual(pdfmd_edit.join_line_ends(raw.replace("\r\n", "\n"), *pdfmd_edit.split_line_ends(raw)[:3]), raw)

    def test_a_changed_hidden_source_file_counts_as_an_edit(self):
        import pdfmd  # noqa: F401
        from pdfmd_edit.command import source_snapshot
        for name in ("a.md", ".pdfmd/metadata.yaml", "sub/.pdfmd/config.yaml", ".kit"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(b"one\n")
        first = source_snapshot(self.root, set())
        self.assertEqual(set(first), {"a.md", ".pdfmd/metadata.yaml", "sub/.pdfmd/config.yaml", ".kit"})
        for name in (".DS_Store", ".a.md.swp", ".backups/a.hst", "a.aux"):          # what an editor and a build leave is no edit
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(b"x")
        self.assertEqual(source_snapshot(self.root, set(), set(first)), first)
        for name in first:
            (self.root / name).write_bytes(b"two\n")
            self.assertNotEqual(source_snapshot(self.root, set(), set(first)), first, name)
            (self.root / name).write_bytes(b"one\n")
        (self.root / ".pdfmd" / "new.yaml").write_bytes(b"x")
        self.assertNotEqual(source_snapshot(self.root, set(), set(first)), first)

    def test_save_text_preserves_symlink_crlf_bom_refuses_readonly_and_cleans_up_on_enospc(self):
        import errno
        from unittest import mock
        from env_support import can_symlink

        # CRLF and UTF-8 BOM preserved when requested.
        crlf_bom = self.root / "crlf_bom.md"
        pdfmd_edit.save_text(crlf_bom, "line one\nline two\n", newline="\r\n", bom=True)
        self.assertEqual(crlf_bom.read_bytes(), b"\xef\xbb\xbfline one\r\nline two\r\n")

        # Symlink target is updated while the symlink stays a symlink.
        if can_symlink():
            real = self.root / "real.md"
            real.write_bytes(b"before\n")
            link = self.root / "link.md"
            link.symlink_to(real)
            pdfmd_edit.save_text(link, "after\n")
            self.assertTrue(link.is_symlink())
            self.assertEqual(real.read_bytes(), b"after\n")

        # Read-only file is not overwritten.
        ro = self.root / "readonly.md"
        ro.write_bytes(b"do not touch\n")
        ro.chmod(0o444)
        self.addCleanup(ro.chmod, 0o644)
        with self.assertRaises(PermissionError):
            pdfmd_edit.save_text(ro, "overwritten\n")
        self.assertEqual(ro.read_bytes(), b"do not touch\n")

        # ENOSPC mid-write leaves the original file intact and leaks no temporary file.
        disk_dir = self.root / "disk"
        disk_dir.mkdir()
        target = disk_dir / "doc.md"
        target.write_bytes(b"original\n")
        real_open = open

        def fail_on_write(file, mode="r", *args, **kwargs):
            handle = real_open(file, mode, *args, **kwargs)
            if "x" in mode or "w" in mode:
                class FailingHandle:
                    def __enter__(self_inner):
                        return self_inner
                    def __exit__(self_inner, *exc):
                        handle.close()
                    def write(self_inner, _data):
                        raise OSError(errno.ENOSPC, "No space left on device")
                return FailingHandle()
            return handle

        with mock.patch("builtins.open", side_effect=fail_on_write), \
                self.assertRaises(OSError):
            pdfmd_edit.save_text(target, "new text\n")
        self.assertEqual(target.read_bytes(), b"original\n")
        self.assertEqual([item.name for item in disk_dir.iterdir()], ["doc.md"])

    @unittest.skipUnless(pdfmd_edit.available(), "prompt_toolkit is not installed")
    def test_editor_preserves_crlf_bom_symlink_refuses_non_utf8_readonly_and_external_change(self):
        import contextlib
        import io
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        from env_support import can_symlink

        def drive(path: Path, keys: str, build=None) -> int:
            with create_pipe_input() as pipe:
                pipe.send_text(keys)
                return pdfmd_edit.run(path, build=build, opener=lambda _: None, input=pipe, output=DummyOutput())

        # CRLF + UTF-8 BOM preserved across edit and Ctrl-S.
        p = self.root / "win.md"
        p.write_bytes(b"\xef\xbb\xbf# Title\r\n\r\nBody\r\n")
        self.assertEqual(drive(p, "X" + CTRL["S"] + CTRL["X"]), 0)
        self.assertEqual(p.read_bytes(), b"\xef\xbb\xbfX# Title\r\n\r\nBody\r\n")

        # Symlink preserved across edit and Ctrl-S.
        if can_symlink():
            real = self.root / "sym_real.md"
            real.write_bytes(b"hello\n")
            link = self.root / "sym_link.md"
            link.symlink_to(real)
            self.assertEqual(drive(link, "!" + CTRL["S"] + CTRL["X"]), 0)
            self.assertTrue(link.is_symlink())
            self.assertEqual(real.read_bytes(), b"!hello\n")

        # Non-UTF-8 file is refused on open without changing it.
        bad = self.root / "latin1.md"
        bad.write_bytes(b"# Caf\xe9\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(drive(bad, CTRL["X"]), 1)
        self.assertIn("cannot read", out.getvalue())
        self.assertEqual(bad.read_bytes(), b"# Caf\xe9\n")

        # Read-only file cannot be overwritten by Ctrl-S.
        ro = self.root / "ro_edit.md"
        ro.write_bytes(b"locked\n")
        ro.chmod(0o444)
        self.addCleanup(ro.chmod, 0o644)
        self.assertEqual(drive(ro, "X" + CTRL["S"] + CTRL["X"] + CTRL["X"]), 0)
        self.assertEqual(ro.read_bytes(), b"locked\n")

        # External modification while open: first Ctrl-S refuses overwrite, second confirms.
        ext = self.root / "ext.md"
        ext.write_bytes(b"v1\n")
        from unittest import mock
        real_read = Path.read_bytes
        calls = {"n": 0}

        def hijack_after_open(self_path):
            data = real_read(self_path)
            if self_path == ext and calls["n"] == 0:
                calls["n"] += 1
                ext.write_bytes(b"external edit\n")
            return data

        with mock.patch.object(Path, "read_bytes", hijack_after_open):
            # One Ctrl-S warns instead of clobbering; ^X ^X exits leaving external edit intact.
            self.assertEqual(drive(ext, "mine" + CTRL["S"] + CTRL["X"] + CTRL["X"]), 0)
        self.assertEqual(ext.read_bytes(), b"external edit\n")

        # Two Ctrl-S presses confirm overwrite.
        ext.write_bytes(b"v1\n")
        calls["n"] = 0
        with mock.patch.object(Path, "read_bytes", hijack_after_open):
            self.assertEqual(drive(ext, "mine" + CTRL["S"] + CTRL["S"] + CTRL["X"]), 0)
        self.assertEqual(ext.read_bytes(), b"minev1\n")

        # H1 (kept broad): arbitrary build callback exception does not wedge the editor.
        ok_doc = self.root / "build_err.md"
        ok_doc.write_bytes(b"# Hi\n")
        count = {"n": 0}

        def flaky_build(_path):
            count["n"] += 1
            if count["n"] == 1:
                raise TypeError("broken callback")
            return True, "OK", None

        self.assertEqual(drive(ok_doc, CTRL["B"] + CTRL["X"]), 0)
        self.assertEqual(count["n"], 0)  # no build callback passed yet
        self.assertEqual(drive(ok_doc, CTRL["B"] + CTRL["X"], build=flaky_build), 0)
        self.assertEqual(count["n"], 1)

    def test_deliver_edited_pdf_preserves_backup_cleans_up_on_enospc_and_refuses_readonly(self):
        import errno
        from unittest import mock
        import pdfmd  # noqa: F401
        import pdfmd_edit.command as edit_cmd

        folder = self.root / "deliver"
        folder.mkdir()
        pdf = folder / "doc.pdf"
        pdf.write_bytes(b"%PDF-1.4 old\n")
        built = self.root / "built.pdf"
        built.write_bytes(b"%PDF-1.4 new\n")

        # Read-only PDF is refused before touching it.
        pdf.chmod(0o444)
        self.addCleanup(pdf.chmod, 0o644)
        with self.assertRaises(PermissionError):
            edit_cmd.deliver_edited_pdf(built, pdf)
        self.assertEqual(pdf.read_bytes(), b"%PDF-1.4 old\n")
        pdf.chmod(0o644)

        # Backup keeps the old PDF's modification time.
        old_mtime = 1700000000
        os.utime(pdf, (old_mtime, old_mtime))

        # Two deliveries in the same second keep distinct backups.
        fixed_now = mock.Mock()
        fixed_now.strftime.return_value = "20261229-120000"
        with mock.patch.object(edit_cmd, "datetime", mock.Mock(now=mock.Mock(return_value=fixed_now))):
            b1 = edit_cmd.deliver_edited_pdf(built, pdf)
            built.write_bytes(b"%PDF-1.4 newer\n")
            b2 = edit_cmd.deliver_edited_pdf(built, pdf)
        self.assertNotEqual(b1, b2)
        self.assertEqual(b1.read_bytes(), b"%PDF-1.4 old\n")
        self.assertLess(abs(b1.stat().st_mtime - old_mtime), 2)
        self.assertEqual(b2.read_bytes(), b"%PDF-1.4 new\n")
        self.assertEqual(pdf.read_bytes(), b"%PDF-1.4 newer\n")

        # ENOSPC on replacement leaves PDF intact and leaks no temporary files.
        before = pdf.read_bytes()
        with mock.patch.object(edit_cmd.core, "atomic_write_bytes",
                               side_effect=[None, OSError(errno.ENOSPC, "No space left on device")]), \
                self.assertRaises(OSError):
            edit_cmd.deliver_edited_pdf(built, pdf)
        self.assertEqual(pdf.read_bytes(), before)
        self.assertEqual([item.name for item in folder.iterdir() if item.name.endswith((".tmp", ".part"))], [])

    def test_hostile_manifests_and_kept_broad_pypdf_handlers_in_edit_command(self):
        import argparse
        import contextlib
        import io
        import json
        from unittest import mock
        import pdfmd
        import pdfmd_edit.command as edit_cmd

        try:
            from pypdf.generic import ByteStringObject, TextStringObject
        except ImportError:
            self.skipTest("needs pypdf")

        valid_src = b"---\npdfmd-assembled: true\ntitle: T\n---\n\nHello.\n"
        valid_man = {
            "format": 2, "pdfmd": pdfmd.PDFMD_VERSION, "name": "doc.md", "source": pdfmd.ATTACH_SOURCE,
            "sha256": pdfmd.sha256_text(valid_src.decode("utf-8")), "extras": [],
        }
        before = {pdfmd.ATTACH_MANIFEST: json.dumps(valid_man).encode("utf-8"), pdfmd.ATTACH_SOURCE: valid_src}
        damaged = self.root / "damaged.pdf"
        damaged.write_bytes(b"%PDF-1.4\ntruncated garbage")
        args = argparse.Namespace(editor="true", path=[damaged])

        # H2 & H3 (kept broad): damaged PDF and arbitrary pypdf errors handled cleanly.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(edit_cmd.edit_pdf_command(args, damaged, []), 1)
        self.assertIn("not readable as a PDF", err.getvalue())
        self.assertIn("the rebuilt PDF cannot be read", edit_cmd.source_lost(before, damaged))

        for exc in (KeyError("/CFM"), AttributeError("no get_data"), TypeError("NumberObject"),
                    NotImplementedError("V=99"), ValueError("bad xref")):
            with self.subTest(exc=type(exc).__name__), \
                    mock.patch.object(pdfmd, "read_pdf_attachments", side_effect=exc):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(edit_cmd.edit_pdf_command(args, damaged, []), 1)
                self.assertIn("not readable as a PDF", err.getvalue())
                self.assertIn("the rebuilt PDF cannot be read", edit_cmd.source_lost(before, damaged))

        # Hostile manifests in source_carried, source_lost and edit_pdf_command never raise tracebacks.
        hostile_cases = [
            {pdfmd.ATTACH_MANIFEST: b"\xff\xfe", pdfmd.ATTACH_SOURCE: b"hi"},
            {pdfmd.ATTACH_MANIFEST: b"{", pdfmd.ATTACH_SOURCE: b"hi"},
            {pdfmd.ATTACH_MANIFEST: b"[" * 1200 + b"]" * 1200, pdfmd.ATTACH_SOURCE: b"hi"},
            {pdfmd.ATTACH_MANIFEST: b"[1, 2]", pdfmd.ATTACH_SOURCE: b"hi"},
            {pdfmd.ATTACH_MANIFEST: json.dumps({**valid_man, "extras": "str"}).encode("utf-8"), pdfmd.ATTACH_SOURCE: valid_src},
            {pdfmd.ATTACH_MANIFEST: json.dumps({**valid_man, "extras": ["x"]}).encode("utf-8"), pdfmd.ATTACH_SOURCE: valid_src},
            {pdfmd.ATTACH_MANIFEST: json.dumps({**valid_man, "extras": [{"inline": True}]}).encode("utf-8"), pdfmd.ATTACH_SOURCE: valid_src},
            {pdfmd.ATTACH_MANIFEST: json.dumps({**valid_man, "extras": [{"inline": True, "path": [1]}]}).encode("utf-8"), pdfmd.ATTACH_SOURCE: valid_src},
            {pdfmd.ATTACH_MANIFEST: json.dumps({**valid_man, "source": [1]}).encode("utf-8"), pdfmd.ATTACH_SOURCE: valid_src},
            {ByteStringObject(b"files/x.txt"): b"x", TextStringObject(pdfmd.ATTACH_MANIFEST): json.dumps(valid_man).encode("utf-8"), TextStringObject(pdfmd.ATTACH_SOURCE): valid_src},
        ]
        for idx, atts in enumerate(hostile_cases):
            with self.subTest(idx=idx):
                self.assertIsInstance(edit_cmd.source_carried(atts), set)
                with mock.patch.object(pdfmd, "read_pdf_attachments", return_value=atts):
                    res = edit_cmd.source_lost(before, damaged)
                    self.assertTrue(res is None or isinstance(res, str))
                    if idx < 4:
                        self.assertIn("unreadable source manifest", res)
                        err = io.StringIO()
                        with contextlib.redirect_stderr(err):
                            self.assertEqual(edit_cmd.edit_pdf_command(args, damaged, []), 1)
                        self.assertIn("invalid source manifest", err.getvalue())

    def test_mixed_line_endings_preserved_per_line_and_reported(self):
        # Untouched lines keep their own line endings; edited/new lines use the majority kind.
        p = self.root / "mixed.md"
        p.write_bytes(b"first\r\nsecond\nthird\n")
        lines, eols, default_eol, mixed = pdfmd_edit.split_line_ends("first\r\nsecond\nthird\n")
        self.assertTrue(mixed)
        self.assertEqual(default_eol, "\n")
        self.assertEqual(
            pdfmd_edit.join_line_ends("first\nsecond\nthird!\n", lines, eols, default_eol),
            "first\r\nsecond\nthird!\n",
        )
        if pdfmd_edit.available():
            from prompt_toolkit.input import create_pipe_input
            from prompt_toolkit.output import DummyOutput

            with create_pipe_input() as pipe:
                pipe.send_text(CTRL["G"] + "3\r" + "!" + CTRL["S"] + CTRL["X"])
                rc = pdfmd_edit.run(p, build=None, opener=lambda _: None, input=pipe, output=DummyOutput())
            self.assertEqual(rc, 0)
            self.assertEqual(p.read_bytes(), b"first\r\nsecond\n!third\n")

    def test_edit_pdf_readonly_preflight_and_keeps_edited_source_on_every_failure(self):
        import argparse
        import contextlib
        import errno
        import io
        import itertools
        import shutil
        from unittest import mock
        import pdfmd
        import pdfmd_edit.command as edit_cmd

        try:
            import pypdf
        except ImportError:
            self.skipTest("needs pypdf")

        def make_source_pdf(target: Path, extra_files: dict[str, bytes] | None = None) -> None:
            proj = self.root / f"src_{target.stem}_{id(target)}"
            proj.mkdir(parents=True, exist_ok=True)
            doc = proj / "doc.md"
            doc.write_bytes(b"---\ntitle: T\n---\n\nOriginal body.\n")
            for rel, data in (extra_files or {}).items():
                ep = proj / rel
                ep.parent.mkdir(parents=True, exist_ok=True)
                ep.write_bytes(data)
            w = pypdf.PdfWriter()
            w.add_blank_page(200, 200)
            with target.open("wb") as fh:
                w.write(fh)
            with mock.patch.object(pdfmd, "BUNDLE_CLI", "all" if extra_files else None), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                atts, _, _ = pdfmd.source_attachments(doc, target, [], [], [], None)
                pdfmd.write_pdf_attachments(target, atts)

        # 1. Read-only PDF is refused before opening any editor.
        ro_pdf = self.root / "ro.pdf"
        make_source_pdf(ro_pdf)
        ro_pdf.chmod(0o444)
        self.addCleanup(ro_pdf.chmod, 0o644)
        args = argparse.Namespace(editor="true", path=[ro_pdf])
        err = io.StringIO()
        with mock.patch.object(subprocess, "Popen") as popen, contextlib.redirect_stderr(err):
            rc = edit_cmd.edit_pdf_command(args, ro_pdf, [])
        self.assertEqual(rc, 1)
        popen.assert_not_called()
        self.assertIn("read-only", err.getvalue())

        # 2a. Failed rebuild keeps edited source beside PDF as NAME.edited/, then NAME.edited-2/.
        fail_dir = self.root / "fail_case"
        fail_dir.mkdir()
        fail_pdf = fail_dir / "paper.pdf"
        make_source_pdf(fail_pdf)
        before_bytes = fail_pdf.read_bytes()

        def edit_in_popen(cmd, **_kwargs):
            Path(cmd[-1]).write_bytes(b"---\npdfmd-assembled: true\ntitle: T\n---\n\nEdited body!\n")
            return mock.Mock(poll=mock.Mock(return_value=0))

        fail_run = subprocess.CompletedProcess([], 1, stdout="", stderr="broken build")
        args_fail = argparse.Namespace(editor="fakeed", path=[fail_pdf])
        for expected_name in ("paper.edited", "paper.edited-2"):
            err = io.StringIO()
            with mock.patch.object(subprocess, "Popen", side_effect=edit_in_popen), \
                    mock.patch.object(subprocess, "run", return_value=fail_run), \
                    mock.patch.object(edit_cmd.time, "sleep", return_value=None), \
                    mock.patch.object(edit_cmd.time, "monotonic", side_effect=itertools.count(0.0, 10.0)), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = edit_cmd.edit_pdf_command(args_fail, fail_pdf, [])
            self.assertEqual(rc, 1)
            self.assertEqual(fail_pdf.read_bytes(), before_bytes)
            kept = fail_dir / expected_name
            self.assertTrue(kept.is_dir(), err.getvalue())
            self.assertIn(b"Edited body!", (kept / "doc.md").read_bytes())
            self.assertIn(expected_name, err.getvalue())

        # 2b. Editing ONLY a non-Markdown file (extra.tex) counts as a change and is kept on failure.
        aux_dir = self.root / "aux_case"
        aux_dir.mkdir()
        aux_pdf = aux_dir / "aux.pdf"
        make_source_pdf(aux_pdf, {"extra.bin": b"\x00\x01old"})

        def edit_aux_only(cmd, **_kwargs):
            folder = Path(cmd[-1]).parent
            (folder / "extra.bin").write_bytes(b"\x00\x01edited-aux")
            return mock.Mock(poll=mock.Mock(return_value=0))

        out_s, err_s = io.StringIO(), io.StringIO()
        with mock.patch.object(subprocess, "Popen", side_effect=edit_aux_only), \
                mock.patch.object(subprocess, "run", return_value=fail_run), \
                mock.patch.object(edit_cmd.time, "sleep", return_value=None), \
                mock.patch.object(edit_cmd.time, "monotonic", side_effect=itertools.count(0.0, 10.0)), \
                contextlib.redirect_stdout(out_s), contextlib.redirect_stderr(err_s):
            rc = edit_cmd.edit_pdf_command(argparse.Namespace(editor="fakeed", path=[aux_pdf]), aux_pdf, [])
        self.assertEqual(rc, 1)
        self.assertNotIn("No change", out_s.getvalue())
        self.assertEqual((aux_dir / "aux.edited" / "extra.bin").read_bytes(), b"\x00\x01edited-aux")

        # 2c. Delivery failure (ENOSPC) keeps edited source in NAME.edited/ without traceback.
        enospc_dir = self.root / "enospc_case"
        enospc_dir.mkdir()
        enospc_pdf = enospc_dir / "disk.pdf"
        make_source_pdf(enospc_pdf)
        enospc_before = enospc_pdf.read_bytes()

        def ok_rebuild(cmd, **_kwargs):
            src_md = Path(cmd[-1])
            shutil.copy2(enospc_pdf, src_md.with_suffix(".pdf"))
            return subprocess.CompletedProcess(cmd, 0, stdout="OK", stderr="")

        err = io.StringIO()
        with mock.patch.object(subprocess, "Popen", side_effect=edit_in_popen), \
                mock.patch.object(subprocess, "run", side_effect=ok_rebuild), \
                mock.patch.object(edit_cmd, "deliver_edited_pdf",
                                  side_effect=OSError(errno.ENOSPC, "No space left on device")), \
                mock.patch.object(edit_cmd.time, "sleep", return_value=None), \
                mock.patch.object(edit_cmd.time, "monotonic", side_effect=itertools.count(0.0, 10.0)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = edit_cmd.edit_pdf_command(argparse.Namespace(editor="fakeed", path=[enospc_pdf]), enospc_pdf, [])
        self.assertEqual(rc, 1)
        self.assertEqual(enospc_pdf.read_bytes(), enospc_before)
        self.assertIn(b"Edited body!", (enospc_dir / "disk.edited" / "doc.md").read_bytes())

        # 2d. Read-only parent folder: NAME.edited/ cannot be written, so temp folder stays in place.
        rodir = self.root / "ro_parent"
        rodir.mkdir()
        rodir_pdf = rodir / "stuck.pdf"
        make_source_pdf(rodir_pdf)
        rodir.chmod(0o555)
        self.addCleanup(rodir.chmod, 0o755)
        if not os.access(rodir, os.W_OK):
            err = io.StringIO()
            with mock.patch.object(subprocess, "Popen", side_effect=edit_in_popen), \
                    mock.patch.object(subprocess, "run", return_value=fail_run), \
                    mock.patch.object(edit_cmd.time, "sleep", return_value=None), \
                    mock.patch.object(edit_cmd.time, "monotonic", side_effect=itertools.count(0.0, 10.0)), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = edit_cmd.edit_pdf_command(argparse.Namespace(editor="fakeed", path=[rodir_pdf]), rodir_pdf, [])
            self.assertEqual(rc, 1)
            self.assertIn("KEPT", err.getvalue())
            # Extract kept temp folder path and verify edited text survived there, then clean it up.
            import re
            hit = re.search(r"edited source in (\S+)", err.getvalue())
            self.assertIsNotNone(hit, err.getvalue())
            kept_tmp = Path(hit.group(1))
            self.addCleanup(shutil.rmtree, kept_tmp.parent, True)
            self.assertIn(b"Edited body!", (kept_tmp / "doc.md").read_bytes())

        # 2e. Ctrl-C during rebuild keeps edited source in NAME.edited/.
        cc_dir = self.root / "ctrlc_case"
        cc_dir.mkdir()
        cc_pdf = cc_dir / "cc.pdf"
        make_source_pdf(cc_pdf)
        err = io.StringIO()
        with mock.patch.object(subprocess, "Popen", side_effect=edit_in_popen), \
                mock.patch.object(subprocess, "run", side_effect=KeyboardInterrupt), \
                mock.patch.object(edit_cmd.time, "sleep", return_value=None), \
                mock.patch.object(edit_cmd.time, "monotonic", side_effect=itertools.count(0.0, 10.0)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            with self.assertRaises(KeyboardInterrupt):
                edit_cmd.edit_pdf_command(argparse.Namespace(editor="fakeed", path=[cc_pdf]), cc_pdf, [])
        self.assertIn(b"Edited body!", (cc_dir / "cc.edited" / "doc.md").read_bytes())


class EditReview(unittest.TestCase):
    """What a second reading of 3.36.79 to 3.36.82 found: texts, notes and copies that were lost on the way."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()

    def pdf(self, body="Original body.\n", outside=None):
        import contextlib
        import io
        from unittest import mock
        import pdfmd
        try:
            import pypdf
        except ImportError:
            self.skipTest("needs pypdf")
        source = self.root / "from" / "sub"
        source.mkdir(parents=True)
        for name, data in (outside or {}).items():
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes(data)
        document = source / "doc.md"
        document.write_text(f"---\ntitle: T\n---\n\n{body}", encoding="utf-8", newline="\n")
        target = self.root / "paper.pdf"
        writer = pypdf.PdfWriter()
        writer.add_blank_page(200, 200)
        with target.open("wb") as handle:
            writer.write(handle)
        with mock.patch.object(pdfmd, "BUNDLE_CLI", "referenced" if outside else None), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            attached, _, _ = pdfmd.source_attachments(document, target, [], [], [], None)
            pdfmd.write_pdf_attachments(target, attached)
        return target

    def edit(self, pdf, steps, during=(), terminal=False):
        """Run --edit with an editor that does ``steps`` (one between two looks at the folder) and a build that does ``during``
        (one for each build) while it runs; (status, what was printed, the source each build got, the delivered bytes)."""
        import argparse
        import contextlib
        import io
        import itertools
        from unittest import mock
        import pdfmd_edit.command as command
        steps, during, sources, delivered, opened = list(steps), list(during), [], [], []

        class Said(io.StringIO):
            def isatty(self):
                return terminal

        def popen(line, **_):
            opened.append(Path(line[-1]))
            return mock.Mock(poll=lambda: None if steps else 0)

        def sleep(_seconds):
            if steps:
                steps.pop(0)(opened[0])

        def build(line, **_):
            document = Path(line[-1])
            sources.append(document.read_text(encoding="utf-8"))
            document.with_suffix(".pdf").write_bytes(pdf.read_bytes())
            if during:
                during.pop(0)(document)
            return subprocess.CompletedProcess(line, 0, stdout="", stderr="")

        real, said = command.deliver_edited_pdf, Said()
        with mock.patch.object(subprocess, "Popen", side_effect=popen), mock.patch.object(subprocess, "run", side_effect=build), \
                mock.patch.object(command.time, "sleep", side_effect=sleep), \
                mock.patch.object(command.time, "monotonic", side_effect=itertools.count(0.0, 10.0)), \
                mock.patch.object(command, "source_lost", return_value=None), \
                mock.patch.object(command, "deliver_edited_pdf", side_effect=lambda made, to: delivered.append(1) or real(made, to)), \
                contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            status = command.edit_pdf_command(argparse.Namespace(editor="editor", path=[pdf]), pdf, [])
        return status, said.getvalue(), sources, len(delivered)

    @staticmethod
    def add(text):
        def step(document):
            with document.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        return step

    @staticmethod
    def stamp(document):
        import pdfmd
        text = document.read_text(encoding="utf-8")
        line = f"Compiled with pdfmd v3.36.83 -- 2026-12-29 10:00:{len(text) % 60:02d}"
        document.write_text(pdfmd.update_build_notes(text, line, "history")[0], encoding="utf-8", newline="\n")

    def test_a_text_saved_while_a_build_runs_is_built_too(self):
        for rest in ([], [lambda document: None] * 3):               # the editor ends at once, or stays open
            with self.subTest(open=len(rest)):
                pdf = self.root / "paper.pdf" if (self.root / "from").exists() else self.pdf()
                status, said, sources, delivered = self.edit(pdf, [self.add("\nFIRST\n"), *rest], [self.add("\nSECOND\n")])
                self.assertEqual((status, delivered), (0, 1), said)
                self.assertEqual(len(sources), 2, said)
                self.assertNotIn("SECOND", sources[0])
                self.assertIn("SECOND", sources[1])

    def test_a_text_saved_during_the_last_question_is_kept(self):
        from unittest import mock
        import pdfmd_edit.command as command
        pdf, seen = self.pdf(), []

        def answer(_question):
            self.add("\nTHIRD\n")(seen[0])
            return "y"
        with mock.patch.object(command.sys, "stdin", mock.Mock(isatty=lambda: True)), mock.patch("builtins.input", side_effect=answer), \
                mock.patch.dict(os.environ, {"PDFMD_NO_PROMPT": ""}):
            status, said, _, delivered = self.edit(pdf, [lambda document: (seen.append(document), self.add("\nFIRST\n")(document))], terminal=True)
        self.assertEqual((status, delivered), (0, 1), said)
        self.assertIn("THIRD", (self.root / "paper.edited" / "doc.md").read_text(encoding="utf-8"))
        self.assertIn("KEPT", said)

    def test_a_stamp_that_every_build_writes_is_no_edit(self):
        pdf = self.pdf()
        wait = [lambda document: None] * 4
        status, said, sources, delivered = self.edit(pdf, [self.add("\nFIRST\n"), *wait], [self.stamp] * 9)
        self.assertEqual((status, len(sources), delivered), (0, 1, 1), said)
        touch = lambda document: os.utime(document, (1, 1))         # noqa: E731
        status, said, sources, delivered = self.edit(pdf, [touch, *wait], [self.stamp] * 9)
        self.assertEqual((status, delivered), (0, 0), said)
        self.assertIn("No change", said)

    def test_a_build_that_changes_the_text_each_time_does_not_run_for_ever(self):
        wait = [lambda document: None] * 20
        status, said, sources, _ = self.edit(self.pdf(), [self.add("\nFIRST\n"), *wait], [self.add("\nmore\n")] * 40)
        self.assertEqual(status, 0, said)
        self.assertLessEqual(len(sources), 4)

    def test_leaving_without_an_edit_changes_nothing_when_the_source_holds_a_file_from_above(self):
        pdf = self.pdf("\\input{../sib/x.tex}\n", {"../sib/x.tex": b"one\n"})
        before = pdf.read_bytes()
        status, said, sources, delivered = self.edit(pdf, [lambda document: os.utime(document, (1, 1)), *[lambda document: None] * 3])
        self.assertEqual((status, delivered), (0, 0), said)
        self.assertIn("No change", said)
        self.assertEqual(pdf.read_bytes(), before)
        self.assertEqual([path.name for path in self.root.iterdir() if ".edited" in path.name], [])

    def sibling(self, document):
        found = [path for path in document.parents[1].rglob("x.tex")]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_an_edit_of_the_file_from_above_goes_into_its_block(self):
        pdf = self.pdf("\\input{../sib/x.tex}\n", {"../sib/x.tex": b"one\n"})
        status, said, sources, delivered = self.edit(pdf, [lambda document: self.sibling(document).write_bytes(b"MY EDIT\n")])
        self.assertEqual((status, delivered), (0, 1), said)
        self.assertIn("MY EDIT", sources[-1])
        self.assertNotIn("one", sources[-1].split("{=pdfmd}")[-1])

    def test_when_block_and_file_were_both_changed_nothing_is_thrown_away(self):
        pdf = self.pdf("\\input{../sib/x.tex}\n", {"../sib/x.tex": b"one\n"})

        def both(document):
            self.sibling(document).write_bytes(b"IN THE FILE\n")
            document.write_text(document.read_text(encoding="utf-8").replace("\none\n", "\nIN THE BLOCK\n"), encoding="utf-8", newline="\n")
        status, said, sources, delivered = self.edit(pdf, [both])
        self.assertEqual((status, delivered), (0, 1), said)
        self.assertIn("IN THE BLOCK", sources[-1])
        kept = self.root / "paper.edited"
        self.assertEqual([path.read_bytes() for path in kept.rglob("x.tex")], [b"IN THE FILE\n"])
        self.assertIn("../sib/x.tex", said)

    def test_the_answer_no_leaves_an_earlier_edited_pdf(self):
        from unittest import mock
        import pdfmd_edit.command as command
        pdf = self.pdf()
        (self.root / "paper.edited.pdf").write_bytes(b"earlier")
        terminal = mock.Mock(isatty=lambda: True)
        with mock.patch.object(command.sys, "stdin", terminal), mock.patch("builtins.input", return_value="n"), \
                mock.patch.dict(os.environ, {"PDFMD_NO_PROMPT": ""}):
            status, said, _, delivered = self.edit(pdf, [self.add("\nFIRST\n")], terminal=True)
        self.assertEqual((status, delivered), (0, 0), said)
        self.assertEqual((self.root / "paper.edited.pdf").read_bytes(), b"earlier")
        self.assertTrue((self.root / "paper.edited-2.pdf").is_file(), said)

    @unittest.skipUnless(sys.platform == "darwin", "Skim is a Mac program")
    def test_the_old_pdf_in_backups_has_its_skim_notes(self):
        import pdfmd  # noqa: F401
        from pdfmd_base.xattr import set_xattr
        from pdfmd_edit.command import deliver_edited_pdf
        from pdfmd_output.keep import skim_attributes
        pdf, made = self.root / "a.pdf", self.root / "b.pdf"
        pdf.write_bytes(b"%PDF-1.4 old")
        made.write_bytes(b"%PDF-1.4 new")
        set_xattr(pdf, "net_sourceforge_skim-app_notes", b"notes")
        backup = deliver_edited_pdf(made, pdf)
        self.assertEqual(skim_attributes(backup), {"net_sourceforge_skim-app_notes": b"notes"})
        self.assertEqual((backup.read_bytes(), pdf.read_bytes()), (b"%PDF-1.4 old", b"%PDF-1.4 new"))

    def test_a_stamp_is_told_from_an_edit(self):
        import random
        import pdfmd
        from pdfmd_edit.command import only_stamped
        rng = random.Random(7)
        own = f"<!-- {'=' * 60}\n     BUILD NOTES\n\n     my own words\n     {'=' * 60} -->"
        ignored = own.replace("my own words", "pdfmd: ignore")
        block = pdfmd.inline_blocks({"../sib/x.tex": b"one\n"})
        parts = ["Text.", "", "", "# Head", own, ignored, "- a\n- b", "```\ncode\n```", "Last"]
        for number in range(1500):
            text = "\n".join(rng.choice(parts) for _ in range(rng.randrange(1, 9))) + "\n" * rng.randrange(4)
            text += block if rng.random() < .3 else ""
            before = text.encode()
            if rng.random() < .3:
                before = b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode()
            now = text
            for turn in range(rng.randrange(1, 4)):
                now = pdfmd.update_build_notes(now, f"Compiled with pdfmd v3.36.83 -- 2026-12-29 10:00:0{turn}", rng.choice(["replace", "history"]))[0]
            self.assertTrue(only_stamped(before, now.encode()), (text, now))
            for old, new in (("Text.", "Text!"), ("my own words", "my words"), ("- a\n- b", "- a\n\n- b"), ("one", "two")):
                if old in now:
                    self.assertFalse(only_stamped(before, now.replace(old, new).encode()), (text, old))

    def drive(self, keys, build=None):
        import pdfmd  # noqa: F401
        import pdfmd_edit
        from pdfmd_edit.command import only_stamped
        if not pdfmd_edit.available():
            self.skipTest("needs prompt_toolkit")
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput
        import threading
        import time
        path = self.root / "doc.md"
        with create_pipe_input() as pipe:
            def typing():
                for key in keys:
                    time.sleep(.3)
                    pipe.send_bytes(key)
            hand = threading.Thread(target=typing)
            hand.start()
            pdfmd_edit.run(path, build=build, input=pipe, output=DummyOutput(), own_change=only_stamped)
            hand.join()
        return path

    def test_the_editor_saves_after_a_build_that_stamped_the_text(self):
        (self.root / "doc.md").write_bytes(b"Body\n")
        builds = []

        def build(path):
            builds.append(path.read_text(encoding="utf-8"))
            self.stamp(path)
            return True, "", None
        path = self.drive([b"A", b"\x02", b"B", b"\x02", b"\x18"], build)
        self.assertEqual(len(builds), 2)
        self.assertIn("ABBody", path.read_text(encoding="utf-8"))

    def test_a_pasted_half_character_is_refused_and_the_editor_goes_on(self):
        (self.root / "doc.md").write_bytes(b"Body\n")
        path = self.drive([b"\xff", b"\x13", b"\x7f", b"\x7f", b"C", b"\x13", b"\x18", b"\x18"])
        self.assertIn(b"C", path.read_bytes())


if __name__ == "__main__":
    unittest.main()
