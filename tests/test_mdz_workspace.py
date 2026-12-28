"""The folder in which Colophon keeps an opened `.mdz` (`lib/pdfmd_mdz/workspace.py`, docs/design/mdz.md, "The working folder")."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402
from pdfmd_mdz import FOREIGN, HELD, container, holds, manifest, save, trust, workspace  # noqa: E402


class WorkspaceBase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.place = self.root / "data" / "studio" / "mdz"
        env = {key: value for key, value in os.environ.items() if key not in (HELD, FOREIGN, "TEXINPUTS")}
        env.update({"XDG_CONFIG_HOME": str(self.root / "cfg"), "APPDATA": str(self.root / "cfg"),
                    "XDG_DATA_HOME": str(self.root / "data"), "LOCALAPPDATA": str(self.root / "data"), "XDG_CACHE_HOME": str(self.root / "cache")})
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def pack(self, files: dict, name: str = "report.mdz") -> Path:
        path = self.root / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for key, value in files.items():
                zf.writestr(key, json.dumps(value) if isinstance(value, dict) else value)
        return path

    def opened(self, archive: Path) -> workspace.Workspace:
        made = workspace.open_archive(archive, self.place)
        self.addCleanup(made.unlock)
        return made

    def names(self, archive: Path) -> dict[str, bytes]:
        with zipfile.ZipFile(archive) as zf:
            return {info.filename: zf.read(info) for info in zf.infolist()}


STRANGER = {"report.md": "# Hi\n\ntext\n", "report.lua": "-- code\n", "latexmkrc": "system('x');\n"}


class Opening(WorkspaceBase):
    def test_each_archive_lies_alone_deeper_than_pdfmd_looks_up(self):
        made = self.opened(self.pack(STRANGER))
        self.assertEqual(made.root.parent, self.place)
        self.assertGreaterEqual(len(made.folder.relative_to(made.root).parts), 3)
        self.assertEqual((made.folder / "report.md").read_text(encoding="utf-8"), "# Hi\n\ntext\n")
        self.assertEqual(made.name, "report")
        self.assertNotEqual(self.opened(self.pack(STRANGER, "other.mdz")).root, made.root)

    def test_the_settings_that_travel_are_where_a_build_finds_them(self):
        made = self.opened(self.pack({
            "manifest.json": {"spec": {"version": "1.2.2"}, "entryPoint": "report.md", "title": "From the manifest",
                              "pandoc": {"bibliography": "pdfmd/used/refs.bib"}, "pdfmd": {"layout": 1, "main": "report.md"}},
            "report.md": "# Hi\n", "pdfmd/used/refs.bib": "@book{a}\n", "pdfmd/tex/mine/mine.sty": "% mine\n",
            "pdfmd/above/0/metadata.yaml": "description: From the course\n"}))
        merged = {}
        for path in pdfmd.folder_metadata_files(str(made.folder)):
            merged.update(pdfmd.metadata_file_yaml(path))
        self.assertEqual((merged["title"], merged["description"]), ("From the manifest", "From the course"))
        self.assertTrue(Path(merged["bibliography"][0]).is_file())
        self.assertFalse((made.folder / "pdfmd").exists())
        made.enter()
        self.assertIn(str(made.root / "tex" / "mine"), os.environ["TEXINPUTS"].split(os.pathsep))

    def test_a_third_party_archive_is_read_by_its_flavour(self):
        made = self.opened(self.pack({"index.md": "# Hi\n"}))
        merged = {}
        for path in pdfmd.folder_metadata_files(str(made.folder)):
            merged.update(pdfmd.metadata_file_yaml(path))
        self.assertEqual(merged["pdfmd-options"], {"flavour": "mdzip"})

    def test_a_refused_archive_leaves_no_folder(self):
        archive = self.root / "bad.mdz"
        archive.write_bytes(b"no zip")
        with self.assertRaises(container.MdzError):
            workspace.open_archive(archive, self.place)
        self.assertEqual(list(self.place.iterdir()) if self.place.exists() else [], [])


class Permissions(WorkspaceBase):
    def test_a_foreign_archive_is_protected_and_its_code_held(self):
        made = self.opened(self.pack(STRANGER))
        self.assertTrue(made.protected)
        self.assertEqual(made.code_state(), "held")
        self.assertEqual({item.path for item in made.code()}, {"report.lua", "latexmkrc"})
        self.assertFalse((made.folder / "latexmkrc").exists(), "a file that a program runs by itself lies in the folder")
        made.enter()
        self.assertEqual((os.environ[HELD], os.environ[FOREIGN]), (str(made.root), str(made.root)))

    def test_editing_does_not_allow_the_code(self):
        archive = self.pack(STRANGER)
        made = self.opened(archive)
        made.enter()
        made.allow_editing()
        self.assertFalse(made.protected)
        self.assertEqual(made.code_state(), "held")
        self.assertIn(HELD, os.environ)
        self.assertTrue(trust.may_edit(archive))

    def test_a_held_file_survives_a_save(self):
        archive = self.pack(STRANGER)
        made = self.opened(archive)
        made.allow_editing()
        (made.folder / "report.md").write_text("# Mine\n", encoding="utf-8")
        made.save()
        self.assertEqual(self.names(archive)["latexmkrc"], STRANGER["latexmkrc"].encode())
        self.assertEqual(self.names(archive)["report.md"], b"# Mine\n")

    def test_a_file_the_person_writes_under_a_held_name_is_saved(self):
        archive = self.pack(STRANGER)
        made = self.opened(archive)
        made.allow_editing()
        (made.folder / "latexmkrc").write_text("$pdf_mode = 4;\n", encoding="utf-8")
        made.save()
        self.assertEqual(self.names(archive)["latexmkrc"], b"$pdf_mode = 4;\n")
        self.assertEqual(made.code_state(), "held")                  # in a stranger's file it is asked about all the same

    def test_code_allowed_once_is_put_in_place_and_not_remembered(self):
        archive = self.pack(STRANGER)
        made = self.opened(archive)
        made.enter()
        made.allow_code(always=False)
        self.assertEqual(made.code_state(), "once")
        self.assertEqual((made.folder / "latexmkrc").read_text(encoding="utf-8"), STRANGER["latexmkrc"])
        self.assertNotIn(HELD, os.environ)
        self.assertEqual(os.environ[FOREIGN], str(made.root))       # what a run packs from here is not the person's own
        made.allow_editing()
        made.save()
        made.close()
        self.assertEqual(self.opened(archive).code_state(), "held")

    def test_code_allowed_for_good_is_remembered_through_an_edit(self):
        archive = self.pack(STRANGER)
        made = self.opened(archive)
        made.allow_editing()
        made.allow_code(always=True)
        (made.folder / "report.lua").write_text("-- changed\n", encoding="utf-8")
        made.save()
        made.close()
        again = self.opened(archive)
        self.assertEqual(again.code_state(), "always")
        self.assertTrue((again.folder / "latexmkrc").is_file())

    def test_code_packed_beside_the_project_is_held_and_asked_about(self):
        ours = {"spec": {"version": "1.2.2"}, "entryPoint": "report.md", "pdfmd": {"layout": 1, "main": "report.md"}}
        for name, head in (("with pdfmd's manifest", {"manifest.json": ours}), ("without one", {})):
            with self.subTest(name):
                archive = self.pack({**head, "report.md": "# Hi\n", "pdfmd/used/a.lua": "-- a\n", "pdfmd/tex/b.lua": "-- b\n", "pdfmd/tex/mine.sty": "% mine\n"},
                                    f"{len(head)}.mdz")
                made = self.opened(archive)
                made.enter()
                self.assertEqual(made.code_state(), "held")
                self.assertEqual([item.path for item in made.code()], ["pdfmd/tex/b.lua", "pdfmd/used/a.lua"])
                for path in (made.root / "used" / "a.lua", made.root / "tex" / "b.lua", made.folder / "report.md"):
                    self.assertTrue(holds(path), path)
                made.allow_editing()
                made.allow_code(always=True)
                self.assertFalse(holds(made.root / "used" / "a.lua"))
                made.close()
                self.assertEqual(self.opened(archive).code_state(), "always")

    def test_a_quarto_first_file_allowed_on_the_command_line_is_allowed_here(self):
        archive = self.pack({"manifest.json": {"spec": {"version": "1.2.2"}, "entryPoint": "index.md", "pdfmd": {"main": "report.qmd"}},
                             "index.md": "# C\n", "report.qmd": "```{r}\n1\n```\n"})
        found = container.read(archive, container.Limits())
        items = trust.inspect_code(found, manifest.Manifest(), "report.qmd")
        trust.remember_trust(archive, trust.code_digest(items), trust.archive_digest(archive), ["report.qmd"])
        self.assertEqual(self.opened(archive).code_state(), "always")

    def test_an_own_archive_is_open_and_unmarked(self):
        archive = self.pack(STRANGER)
        trust.record_saved(archive)
        made = self.opened(archive)
        made.enter()
        self.assertFalse(made.protected)
        self.assertEqual(made.code_state(), "own")
        self.assertTrue((made.folder / "latexmkrc").is_file())
        self.assertFalse({HELD, FOREIGN} & os.environ.keys())

    def test_an_archive_changed_while_it_was_shown_is_not_the_one_that_was_allowed(self):
        archive = self.pack(STRANGER)
        made = self.opened(archive)
        self.pack({"report.md": "# Another\n"})
        made.allow_editing()
        self.assertFalse(trust.may_edit(archive))

    def test_what_is_packed_out_of_a_foreign_folder_stays_foreign(self):
        archive = self.pack(STRANGER)
        made = self.opened(archive)
        made.enter()
        made.allow_code(always=False)
        copy = self.pack(STRANGER, "copy.mdz")
        trust.record_saved(copy)
        self.assertFalse(trust.was_saved_here(copy))
        self.assertTrue(trust.may_edit(copy))


class Changes(WorkspaceBase):
    def setUp(self):
        super().setUp()
        self.archive = self.pack({"report.md": "# Hi\n", "a.png": b"png"})
        trust.record_saved(self.archive)
        self.made = self.opened(self.archive)

    def test_nothing_changed(self):
        self.assertEqual(self.made.changed(), "")
        os.utime(self.made.folder / "report.md", (1, 1))
        self.assertEqual(self.made.changed(), "")

    def test_text_a_new_file_and_a_deleted_one_are_changes(self):
        for change in (lambda: (self.made.folder / "report.md").write_text("# Ho\n", encoding="utf-8"),
                       lambda: (self.made.folder / "new.csv").write_text("a\n", encoding="utf-8"),
                       lambda: (self.made.folder / "a.png").unlink()):
            change()
            self.assertEqual(self.made.changed(), "text")
            self.made.save()
            self.assertEqual(self.made.changed(), "")

    def test_what_a_build_leaves_is_told_apart(self):
        (self.made.folder / "report.pdf").write_bytes(b"%PDF-")
        (self.made.folder / ".backups").mkdir()
        (self.made.folder / ".backups" / "report.hst").write_bytes(b"h")
        self.assertEqual(self.made.changed(), "results")
        (self.made.folder / "scan.pdf").write_bytes(b"%PDF-")         # no document of that name: put in by the person
        self.assertEqual(self.made.changed(), "text")

    def test_a_file_that_was_looked_at_is_not_read_again(self):
        self.assertEqual((self.made.changed(), self.made.outside()), ("", False))
        with mock.patch("pdfmd_mdz.trust.archive_digest", side_effect=AssertionError("read again")), \
             mock.patch("pdfmd_mdz.workspace.archive_digest", side_effect=AssertionError("read again")):
            self.assertEqual(self.made.changed(), "")
            self.assertFalse(self.made.outside())
        (self.made.folder / "report.md").write_text("# Ho\n", encoding="utf-8")        # as long as before
        self.assertEqual(self.made.changed(), "text")

    def test_junk_is_no_change(self):
        (self.made.folder / ".DS_Store").write_bytes(b"x")
        (self.made.folder / "report.aux").write_bytes(b"x")
        self.assertEqual(self.made.changed(), "")


class ComingBack(WorkspaceBase):
    def test_a_folder_in_use_is_not_offered_and_one_left_by_a_crash_is(self):
        archive = self.pack({"report.md": "# Hi\n"})
        trust.record_saved(archive)
        made = self.opened(archive)
        (made.folder / "report.md").write_text("# Unsaved\n", encoding="utf-8")
        with self.assertRaises(workspace.InUse):
            workspace.resume(archive, self.place)
        self.assertEqual(workspace.left_over(self.place), [])
        made.unlock()                                                  # what the system does when the program is gone
        self.assertEqual([item.archive for item in workspace.left_over(self.place)], [archive])
        again = workspace.resume(archive, self.place)
        self.addCleanup(again.unlock)
        self.assertEqual((again.root, again.recovered), (made.root, True))
        self.assertEqual((again.folder / "report.md").read_text(encoding="utf-8"), "# Unsaved\n")
        again.save()
        self.assertEqual(self.names(archive)["report.md"], b"# Unsaved\n")

    def test_a_left_folder_without_changes_goes(self):
        archive = self.pack({"report.md": "# Hi\n"})
        trust.record_saved(archive)
        made = self.opened(archive)
        made.unlock()
        self.assertEqual(workspace.left_over(self.place), [])
        self.assertIsNone(workspace.resume(archive, self.place))
        self.assertFalse(made.root.exists())

    def test_a_crash_leaves_the_archive_that_is_gone_openable(self):
        archive = self.pack({"report.md": "# Hi\n"})
        trust.record_saved(archive)
        made = self.opened(archive)
        (made.folder / "report.md").write_text("# Unsaved\n", encoding="utf-8")
        made.unlock()
        archive.unlink()
        again = workspace.resume(archive, self.place)
        self.addCleanup(again.unlock)
        again.save()
        self.assertEqual(self.names(archive)["report.md"], b"# Unsaved\n")

    def test_the_lock_holds_between_programs_and_ends_with_them(self):
        archive = self.pack({"report.md": "# Hi\n"})
        trust.record_saved(archive)
        code = ("import sys; sys.argv, words = ['pdfmd'], sys.argv[1:]; sys.path.insert(0, words[0]); import pdfmd; from pathlib import Path\n"
                "from pdfmd_mdz import workspace\nw = workspace.open_archive(Path(words[1]), Path(words[2]))\n"
                "(w.folder / 'report.md').write_text('# Other\\n'); print('open', flush=True); sys.stdin.readline()\n")
        other = subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(archive), str(self.place)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 text=True, encoding="utf-8", env={**os.environ})
        try:
            self.assertEqual(other.stdout.readline().strip(), "open")
            with self.assertRaises(workspace.InUse):
                workspace.resume(archive, self.place)
        finally:
            other.kill()
            other.wait()
            other.stdin.close()
            other.stdout.close()
        again = workspace.resume(archive, self.place)
        self.addCleanup(again.unlock)
        self.assertEqual((again.folder / "report.md").read_text(encoding="utf-8"), "# Other\n")

    def test_a_damaged_folder_is_passed_over(self):
        (self.place / "20261228-101010-abcdef").mkdir(parents=True)
        (self.place / "20261228-101010-abcdef" / workspace.STATE).write_text("{", encoding="utf-8")
        self.assertEqual(workspace.left_over(self.place), [])
        self.assertIsNone(workspace.resume(self.root / "report.mdz", self.place))
        self.assertTrue((self.place / "20261228-101010-abcdef").is_dir(), "what cannot be read is not deleted")


class SavingAndClosing(WorkspaceBase):
    def test_after_a_conflict_the_folder_belongs_to_the_copy(self):
        archive = self.pack({"report.md": "# Hi\n"})
        trust.record_saved(archive)
        made = self.opened(archive)
        self.assertFalse(made.outside())
        self.pack({"report.md": "# Theirs\n"})
        self.assertTrue(made.outside())
        (made.folder / "report.md").write_text("# Mine\n", encoding="utf-8")
        result = made.save()
        self.assertTrue(result.conflicted)
        self.assertEqual(made.archive, result.path)
        self.assertEqual(self.names(archive)["report.md"], b"# Theirs\n")
        self.assertEqual(self.names(result.path)["report.md"], b"# Mine\n")
        made.unlock()
        self.assertIsNone(workspace.resume(archive, self.place))       # the folder is not the first archive's any more

    def test_closing_takes_everything_away(self):
        made = self.opened(self.pack({"report.md": "# Hi\n"}))
        self.assertIsNone(made.close())
        self.assertFalse(made.root.exists())

    def test_closing_keeps_a_repository(self):
        archive = self.pack({"report.md": "# Hi\n"})
        trust.record_saved(archive)
        made = self.opened(archive)
        (made.folder / ".git").mkdir()
        (made.folder / ".git" / "HEAD").write_text("ref: x\n", encoding="utf-8")
        with mock.patch.object(save, "emit"):
            self.assertEqual(made.close(), made.folder)
        self.assertTrue((made.folder / ".git" / "HEAD").is_file())


class QuartoIsHeld(WorkspaceBase):
    def test_a_quarto_file_of_a_held_folder_is_not_run(self):
        made = self.opened(self.pack({"report.md": "# Hi\n", "other.qmd": "```{r}\n1\n```\n"}))
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), str(made.folder / "other.qmd"), "-o", str(self.root / "x.pdf")],
                              capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                              env={**os.environ, HELD: str(made.folder), "PDFMD_NO_PROMPT": "1"})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("came in the .mdz and was not run", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
