"""A file of the project that goes to the bin, and comes back (lib/pdfmd_serve/removal.py)."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_serve import removal  # noqa: E402
from pdfmd_serve.core import Core  # noqa: E402


class Removal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = Path(self.tmp.name).resolve()
        self.root, self.bin = self.top / "proj", self.top / "bin"
        (self.root / "parts").mkdir(parents=True)
        self.bin.mkdir()
        self.text = self.root / "notes.md"
        self.text.write_bytes(b"# Mine\r\n")
        self.core = Core(self.root, shares=self.top / "shares")
        self.addCleanup(self.core.close)

        def recycle(path):                          # never the person's own bin
            path.rename(self.bin / path.name)
            return True

        stand_in = mock.patch.object(removal, "recycle", side_effect=recycle)
        self.recycle = stand_in.start()
        self.addCleanup(stand_in.stop)
        there = mock.patch.object(removal, "has_bin", return_value=True)
        self.has_bin = there.start()
        self.addCleanup(there.stop)

    def ask(self, method, body, route="/api/file"):
        return self.core.handle(method, route, body)

    def delete(self, name="notes.md"):
        status, asked = self.ask("DELETE", {"path": name})
        self.assertEqual((status, asked["code"]), (409, "sure"))
        status, answer = self.ask("DELETE", {"path": name, "sure": asked["hash"]})
        self.assertEqual(status, 200, answer)
        return answer

    def test_a_file_with_something_in_it_is_asked_about_and_goes_to_the_bin(self):
        status, asked = self.ask("DELETE", {"path": "notes.md"})
        self.assertEqual((status, asked["code"]), (409, "sure"))
        self.assertTrue(self.text.exists())
        self.recycle.assert_not_called()
        answer = self.delete()
        self.assertTrue(answer["bin"])
        self.assertFalse(self.text.exists())
        self.assertEqual((self.bin / "notes.md").read_bytes(), b"# Mine\r\n")

    def test_it_comes_back_as_it_was_and_only_once(self):
        os.utime(self.text, ns=(10**18, 10**18))
        answer = self.delete()
        status, back = self.ask("POST", {"id": answer["back"]}, "/api/file/back")
        self.assertEqual((status, back["path"]), (200, "notes.md"))
        self.assertEqual((self.text.read_bytes(), self.text.stat().st_mtime_ns), (b"# Mine\r\n", 10**18))
        self.text.write_bytes(b"other")             # the one in the bin is a file of its own
        self.assertEqual((self.bin / "notes.md").read_bytes(), b"# Mine\r\n")
        self.assertEqual(self.ask("POST", {"id": answer["back"]}, "/api/file/back")[1]["code"], "no_removed")

    def test_an_empty_file_goes_without_a_question_and_comes_back(self):
        (self.root / "untitled.md").write_bytes(b"")
        status, answer = self.ask("DELETE", {"path": "untitled.md"})
        self.assertEqual((status, answer["bin"]), (200, False))
        self.recycle.assert_not_called()
        self.assertFalse((self.root / "untitled.md").exists())
        self.assertEqual(self.ask("POST", {"id": answer["back"]}, "/api/file/back")[0], 200)
        self.assertEqual((self.root / "untitled.md").read_bytes(), b"")

    def test_a_yes_is_for_the_text_that_was_asked_about(self):
        asked = self.ask("DELETE", {"path": "notes.md"})[1]
        self.text.write_bytes(b"another program wrote this")
        status, again = self.ask("DELETE", {"path": "notes.md", "sure": asked["hash"]})
        self.assertEqual((status, again["code"]), (409, "sure"))
        self.assertNotEqual(again["hash"], asked["hash"])
        self.assertTrue(self.text.exists())

    def test_a_change_at_the_last_moment_keeps_the_file(self):
        sure, real = self.ask("DELETE", {"path": "notes.md"})[1]["hash"], removal._keep

        def slow(*given):
            kept = real(*given)
            self.text.write_bytes(b"newer")
            return kept

        with mock.patch.object(removal, "_keep", slow):
            self.assertEqual(self.ask("DELETE", {"path": "notes.md", "sure": sure})[0], 409)
        self.assertEqual(self.text.read_bytes(), b"newer")
        self.assertEqual(self.core.removed, {})

    def test_what_comes_back_never_replaces_another_file(self):
        answer = self.delete()
        self.text.write_bytes(b"new one")
        self.assertEqual(self.ask("POST", {"id": answer["back"]}, "/api/file/back")[1]["code"], "exists")
        self.assertEqual(self.text.read_bytes(), b"new one")
        self.text.unlink()
        self.assertEqual(self.ask("POST", {"id": answer["back"]}, "/api/file/back")[0], 200)

    def test_its_folder_is_made_again(self):
        (self.root / "parts/one.md").write_bytes(b"one")
        answer = self.delete("parts/one.md")
        (self.root / "parts").rmdir()
        self.assertEqual(self.ask("POST", {"id": answer["back"]}, "/api/file/back")[0], 200)
        self.assertEqual((self.root / "parts/one.md").read_bytes(), b"one")

    def test_without_a_bin_it_stays(self):
        self.recycle.side_effect = lambda path: False
        sure = self.ask("DELETE", {"path": "notes.md"})[1]["hash"]
        self.assertEqual(self.ask("DELETE", {"path": "notes.md", "sure": sure})[1]["code"], "no_bin")
        self.assertEqual(self.text.read_bytes(), b"# Mine\r\n")
        self.assertEqual(self.core.removed, {})

    def test_where_there_is_no_bin_nobody_is_asked(self):
        self.has_bin.return_value = False
        self.assertEqual(self.ask("DELETE", {"path": "notes.md"})[1]["code"], "no_bin")
        (self.root / "untitled.md").write_bytes(b"")
        self.assertEqual(self.ask("DELETE", {"path": "untitled.md"})[0], 200)

    def test_the_main_document_is_the_main_one_again(self):
        self.core.opened_main, self.core.opened_why = "notes.md", "it was opened"
        (self.root / "newer.md").write_bytes(b"# Newer\n")
        self.core.pick_main = lambda root: (root / "newer.md", "the newest")
        answer = self.delete()
        self.assertEqual(self.ask("GET", None, "/api/project")[1]["main"], "newer.md")
        self.ask("POST", {"id": answer["back"]}, "/api/file/back")
        self.assertEqual(self.ask("GET", None, "/api/project")[1]["main"], "notes.md")

    def test_no_copy_stays_behind_for_a_read_only_or_a_locked_file(self):
        self.recycle.side_effect = lambda path: False
        sure = self.ask("DELETE", {"path": "notes.md"})[1]["hash"]
        self.addCleanup(self.text.chmod, 0o644)
        self.text.chmod(0o444)
        locks = hasattr(os, "chflags")
        for lock in [False] + [True] * locks:
            if lock:
                self.addCleanup(os.chflags, self.text, 0)
                os.chflags(self.text, stat.UF_IMMUTABLE)
            self.assertEqual(self.ask("DELETE", {"path": "notes.md", "sure": sure})[1]["code"], "no_bin")
            self.assertEqual([path for path in self.core.share_home[0].rglob("*") if path.name == "file"], [])
            self.assertFalse(self.text.stat().st_mode & 0o200)

    def test_a_folder_with_pdfmds_own_data_says_so(self):
        self.core.shares = self.root / "shares"
        self.assertEqual(self.ask("DELETE", {"path": "notes.md"})[1]["code"], "own_folder")

    def test_a_copy_that_cannot_be_kept_keeps_the_file(self):
        sure = self.ask("DELETE", {"path": "notes.md"})[1]["hash"]
        with mock.patch.object(removal.os, "link", side_effect=OSError), mock.patch.object(removal.shutil, "copyfile", side_effect=OSError(28, "full")):
            self.assertGreaterEqual(self.ask("DELETE", {"path": "notes.md", "sure": sure})[0], 400)
        self.recycle.assert_not_called()
        self.assertTrue(self.text.exists())

    def test_a_disk_without_hard_links_keeps_a_copy(self):
        with mock.patch.object(removal.os, "link", side_effect=OSError):
            answer = self.delete()
        self.assertEqual(self.ask("POST", {"id": answer["back"]}, "/api/file/back")[0], 200)
        self.assertEqual(self.text.read_bytes(), b"# Mine\r\n")

    def test_only_a_file_of_the_project(self):
        (self.top / "outside.md").write_bytes(b"x")
        for body, status in (({"path": "../outside.md"}, 403), ({"path": "parts"}, 404), ({"path": "none.md"}, 404), ({"path": ""}, 400), ({}, 400),
                             ({"path": "notes.md", "sure": 1}, 400), ({"path": "notes.md", "all": True}, 400)):
            with self.subTest(body):
                self.assertEqual(self.ask("DELETE", body)[0], status)
        for body in ({}, {"id": 1}, {"id": "../notes.md"}, {"id": "x", "path": "notes.md"}):
            with self.subTest(body):
                self.assertIn(self.ask("POST", body, "/api/file/back")[0], (400, 404))
        self.recycle.assert_not_called()

    def test_a_link_is_not_followed(self):
        for made, name in ((self.root / "link.md", "link.md"), (self.root / "folder", "folder/deep.md")):
            target = self.root / "notes.md" if name == "link.md" else self.root / "parts"
            try:
                made.symlink_to(target, target_is_directory=target.is_dir())
            except OSError:
                self.skipTest("no links here")
        (self.root / "parts/deep.md").write_bytes(b"deep")
        for name in ("link.md", "folder/deep.md"):
            self.assertEqual(self.ask("DELETE", {"path": name})[1]["code"], "link")
        self.assertTrue(self.text.exists())

    def test_not_while_a_build_runs(self):
        self.core.job = mock.Mock(running=True)
        self.assertEqual(self.ask("DELETE", {"path": "notes.md"})[1]["code"], "build_running")
        self.core.job = None

    def test_what_was_kept_goes_with_the_server(self):
        self.delete()
        home = self.core.share_home[0]
        self.assertEqual([path.read_bytes() for path in home.rglob("file")], [b"# Mine\r\n"])          # not the lock beside it, which Windows lets nobody read
        self.core.close()
        self.assertFalse(home.exists())
        self.assertEqual((self.bin / "notes.md").read_bytes(), b"# Mine\r\n")


class OneShot(unittest.TestCase):
    def test_a_single_call_of_the_api_deletes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            text = Path(folder).resolve() / "a.md"
            text.write_bytes(b"")
            core = Core(text.parent)
            self.addCleanup(core.close)
            self.assertEqual(core.handle("DELETE", "/api/file", {"path": "a.md"})[1]["code"], "no_studio")
            self.assertTrue(text.exists())


if __name__ == "__main__":
    unittest.main()
