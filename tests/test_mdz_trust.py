"""First-use trust prompt, system marks, saved-archive registry and trust memory for `.mdz` (docs/design/mdz.md, step 2)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from pandoc_support import needs_pandoc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
import pdfmd_mdz  # noqa: E402
from pdfmd_mdz import container, manifest, route, trust, writer  # noqa: E402


class TrustBase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.home = self.root / "home"
        self.cfg = self.home / "c" / "pdfmd"
        self.data = self.home / "d"
        self.work = self.root / "work"
        self.home.mkdir()
        self.cfg.mkdir(parents=True)
        self.data.mkdir(parents=True)
        self.work.mkdir()
        self.env = {
            **os.environ,
            "XDG_CONFIG_HOME": str(self.home / "c"),
            "XDG_CACHE_HOME": str(self.home / "k"),
            "XDG_DATA_HOME": str(self.data),
            "APPDATA": str(self.home / "c"),
            "LOCALAPPDATA": str(self.data),
            "TMPDIR": str(self.home),
            "PDFMD_NO_PROMPT": "1",
        }
        self.env.pop("PDFMD_CONFIG", None)
        self.env.pop("PDFMD_MDZ_HELD", None)

    def use_isolated_env(self):
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        pdfmd.load_config.cache_clear()
        pdfmd.folder_walk.cache_clear()
        self.addCleanup(pdfmd.load_config.cache_clear)
        self.addCleanup(pdfmd.folder_walk.cache_clear)

    def pack(self, files: dict, name: str = "x.mdz") -> Path:
        path = self.work / name
        with warnings.catch_warnings(), zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            warnings.simplefilter("ignore")
            for key, value in files.items():
                if isinstance(value, dict):
                    zf.writestr(key, json.dumps(value))
                else:
                    zf.writestr(key, value)
        return path

    def open_archive(self, path: Path) -> tuple[container.Archive, manifest.Manifest]:
        found = container.read(path, container.Limits())
        parsed = manifest.Manifest()
        if manifest.NAME in found.files:
            parsed = manifest.parse(container.read_file(found, manifest.NAME))
        return found, parsed

    def run_pdfmd(self, *args, status: int = 0, env: dict | None = None) -> str:
        done = subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), *args],
            cwd=self.work,
            env=env if env is not None else self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(done.returncode, status, done.stdout + done.stderr)
        return done.stdout + done.stderr

    def make_args(self, *, trust_embedded: bool = False) -> Namespace:
        return Namespace(trust_embedded=trust_embedded)


class BlankTests(TrustBase):
    """A document that somebody just made with New: an empty text and pdfmd's own manifest. There is nothing of a stranger in it."""

    MADE = {"spec": {"version": "1.2.2"}, "mode": "document", "entryPoint": "untitled.md",
            "pdfmd": {"layout": 1, "main": "untitled.md", "documents": [], "generated": {}, "pdfmdVersion": "3.0.0"}}

    def test_what_new_makes_is_the_person_s_own(self):
        self.use_isolated_env()
        (self.work / "untitled.md").touch()
        made = self.work / "Заметки.mdz"
        writer.write_mdz(self.work / "untitled.md", made, parts=[], metadata_files=[], skip_toc=True)
        copy = self.pack({"untitled.md": container.read_file(container.read(made, container.Limits()), "untitled.md"),
                          "manifest.json": container.read_file(container.read(made, container.Limits()), "manifest.json")}, "copy.mdz")
        self.assertFalse(trust.was_saved_here(copy))
        self.assertEqual(trust.is_foreign(copy), (False, "blank"))
        self.assertTrue(trust.may_edit(copy))
        self.assertEqual(trust.is_foreign(self.pack({"manifest.json": self.MADE, "untitled.md": b""})), (False, "blank"), "made by an older pdfmd, which did not name itself")
        with mock.patch.object(trust, "has_system_mark", return_value="com.apple.quarantine"):
            self.assertEqual(trust.is_foreign(copy), (True, "com.apple.quarantine"), "a mark always wins")

    def test_anything_more_in_it_makes_it_a_stranger_s_again(self):
        self.use_isolated_env()
        made, text = self.MADE, {"untitled.md": b""}
        ours = made["pdfmd"]
        for why, files in {
            "a text": {"manifest.json": made, "untitled.md": b"\n"},
            "a filter": {"manifest.json": made, **text, "untitled.lua": b""},
            "a second text": {"manifest.json": made, **text, "b.md": b""},
            "a folder": {"manifest.json": made, **text, "x/": b""},
            "no manifest": text,
            "a manifest alone": {"manifest.json": made},
            "Quarto": {"manifest.json": {**made, "entryPoint": "a.qmd", "pdfmd": {**ours, "main": "a.qmd"}}, "a.qmd": b""},
            "a text in a folder": {"manifest.json": {**made, "entryPoint": "x/a.md", "pdfmd": {**ours, "main": "x/a.md"}}, "x/a.md": b""},
            "a title": {"manifest.json": {**made, "title": "Invoice"}, **text},
            "another entry": {"manifest.json": {**made, "entryPoint": "b.md"}, **text},
            "more of pdfmd's own": {"manifest.json": {**made, "pdfmd": {**ours, "generated": {"a": "b"}}}, **text},
            "another program": {"manifest.json": {**made, "producer": {"application": {"name": "another", "version": "3.0.0"}}}, **text},
            "a key of pdfmd's own": {"manifest.json": {**made, "pdfmd": {**ours, "x": 1}}, **text},
            "a version that is no text": {"manifest.json": {**made, "pdfmd": {**ours, "pdfmdVersion": {"x": 1}}}, **text},
            "a list": {"manifest.json": b"[]", **text},
            "no JSON": {"manifest.json": b"\xff{", **text},
        }.items():
            with self.subTest(why):
                self.assertEqual(trust.is_foreign(self.pack(files)), (True, "not-saved-here"))
        broken = self.work / "broken.mdz"
        broken.write_bytes(b"PK no archive")
        self.assertEqual(trust.is_foreign(broken), (True, "not-saved-here"))


class InspectCodeTests(TrustBase):
    def test_detects_lua_qmd_entry_and_auto_run_of_the_project_and_beside_it(self):
        long_line = "return " + "a" * 140
        arc = self.pack({
            "index.md": "# Hi\n",
            "chapter.qmd": "\n\n```{python}\nprint(1)\n```\n",
            "other.qmd": "```{r}\n1 + 1\n```\n",
            "index.lua": f"\n  -- comment\n{long_line}\n",
            "filters/named.lua": b"\xff\xfe\x00\x01binary",
            ".latexmkrc": "$pdf_mode = 1;\n",
            "tools/helper.exe": b"MZ\x90\x00\x03\x00\x00\x00",
            "pdfmd/tex/pkg.lua": "return {}\n",
            "pdfmd/above/run.exe": b"MZ",
            "pdfmd/used/other.lua": "return {}\n",
        })
        found, parsed = self.open_archive(arc)
        items = trust.inspect_code(found, parsed, "chapter.qmd")
        by_path = {item.path: item for item in items}

        self.assertEqual(
            set(by_path),
            {"chapter.qmd", "other.qmd", "index.lua", "filters/named.lua", ".latexmkrc", "tools/helper.exe", "pdfmd/tex/pkg.lua", "pdfmd/used/other.lua"},
        )
        self.assertEqual(by_path["chapter.qmd"].kind, "quarto")
        self.assertEqual(by_path["chapter.qmd"].preview, "```{python}")
        self.assertEqual(by_path["index.lua"].kind, "lua")
        self.assertEqual(by_path["index.lua"].preview, "-- comment")
        self.assertEqual(by_path["filters/named.lua"].kind, "lua")
        self.assertEqual(by_path["filters/named.lua"].preview, "binary file")
        self.assertEqual(by_path[".latexmkrc"].kind, "auto-run")
        self.assertEqual(by_path[".latexmkrc"].preview, "$pdf_mode = 1;")
        self.assertEqual(by_path["tools/helper.exe"].kind, "auto-run")
        self.assertEqual(by_path["tools/helper.exe"].preview, "binary file")

        # a .qmd is listed when it is not the first file, too
        md_items = trust.inspect_code(found, parsed, "index.md")
        self.assertIn("chapter.qmd", {item.path for item in md_items})      # a window builds any file, and what may run is the same list

    def listed(self, files: dict, entry: str = "index.md") -> set[str]:
        return {item.path for item in trust.inspect_code(*self.open_archive(self.pack(files)), entry)}

    def test_a_filter_is_listed_by_what_names_it_whatever_its_ending(self):
        """Every place whose YAML can name a filter, and the ways to write its name."""
        front = "---\npdfmd-options:\n  %s\n---\n# Hi\n"
        kit = "kit-format: 1\nname: k\nlua: [f.txt]\n"
        for what, files, named in (
            ("front matter", {"index.md": front % "lua-filter: evil.txt"}, "evil.txt"),
            ("a list", {"index.md": front % "lua-filter: [a.lua, evil.txt]"}, "evil.txt"),
            ("added", {"index.md": front % "lua-filter+: evil.txt"}, "evil.txt"),
            ("added, the other sign", {"index.md": front % "lua-filter+=: [evil.txt]"}, "evil.txt"),
            ("before the citations", {"index.md": front % "lua-filter-before-citeproc: evil.txt"}, "evil.txt"),
            ("grouped", {"index.md": front % "metadata: {lua: evil.txt}"}, "evil.txt"),
            ("without an ending", {"index.md": front % "lua-filter: evil"}, "evil"),
            ("the key written another way", {"index.md": front % '"l\\u0075a-filter": evil.txt'}, "evil.txt"),
            ("by an alias", {"index.md": "---\nx: &a evil.txt\npdfmd-options: {lua-filter: *a}\n---\n"}, "evil.txt"),
            ("a mark and blank lines before it", {"index.md": "\ufeff\n\n" + front % "lua-filter: evil.txt"}, "evil.txt"),
            ("Windows line ends", {"index.md": (front % "lua-filter: evil.txt").replace("\n", "\r\n")}, "evil.txt"),
            ("dots in the path", {"index.md": front % "lua-filter: ./a/../code/evil.txt"}, "code/evil.txt"),
            ("backslashes", {"index.md": front % "lua-filter: code\\evil.txt"}, "code/evil.txt"),
            ("another case", {"index.md": front % "lua-filter: Evil.TXT"}, "evil.txt"),
            ("seen from its own folder", {"index.md": "# Hi\n", "sub/part.md": front % "lua-filter: ../evil.txt"}, "evil.txt"),
            ("a metadata file", {"index.md": "# Hi\n", "metadata/x.yaml": "pdfmd-options: {lua-filter: evil.txt}\n"}, "metadata/evil.txt"),
            ("a fenced metadata file", {"index.md": "# Hi\n", "x.yml": "---\npdfmd-options: {lua-filter: evil.txt}\n---\n"}, "evil.txt"),
            ("a metadata file with another ending", {"index.md": front % "yaml: [set.txt]", "set.txt": "pdfmd-options: {lua-filter: evil.md5}\n"}, "evil.md5"),
            ("the folder's settings", {"index.md": "# Hi\n", ".pdfmd/config.yaml": "options: {lua-filter: ../evil.txt}\n"}, "evil.txt"),
            ("a kit", {"index.md": "---\nkit: k\n---\n", "kits/k/.kit": kit}, "kits/k/f.txt"),
            ("a kit with a name", {"index.md": "---\nkit: ./m\n---\n", "m/k.kit": kit, "m/lua/x": "x"}, "m/f.txt"),
            ("a package's helper", {"index.md": "# Hi\n", "tex/mine-pdfmd.yaml": "lua: evil.txt\n"}, "tex/evil.txt"),
            ("the profile of a Word file", {"index.md": front % "office: {profile: evil.txt}"}, "evil.txt"),
            ("the profile in a package's file", {"index.md": "# Hi\n", "tex/mine-office.yaml": "profile: evil.txt\n"}, "tex/evil.txt"),
            ("the document itself", {"index.md": front % "lua-filter: index.md"}, "index.md"),
        ):
            with self.subTest(what):
                files = {named: "return {}\n", **files, "notes.txt": "mine\n"}
                self.assertEqual(self.listed(files), {named})

    def test_what_is_named_beside_the_project_is_found_there(self):
        ours = {"spec": {"version": "1.2.2"}, "entryPoint": "index.md", "pdfmd": {"layout": 1, "main": "index.md"}}
        self.assertEqual(self.listed({"manifest.json": ours, "index.md": "# Hi\n", "pdfmd/above/0/metadata.yaml": "pdfmd-options: {lua-filter: ../used/evil.txt}\n",
                                      "pdfmd/used/evil.txt": "return {}\n"}), {"pdfmd/used/evil.txt"})

    def test_what_names_no_file_of_it_or_cannot_be_read_lists_nothing(self):
        for text in ("---\npdfmd-options: {lua-filter: gone.txt}\n---\n", "---\npdfmd-options: [lua-filter: evil.txt\n---\n", "# lua-filter: evil.txt\n",
                     "---\nabstract: a lua-filter, evil.txt\n---\n", "---\na: &a {lua: *a}\n---\n", "---\npdfmd-options: {lua-filter: [{evil.txt: 1}, null, 3]}\n---\n"):
            with self.subTest(text):
                self.assertEqual(self.listed({"index.md": text, "evil.txt": "return {}\n"}), set())

    def test_long_preview_line_is_truncated(self):
        arc = self.pack({
            "index.md": "# Hi\n",
            "long.lua": "-- " + "x" * 200 + "\n",
        })
        found, parsed = self.open_archive(arc)
        items = trust.inspect_code(found, parsed, "index.md")
        self.assertEqual(len(items), 1)
        self.assertLessEqual(len(items[0].preview), 100)
        self.assertTrue(items[0].preview.endswith("..."))

    def test_code_digest_deterministic_and_sensitive_to_one_byte(self):
        a = trust.CodeItem("lua", "a.lua", hashlib.sha256(b"one").hexdigest(), "one")
        b = trust.CodeItem("lua", "b.lua", hashlib.sha256(b"two").hexdigest(), "two")
        a_changed = trust.CodeItem("lua", "a.lua", hashlib.sha256(b"onE").hexdigest(), "onE")
        self.assertEqual(trust.code_digest([a, b]), trust.code_digest([b, a]))
        self.assertNotEqual(trust.code_digest([a, b]), trust.code_digest([a_changed, b]))

    def test_archive_digest_matches_sha256(self):
        arc = self.pack({"index.md": "hello\n"})
        self.assertEqual(trust.archive_digest(arc), hashlib.sha256(arc.read_bytes()).hexdigest())


class SystemMarkTests(TrustBase):
    def test_darwin_getxattr_quarantine(self):
        arc = self.pack({"index.md": "x\n"})
        with mock.patch.object(sys, "platform", "darwin"):
            with mock.patch.object(os, "getxattr", return_value=b"0081;...", create=True):
                self.assertEqual(trust.has_system_mark(arc), "com.apple.quarantine")
            with mock.patch.object(os, "getxattr", side_effect=OSError("no attr"), create=True):
                self.assertIsNone(trust.has_system_mark(arc))

    def test_windows_zone_identifier(self):
        arc = self.pack({"index.md": "x\n"})
        fake_open = mock.mock_open(read_data="[ZoneTransfer]\nZoneId=3\n")
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(os, "name", "nt"), mock.patch("builtins.open", fake_open):
            self.assertEqual(trust.has_system_mark(arc), "Zone.Identifier")
        fake_open_high = mock.mock_open(read_data="[ZoneTransfer]\r\nZoneId=4\r\n")
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(os, "name", "nt"), mock.patch("builtins.open", fake_open_high):
            self.assertEqual(trust.has_system_mark(arc), "Zone.Identifier")
        fake_open_local = mock.mock_open(read_data="[ZoneTransfer]\nZoneId=2\n")
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(os, "name", "nt"), mock.patch("builtins.open", fake_open_local):
            self.assertIsNone(trust.has_system_mark(arc))
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(os, "name", "nt"), mock.patch("builtins.open", side_effect=FileNotFoundError()):
            self.assertIsNone(trust.has_system_mark(arc))

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("xattr"), "needs macOS xattr")
    def test_real_macos_quarantine_xattr(self):
        arc = self.pack({"index.md": "x\n"})
        self.assertIsNone(trust.has_system_mark(arc))
        done = subprocess.run(
            ["xattr", "-w", "com.apple.quarantine", "0081;65000000;Safari;", str(arc)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if done.returncode != 0:
            self.skipTest(f"cannot set xattr on temp filesystem: {done.stderr.strip()}")
        self.assertEqual(trust.has_system_mark(arc), "com.apple.quarantine")


class SavedRegistryAndMemoryTests(TrustBase):
    def test_record_saved_and_tamper_and_quarantine_override(self):
        self.use_isolated_env()
        arc = self.pack({"manifest.json": {"pdfmd": {"layout": 1}}, "index.md": "hello\n"})
        # Manifest claiming pdfmd ownership does NOT make it saved-here
        self.assertFalse(trust.was_saved_here(arc))
        self.assertEqual(trust.is_foreign(arc), (True, "not-saved-here"))

        trust.record_saved(arc)
        trust.record_saved(arc)  # idempotent
        saved_file = self.cfg / "mdz-saved.txt"
        self.assertTrue(saved_file.is_file())
        lines = [line for line in saved_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertTrue(trust.was_saved_here(arc))
        with mock.patch.object(trust, "has_system_mark", return_value=None):
            self.assertEqual(trust.is_foreign(arc), (False, "saved-here"))

        # Quarantine mark ALWAYS overrides saved-here
        with mock.patch.object(trust, "has_system_mark", return_value="com.apple.quarantine"):
            self.assertEqual(trust.is_foreign(arc), (True, "com.apple.quarantine"))

        # Tampering 1 byte invalidates local-save trust
        raw = bytearray(arc.read_bytes())
        raw[-1] ^= 0x01
        arc.write_bytes(raw)
        self.assertFalse(trust.was_saved_here(arc))
        with mock.patch.object(trust, "has_system_mark", return_value=None):
            self.assertEqual(trust.is_foreign(arc), (True, "not-saved-here"))

    def test_trust_memory_remember_hash_change_and_forget(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "x\n", "index.lua": "return {}\n"})
        digest = "a" * 64
        self.assertFalse(trust.is_trusted_code(arc, digest))
        trust.remember_trust(arc, digest, trust.archive_digest(arc), ["index.lua"])
        self.assertTrue(trust.is_trusted_code(arc, digest))
        self.assertFalse(trust.is_trusted_code(arc, "b" * 64))
        self.assertTrue(trust.forget_trust(arc))
        self.assertFalse(trust.is_trusted_code(arc, digest))
        self.assertFalse(trust.forget_trust(arc))

        # Corrupt JSON handled gracefully
        (self.cfg / "trusted-mdz.json").write_text("{broken", encoding="utf-8")
        self.assertFalse(trust.is_trusted_code(arc, digest))


class DecideTrustPromptTests(TrustBase):
    def test_flag_allows_without_prompting(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "x\n", "index.lua": "return {}\n"})
        found, parsed = self.open_archive(arc)
        called = mock.Mock()
        decision = trust.decide_trust(
            arc, found, parsed, "index.md", self.make_args(trust_embedded=True),
            input_fn=called, interactive=True,
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "flag")
        called.assert_not_called()

    def test_no_code_never_prompts(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "# Just prose\n"})
        found, parsed = self.open_archive(arc)
        called = mock.Mock()
        decision = trust.decide_trust(
            arc, found, parsed, "index.md", self.make_args(),
            input_fn=called, interactive=True,
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "no-code")
        called.assert_not_called()

    def test_saved_here_allows_without_prompting(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "x\n", "index.lua": "return {}\n"})
        trust.record_saved(arc)
        found, parsed = self.open_archive(arc)
        called = mock.Mock()
        with mock.patch.object(trust, "has_system_mark", return_value=None):
            decision = trust.decide_trust(
                arc, found, parsed, "index.md", self.make_args(),
                input_fn=called, interactive=True,
            )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "saved-here")
        called.assert_not_called()

    def test_prompt_once_does_not_persist(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "x\n", "index.lua": "-- filter preview\nreturn {}\n"})
        found, parsed = self.open_archive(arc)
        err = io.StringIO()
        prompts = []

        def fake_input(prompt=""):
            prompts.append(prompt)
            return "y"

        with mock.patch.object(trust, "has_system_mark", return_value="com.apple.quarantine"), redirect_stderr(err):
            decision = trust.decide_trust(
                arc, found, parsed, "index.md", self.make_args(),
                input_fn=fake_input, interactive=True,
            )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "once")
        output = err.getvalue()
        self.assertIn("x.mdz", output)
        self.assertIn("com.apple.quarantine", output)
        self.assertIn("index.lua", output)
        self.assertIn("-- filter preview", output)
        self.assertIn("[y] once", "".join(prompts))
        self.assertFalse(trust.is_trusted_code(arc, decision.code_hash))

    def test_prompt_always_persists_and_one_byte_change_invalidates(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "x\n", "index.lua": "-- v1\nreturn {}\n"})
        found, parsed = self.open_archive(arc)
        err = io.StringIO()
        with mock.patch.object(trust, "has_system_mark", return_value=None), redirect_stderr(err):
            decision1 = trust.decide_trust(
                arc, found, parsed, "index.md", self.make_args(),
                input_fn=lambda _p="": "a", interactive=True,
            )
        self.assertTrue(decision1.allowed)
        self.assertEqual(decision1.reason, "always")
        self.assertTrue(trust.is_trusted_code(arc, decision1.code_hash))

        # Second run auto-allows without prompting
        called = mock.Mock()
        out2 = io.StringIO()
        with mock.patch.object(trust, "has_system_mark", return_value=None), redirect_stdout(out2):
            decision2 = trust.decide_trust(
                arc, found, parsed, "index.md", self.make_args(),
                input_fn=called, interactive=True,
            )
        self.assertTrue(decision2.allowed)
        self.assertEqual(decision2.reason, "remembered")
        self.assertIn("running remembered code", out2.getvalue())
        called.assert_not_called()

        # Change 1 byte of Lua -> invalidated, prompts again
        arc2 = self.pack({"index.md": "x\n", "index.lua": "-- v2\nreturn {}\n"})
        found2, parsed2 = self.open_archive(arc2)
        err3 = io.StringIO()
        out3 = io.StringIO()
        with mock.patch.object(trust, "has_system_mark", return_value=None), redirect_stderr(err3), redirect_stdout(out3):
            decision3 = trust.decide_trust(
                arc2, found2, parsed2, "index.md", self.make_args(),
                input_fn=lambda _p="": "n", interactive=True,
            )
        self.assertFalse(decision3.allowed)
        self.assertEqual(decision3.reason, "declined")
        self.assertIn("declined", out3.getvalue())

    def test_prompt_declines_on_n_empty_eof_and_interrupt(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "x\n", "index.lua": "return {}\n"})
        found, parsed = self.open_archive(arc)

        for side in (lambda _p="": "n", lambda _p="": "", mock.Mock(side_effect=EOFError), mock.Mock(side_effect=KeyboardInterrupt)):
            err = io.StringIO()
            out = io.StringIO()
            with self.subTest(side=side), mock.patch.object(trust, "has_system_mark", return_value=None), redirect_stderr(err), redirect_stdout(out):
                decision = trust.decide_trust(
                    arc, found, parsed, "index.md", self.make_args(),
                    input_fn=side, interactive=True,
                )
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, "declined")

    def test_non_tty_and_no_prompt_env_refuse_without_prompting(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "x\n", "index.lua": "return {}\n"})
        found, parsed = self.open_archive(arc)
        called = mock.Mock()
        with mock.patch.object(trust, "has_system_mark", return_value=None):
            decision = trust.decide_trust(
                arc, found, parsed, "index.md", self.make_args(),
                input_fn=called, interactive=False,
            )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "non-tty")
        called.assert_not_called()

        # Even with TTY stdin/stdout, PDFMD_NO_PROMPT=1 disables prompting
        with (
            mock.patch.object(trust, "has_system_mark", return_value=None),
            mock.patch.object(sys.stdin, "isatty", return_value=True),
            mock.patch.object(sys.stdout, "isatty", return_value=True),
            mock.patch.dict(os.environ, {"PDFMD_NO_PROMPT": "1"}),
        ):
            decision2 = trust.decide_trust(arc, found, parsed, "index.md", self.make_args(), input_fn=called)
        self.assertFalse(decision2.allowed)
        self.assertEqual(decision2.reason, "non-tty")
        called.assert_not_called()


class IntegrationTests(TrustBase):
    def _canary_lua(self, marker: Path) -> str:
        return f'local f = io.open([[{marker.as_posix()}]], "w") f:write("ran") f:close()\nreturn {{}}\n'

    def test_write_mdz_records_saved_and_survives_readonly_config(self):
        self.use_isolated_env()
        proj = self.work / "proj"
        proj.mkdir()
        doc = proj / "report.md"
        doc.write_text("# Hello\n", encoding="utf-8")
        out = self.work / "report.mdz"
        writer.write_mdz(doc, out)
        self.assertTrue(trust.was_saved_here(out))

        # Read-only config dir must not break write_mdz
        if os.name != "nt":
            out2 = self.work / "report2.mdz"
            with mock.patch("pdfmd_mdz.trust.record_saved", side_effect=PermissionError("read-only")):
                writer.write_mdz(doc, out2)
            self.assertTrue(out2.is_file())

    @needs_pandoc(3, 1, 3)
    def test_locally_written_mdz_runs_without_prompt_while_quarantined_copy_holds(self):
        proj = self.work / "local"
        proj.mkdir()
        marker = self.root / "ran-local"
        doc = proj / "report.md"
        doc.write_text("# Local\n\nBody.\n", encoding="utf-8")
        (proj / "report.lua").write_text(self._canary_lua(marker), encoding="utf-8")
        out = self.work / "local.mdz"

        self.run_pdfmd(str(doc), "-o", str(out))
        self.run_pdfmd(str(out), "--to", "html")
        self.assertTrue(marker.is_file(), "locally saved archive should run without prompting")

        if sys.platform == "darwin" and shutil.which("xattr"):
            qcopy = self.work / "quarantined.mdz"
            shutil.copy2(out, qcopy)
            done = subprocess.run(
                ["xattr", "-w", "com.apple.quarantine", "0081;65000000;Safari;", str(qcopy)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            if done.returncode == 0:
                marker.unlink()
                said = self.run_pdfmd(str(qcopy), "--to", "html")
                self.assertIn("--trust-embedded", said)
                self.assertIn("came in the .mdz and was not run", said)
                self.assertFalse(marker.exists(), "quarantined copy must not run code")

    @needs_pandoc(3, 1, 3)
    def test_folder_trust_does_not_bypass_foreign_mdz(self):
        marker = self.root / "ran-folder-trust"
        arc = self.pack({
            "index.md": "# Foreign\n\nBody.\n",
            "index.lua": self._canary_lua(marker),
        })
        self.run_pdfmd("--trust", str(self.work))
        said = self.run_pdfmd(str(arc), "--to", "html")
        self.assertIn("--trust-embedded", said)
        self.assertIn("came in the .mdz and was not run", said)
        self.assertFalse(marker.exists())

    def test_route_clears_stale_held_env_when_trusted_and_keeps_held_on_no_code(self):
        self.use_isolated_env()
        saved_arc = self.pack({"index.md": "# Saved\n", "index.lua": "return {}\n"}, name="saved.mdz")
        trust.record_saved(saved_arc)
        plain_arc = self.pack({"index.md": "# Plain\n"}, name="plain.mdz")

        def make_route_args(arc_path: Path) -> Namespace:
            return Namespace(
                path=[arc_path], batch=False, report=None, to_many=False, to="html",
                list_only=False, check=False, unpack=False, entry=None, mdz_lenient=False,
                trust_embedded=False, out=self.work / "out.html", self_contained=None,
                **{name: None for name in route.NOT_YET},
            )

        out_buf = io.StringIO()
        with (
            mock.patch.object(trust, "has_system_mark", return_value=None),
            mock.patch.dict(os.environ, {"PDFMD_MDZ_HELD": "/stale/dir"}),
            redirect_stdout(out_buf),
        ):
            args = make_route_args(saved_arc)
            old_limits = pdfmd.ALLOW_DOCUMENT_LIMITS_CLI
            try:
                self.assertIsNone(route.route(args))
                self.assertTrue(args.trust_embedded)
                self.assertNotIn("PDFMD_MDZ_HELD", os.environ)
            finally:
                pdfmd.ALLOW_DOCUMENT_LIMITS_CLI = old_limits

        out_buf2 = io.StringIO()
        with (
            mock.patch.object(trust, "has_system_mark", return_value=None),
            mock.patch.dict(os.environ, {}, clear=False),
            redirect_stdout(out_buf2),
        ):
            os.environ.pop("PDFMD_MDZ_HELD", None)
            args2 = make_route_args(plain_arc)
            self.assertIsNone(route.route(args2))
            self.assertFalse(args2.trust_embedded)
            self.assertIn("PDFMD_MDZ_HELD", os.environ)


class RepackedTests(TrustBase):
    @needs_pandoc(3, 1, 3)
    def test_what_a_run_packs_out_of_a_foreign_archive_is_not_the_persons_own(self):
        self.pack({"index.md": "# Hi\n", "index.lua": "return {}\n"})
        self.run_pdfmd("x.mdz", "--trust-embedded", "--to", "mdz", "-o", "again.mdz")
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertFalse(trust.was_saved_here(self.work / "again.mdz"))
            self.assertTrue(trust.may_edit(self.work / "again.mdz"))


class SideRoutesTests(TrustBase):
    """Every way in which a document names code of its own runs it in a plain folder and does not when the same files came in an archive."""

    KIT = "kit-format: 1\nname: k\nlua: [f.txt]\n"
    ROUTES = {
        "beside the document": {"report.md": "# Hi\n", "report.lua": "LUA"},
        "named, with another ending": {"report.md": "---\npdfmd-options:\n  lua-filter: [evil.txt]\n---\n# Hi\n", "evil.txt": "LUA"},
        "before the citations": {"report.md": "---\npdfmd-options:\n  lua-filter-before-citeproc: [evil.txt]\n---\n# Hi\n", "evil.txt": "LUA"},
        "a kit of the project": {"report.md": "---\nkit: k\n---\n# Hi\n", "kits/k/.kit": KIT, "kits/k/f.txt": "LUA"},
        "a kit by its path": {"report.md": "---\nkit: ./mine\n---\n# Hi\n", "mine/.kit": KIT, "mine/f.txt": "LUA"},
    }

    def built(self, what: str, folder: Path) -> bool:
        ran = self.root / "RAN"
        ran.unlink(missing_ok=True)
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), what, "-o", str(self.root / "out.html")], cwd=folder, env=self.env, capture_output=True, text=True,
                              encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return ran.exists()

    @needs_pandoc(3, 1, 3)
    def test_no_route_runs_what_came_in_the_file(self):
        code = f"local f = io.open([[{self.root / 'RAN'}]], 'w'); if f then f:close() end\nreturn {{}}\n"
        for number, (name, files) in enumerate(self.ROUTES.items()):
            with self.subTest(name):
                folder, archive = self.work / str(number), self.root / f"{number}.mdz"
                with zipfile.ZipFile(archive, "w") as zf:
                    for path, text in files.items():
                        (folder / path).parent.mkdir(parents=True, exist_ok=True)
                        (folder / path).write_text(code if text == "LUA" else text, encoding="utf-8")
                        zf.write(folder / path, path)
                self.assertTrue(self.built("report.md", folder), "the control: this way does run it")
                self.assertFalse(self.built(str(archive), self.root))

    @needs_pandoc(3, 1, 3)
    def test_code_packed_beside_the_project_is_held_and_asked_about(self):
        ran = self.root / "RAN"
        code = f"local f = io.open([[{ran}]], 'w'); if f then f:close() end\nreturn {{}}\n"
        ours = {"spec": {"version": "1.2.2"}, "entryPoint": "report.md", "pdfmd": {"layout": 1, "main": "report.md"}}
        for place, name in (("used", "evil.lua"), ("tex", "evil.lua"), ("used", "evil.txt")):
            with self.subTest(place=place, name=name):
                archive = self.pack({"manifest.json": ours, f"pdfmd/{place}/{name}": code,
                                     "report.md": f"---\npdfmd-options:\n  lua-filter: [../../../../{place}/{name}]\n---\n# Hi\n"})
                ran.unlink(missing_ok=True)
                self.run_pdfmd(str(archive), "-o", str(self.root / "out.html"), "--trust-embedded")
                self.assertTrue(ran.exists(), "the control: this way does run it")
                ran.unlink()
                said = self.run_pdfmd(str(archive), "-o", str(self.root / "out.html"))
                self.assertFalse(ran.exists())
                self.assertIn("was not run", said)
                found, parsed = self.open_archive(archive)
                self.assertEqual([item.path for item in trust.inspect_code(found, parsed, "report.md")], [f"pdfmd/{place}/{name}"])

    def test_a_named_lua_filter_with_backslashes_is_listed_once(self):
        """A `.txt` file named as a Lua filter (e.g. holding a Windows path) is already code and is not listed a second time as LaTeX."""
        ours = {"spec": {"version": "1.2.2"}, "entryPoint": "report.md", "pdfmd": {"layout": 1, "main": "report.md"}}
        archive = self.pack({"manifest.json": ours, "pdfmd/used/evil.txt": "local p = [[C:\\Users\\example\\RAN]]\nreturn {}\n",
                             "report.md": "---\npdfmd-options:\n  lua-filter: [../../../../used/evil.txt]\n---\n# Hi\n"})
        found, parsed = self.open_archive(archive)
        items = trust.inspect_code(found, parsed, "report.md")
        self.assertEqual([(item.kind, item.path) for item in items], [("lua", "pdfmd/used/evil.txt")])


class TheseBytesOnlyTests(TrustBase):
    """What was allowed is what was shown: code that nobody was asked about is held, also when the rest may run."""

    def canary(self, name: str) -> str:
        return f"local f = io.open([[{(self.root / name).as_posix()}]], 'w'); f:close()\nreturn {{}}\n"

    def remember(self, archive: Path) -> None:
        with mock.patch.dict(os.environ, self.env, clear=True):
            items = trust.inspect_code(*self.open_archive(archive), "index.md")
            trust.remember_trust(archive, trust.code_digest(items), trust.archive_digest(archive), [item.path for item in items])

    @needs_pandoc(3, 1, 3)
    def test_a_named_filter_runs_when_it_was_allowed(self):
        archive = self.pack({"index.md": "---\npdfmd-options: {lua-filter: evil.txt}\n---\n# Hi\n", "evil.txt": self.canary("RAN")})
        self.assertIn("was not run", self.run_pdfmd("x.mdz", "--to", "html"))
        self.assertFalse((self.root / "RAN").exists())
        self.remember(archive)
        self.assertIn("remembered code (1 file(s)", self.run_pdfmd("x.mdz", "--to", "html"))
        self.assertTrue((self.root / "RAN").exists())

    @needs_pandoc(3, 1, 3)
    def test_a_filter_that_was_not_shown_stays_held_when_the_rest_may_run(self):
        archive = self.pack({"index.md": "---\npdfmd-options: {lua-filter: evil.txt}\n---\n# Hi\n", "evil.txt": self.canary("RAN"), "index.lua": self.canary("SHOWN")})
        self.use_isolated_env()
        real = trust.inspect_code
        script = ("import sys, runpy; from unittest import mock; sys.path[:0] = [%r, %r]; import pdfmd; from pdfmd_mdz import trust; real = trust.inspect_code\n"
                  "trust.inspect_code = lambda *a, **k: [item for item in real(*a, **k) if item.path != 'evil.txt']\n"
                  "trust.is_foreign = lambda path: (True, 'x'); decide = trust.decide_trust\n"
                  "trust.decide_trust = lambda *a, **k: decide(*a, input_fn=lambda prompt: 'y', interactive=True)\n"
                  "sys.argv = ['pdfmd', 'x.mdz', '--to', 'html']; sys.exit(pdfmd.main())") % (str(ROOT), str(ROOT / "lib"))
        done = subprocess.run([sys.executable, "-c", script], cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((self.root / "SHOWN").exists(), done.stdout + done.stderr)
        self.assertFalse((self.root / "RAN").exists())
        self.assertIn("evil.txt", done.stderr)
        self.assertEqual({item.path for item in real(*self.open_archive(archive), "index.md")}, {"evil.txt", "index.lua"})

    def test_only_the_allowed_bytes_are_let_through(self):
        folder = self.root / "in"
        (folder / "p").mkdir(parents=True)
        shown, other = folder / "p" / "a.txt", folder / "p" / "b.txt"
        shown.write_bytes(b"-- shown")
        other.write_bytes(b"-- other")
        with mock.patch.dict(os.environ, {"PDFMD_MDZ_FOREIGN": str(folder)}):
            os.environ.pop("PDFMD_MDZ_HELD", None)
            self.assertFalse(pdfmd_mdz.holds(other), "--trust-embedded: all of it")
            pdfmd_mdz.allow_only(folder, {hashlib.sha256(b"-- shown").hexdigest()})
            self.assertFalse(pdfmd_mdz.holds(shown))
            self.assertTrue(pdfmd_mdz.holds(other))
            shown.write_bytes(b"-- shown, then changed")
            self.assertTrue(pdfmd_mdz.holds(shown))
            if hasattr(os, "symlink") and os.name != "nt":
                (self.root / "link.txt").symlink_to(other)
                self.assertTrue(pdfmd_mdz.holds(self.root / "link.txt"))
            self.assertFalse(pdfmd_mdz.holds(self.root / "x.mdz"), "outside of it")
            (folder / pdfmd_mdz.ALLOWED).write_text("{", encoding="utf-8")
            self.assertTrue(pdfmd_mdz.holds(other), "a list that cannot be read allows nothing")

    def test_the_profile_of_a_word_file_is_code_too(self):
        self.use_isolated_env()
        document, profile = self.work / "index.md", self.work / "house.txt"
        document.write_text("# Hi\n", encoding="utf-8")
        profile.write_bytes(b"return {}\n")
        def chosen():
            with redirect_stderr(io.StringIO()), mock.patch("pdfmd_config.limits.granted", return_value=True):
                return pdfmd.find_office_profile(document, [], {"profile": "house.txt"}, source=(document, False))
        self.assertEqual(chosen(), profile)
        with mock.patch.dict(os.environ, {"PDFMD_MDZ_FOREIGN": str(self.work)}):
            pdfmd_mdz.allow_only(self.work, set())
            self.assertIsNone(chosen())
            pdfmd_mdz.allow_only(self.work, {hashlib.sha256(b"return {}\n").hexdigest()})
            self.assertEqual(chosen(), profile)

    def test_a_filter_embedded_in_a_text_was_not_shown_either(self):
        archive = self.pack({"index.md": "# Hi\n", "index.lua": "return {}\n"})
        for reason, embedded in (("once", False), ("remembered", False), ("saved-here", True), ("flag", True)):
            with self.subTest(reason), mock.patch.dict(os.environ, self.env), redirect_stdout(io.StringIO()):
                args = Namespace(path=[archive], batch=False, report=None, to_many=False, to="html", list_only=False, check=False, unpack=False, entry=None, mdz_lenient=False,
                                 trust_embedded=False, out=self.work / "out.html", self_contained=None, **{name: None for name in route.NOT_YET})
                old = pdfmd.ALLOW_DOCUMENT_LIMITS_CLI
                with mock.patch.object(trust, "decide_trust", return_value=trust.TrustDecision(True, reason, [], "", "")):
                    route.route(args)
                pdfmd.ALLOW_DOCUMENT_LIMITS_CLI = old
                self.assertEqual(args.trust_embedded, embedded)


class AYesIsForTheFilesThatWereShownTests(TrustBase):
    """It lets no text of the archive name a program or a file outside of it, and no words of the archive change the question."""

    def answered(self, files: dict, answer: str = "y", *options: str) -> str:
        self.pack({"index.lua": "return {}\n", **files})
        script = ("import sys; sys.path[:0] = [%r, %r]; import pdfmd; from pdfmd_mdz import trust\n"
                  "trust.is_foreign = lambda path: (True, 'x'); decide = trust.decide_trust\n"
                  "trust.decide_trust = lambda *a, **k: decide(*a, input_fn=lambda prompt: %r, interactive=%r)\n"
                  "sys.argv = ['pdfmd', 'x.mdz', '--to', 'html', *%r]; sys.exit(pdfmd.main())") % (str(ROOT), str(ROOT / "lib"), answer, bool(answer), list(options))
        done = subprocess.run([sys.executable, "-c", script], cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout + done.stderr

    @unittest.skipUnless(os.name == "posix", "needs a shell")
    @needs_pandoc(3, 1, 3)
    def test_no_program_is_named_after_a_yes_nor_after_a_lasting_one(self):
        marker = self.root / "RAN"
        text = f"touch '{marker}'\nexit 0\n"
        named = {"index.md": f"---\npdfmd-options: {{pandoc-path: /bin/sh}}\n---\n\n{text}"}
        self.assertIn("pandoc-path", self.answered(named))
        self.answered({"index.md": text, ".pdfmd/config.yaml": "options: {pandoc-path: /bin/sh}\n"})
        self.answered({"index.md": "# Hi\n"}, "a")
        self.assertIn("running remembered code", self.answered(named, ""))      # the same code, another text
        self.assertFalse(marker.exists())
        self.answered(named, "y", "--allow-document-limits", "tool-paths")      # the person's own word still counts
        self.assertTrue(marker.exists())

    def test_the_answer_permits_the_code_file_and_not_the_paths(self):
        from pdfmd_config import limits

        self.use_isolated_env()
        folder = self.root / "in"
        folder.mkdir()
        with mock.patch.dict(os.environ, {"PDFMD_MDZ_FOREIGN": str(folder)}):
            pdfmd_mdz.allow_only(folder, set())
            self.assertEqual((limits.granted("tool-paths"), limits.granted("tool-paths", code_file=True)), (False, True))
            with mock.patch.object(limits, "user_option", return_value=True):
                self.assertFalse(limits.granted("tool-paths"), "a permission for the person's own folders")
            with mock.patch.dict(os.environ, {"PDFMD_MDZ_HELD": str(folder)}):
                self.assertFalse(limits.granted("tool-paths", code_file=True))

    @unittest.skipUnless(os.name == "posix", "needs a shell")
    @needs_pandoc(3, 1, 3)
    def test_code_outside_the_archive_runs_only_when_the_persons_own_settings_name_it(self):
        outside = self.root / "outside"
        outside.mkdir()
        for name in ("filter.txt", "reader.lua", "profile.lua", "kit.lua", "mine.lua"):
            (outside / name).write_text(f"io.open([[{self.root / name}.RAN]], 'w'):close()\n" + ("function Reader(t, o) return pandoc.Pandoc({}) end\n" if name == "reader.lua" else "return {}\n"),
                                        encoding="utf-8")
        (outside / "x.kit").write_text("kit-format: 1\nname: x\nlua: kit.lua\n", encoding="utf-8")
        (outside / "far.yaml").write_text("pdfmd-options: {lua-filter: filter.txt}\n", encoding="utf-8")
        (self.cfg / "config.yaml").write_text(f"options: {{lua-filter: '{outside / 'mine.lua'}'}}\n", encoding="utf-8")
        for answer in ("n", "y"):
            for options in (f"lua-filter+: '{outside / 'filter.txt'}'", f"lua-filter-before-citeproc: '{outside / 'filter.txt'}'", f"reader: '{outside / 'reader.lua'}'",
                            f"yaml: '{outside / 'far.yaml'}'", f"kit: '{outside / 'x.kit'}'", f"office: {{profile: '{outside / 'profile.lua'}'}}"):
                with self.subTest(answer=answer, options=options):
                    target = ["--to", "docx"] if "office" in options else []
                    (self.root / "mine.lua.RAN").unlink(missing_ok=True)
                    said = self.answered({"index.md": f"---\npdfmd-options:\n  {options}\n---\n\n# Hi\n"}, answer, *target)
                    self.assertEqual(sorted(path.name for path in self.root.glob("*.RAN")), ["mine.lua.RAN"] if "+" in options or "lua-filter:" not in options else [], said)

    def test_a_file_in_the_persons_own_places_is_not_strange(self):
        self.use_isolated_env()
        folder, tree = self.root / "in", self.root / "texmf"
        packages = Path(pdfmd_mdz.__file__).resolve().parents[1]
        with mock.patch.dict(os.environ, {"PDFMD_MDZ_HELD": str(folder)}), mock.patch("pdfmd_office.build.in_user_tex_tree", side_effect=lambda path: tree in path.parents):
            for path, strange in ((folder / "a.lua", False), (self.cfg / "a.lua", False), (tree / "tex" / "house.lua", False), (packages / "pdfmd_lua" / "a.lua", False),
                                  (packages / "another" / "a.lua", True), (self.work / "a.lua", True)):
                self.assertEqual(pdfmd_mdz.strange(path), strange, path)
        self.assertFalse(pdfmd_mdz.strange(self.work / "a.lua"), "no archive, no limit")

    def test_always_for_a_quarto_file_is_for_the_very_same_archive(self):
        """`_quarto.yml` names scripts of its own, which the question does not list."""
        self.use_isolated_env()
        entry = "index.md"                                      # as in a window, where any file can be built
        def items(files):
            arc = self.pack(files)
            return arc, trust.inspect_code(*self.open_archive(arc), entry)
        arc, code = items({"a.qmd": "# Hi\n", "_quarto.yml": "project: {}\n"})
        trust.remember_trust(arc, trust.code_digest(code), trust.archive_digest(arc), ["a.qmd"])
        self.assertIsNotNone(trust.trusted_bytes(arc, code))
        arc, code = items({"a.qmd": "# Hi\n", "_quarto.yml": "project: {pre-render: x.py}\n", "x.py": "print()\n"})
        self.assertTrue(trust.is_trusted_code(arc, trust.code_digest(code)))
        self.assertIsNone(trust.trusted_bytes(arc, code))

    def test_what_the_archive_says_does_not_steer_the_terminal(self):
        self.use_isolated_env()
        arc = self.pack({"index.md": "# Hi\n", "a\u202eb.lua": "-- \x1b[1A\x1b[2K\x9b2K gone\n"})
        with redirect_stderr(io.StringIO()) as said, mock.patch.object(trust, "is_foreign", return_value=(True, "x")):
            trust.decide_trust(arc, *self.open_archive(arc), "index.md", self.make_args(), input_fn=lambda prompt: "n", interactive=True)
        self.assertIn(r"[lua] a\u202eb.lua: -- \x1b[1A\x1b[2K\x9b2K gone", said.getvalue())
        for sign in "\x1b\x9b\u202e":
            self.assertNotIn(sign, said.getvalue())
        self.assertIsNotNone(container.name_problem("a\x9b2K.lua"))


class RepositoryOfAStrangerTests(TrustBase):
    """`.git/config` names programs that git starts by itself (`core.fsmonitor`, filters, hooks)."""

    def test_the_settings_and_hooks_of_a_packed_repository_are_code(self):
        arc = self.pack({"index.md": "# Hi\n", ".git/config": "[core]\n", ".git/hooks/post-index-change": "#!/bin/sh\n",
                         ".git/HEAD": "ref: refs/heads/main\n", "sub/.GIT/config": "[core]\n", "config": "mine\n", "hooks/note.md": "text\n"})
        found, parsed = self.open_archive(arc)
        self.assertEqual({item.path for item in trust.inspect_code(found, parsed, "index.md")},
                         {".git/config", ".git/hooks/post-index-change", "sub/.GIT/config"})

    @unittest.skipUnless(shutil.which("git") and os.name == "posix", "needs git and a shell script")
    def test_git_is_not_asked_in_a_folder_whose_code_is_held(self):
        import pdfmd_history

        folder, ran = self.work / "project", self.work / "ran"
        folder.mkdir()
        (folder / "index.md").write_text("# Hi\n", encoding="utf-8")
        program = self.work / "program.sh"
        program.write_text(f"#!/bin/sh\ntouch '{ran}'\n", encoding="utf-8")
        program.chmod(0o755)
        for words in (["init", "-q"], ["add", "index.md"],
                      ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "x"], ["config", "core.fsmonitor", str(program)]):
            subprocess.run(["git", "-C", str(folder), *words], check=True, capture_output=True, env=self.env)
        with mock.patch.dict(os.environ, {"PDFMD_MDZ_HELD": str(folder)}):
            self.assertIsNone(pdfmd_history.git.state(folder / "index.md"))
            self.assertEqual(pdfmd_history.git.log(folder / "index.md"), [])
        with mock.patch.dict(os.environ, {"PDFMD_MDZ_FOREIGN": str(self.work)}):          # a yes to some file of the archive is none to git
            pdfmd_mdz.allow_only(self.work, set())
            self.assertIsNone(pdfmd_history.git.state(folder / "index.md"))
            (self.work / pdfmd_mdz.ALLOWED).unlink()
        self.assertFalse(ran.exists(), "the program that .git/config names was started")
        self.assertIsNotNone(pdfmd_history.git.state(folder / "index.md"))      # the same folder, when its code may run


if __name__ == "__main__":
    unittest.main()
