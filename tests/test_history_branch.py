"""Versions on the git branch `pdfmd/history` (lib/pdfmd_history/branch.py): what goes in, what comes back, and that the person's
branch, index, files and hooks are as they were."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)
from env_support import can_symlink  # noqa: E402
from test_serve_history_keep import KeepFixture  # noqa: E402

import pdfmd  # noqa: E402
from pdfmd_history import branch, git, keep  # noqa: E402
from pdfmd_mdz import HELD  # noqa: E402

GIT = shutil.which("git")
REF = "refs/heads/pdfmd/history"
T0 = datetime(2026, 12, 30, 10, 0, 0)
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256))


@unittest.skipUnless(GIT, "needs git")
class Repository(KeepFixture):
    def setUp(self):
        super().setUp()
        config = self.base / "home" / ".gitconfig"
        config.write_text("[user]\nname = Person\nemail = person@example.org\n[init]\ndefaultBranch = main\n[core]\nautocrlf = false\n", encoding="utf-8")
        os.environ.update({"GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_AUTHOR_DATE": "2026-12-30T08:00:00", "GIT_COMMITTER_DATE": "2026-12-30T08:00:00"})      # the person's own, before T0
        branch._SEEN.clear()
        keep._NAMED.clear()

    def git(self, *arguments: str, check: bool = True, folder: Path | None = None) -> str:
        done = subprocess.run([GIT, *arguments], cwd=folder or self.root, capture_output=True, stdin=subprocess.DEVNULL)
        if check:
            self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.decode("utf-8")

    def init(self, *arguments: str) -> None:
        self.git("init", "-q", *arguments)

    def commit(self, message: str = "mine") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def kept(self, ref: str = REF) -> list[str]:
        return self.git("log", "--format=%s", ref, "--", check=False).splitlines()

    def at(self, revision: str) -> bytes:
        return subprocess.run([GIT, "cat-file", "blob", revision], cwd=self.root, capture_output=True, check=True).stdout

    def save(self, core, name: str, text: str, when: datetime = T0) -> dict:
        with mock.patch("pdfmd_history.keep._now", return_value=when):
            status, answer = self.save_text(core, name, text)
        self.assertEqual(status, 200, answer)
        return answer["keeps"]

    def pdfmd(self, *arguments: str) -> str:
        out = StringIO()
        with redirect_stdout(out), mock.patch.object(sys, "argv", ["pdfmd", *arguments]):
            try:
                code = pdfmd.main()
            except SystemExit as end:
                code = end.code
        self.assertFalse(code, out.getvalue())
        return out.getvalue()

    def versions(self, core, name: str = "report.md") -> dict:
        status, answer = core.handle("GET", f"/api/history?path={name}")
        self.assertEqual(status, 200, answer)
        return answer

    def text(self, core, ident: str, name: str = "report.md") -> str:
        status, answer = core.handle("GET", f"/api/history/text?path={name}&id={ident}")
        self.assertEqual(status, 200, answer)
        return answer["text"]


class ThePersonsRepository(Repository):
    """Nothing of it changes but the one branch."""

    def state(self) -> dict:
        inside = self.root / ".git"
        found = {name: (inside / name).read_bytes() for name in ("index", "HEAD", "config", "MERGE_HEAD", "logs/HEAD") if (inside / name).is_file()}
        found["refs"] = [line for line in self.git("for-each-ref").splitlines() if REF not in line]
        found["stash"] = self.git("stash", "list")
        return found

    def test_the_branch_the_index_and_the_files_stay(self):
        self.init()
        self.make("report.md", "one\n")
        self.make("other.md", "x\n")
        self.commit()
        self.make("other.md", "staged\n")
        self.git("add", "other.md")
        self.make("other.md", "not staged\n")
        self.make("loose.txt", "nobody's\n")
        core = self.serve()
        before, status = self.state(), self.git("status", "--porcelain")
        self.save(core, "report.md", "two\n")
        self.assertEqual(self.state(), before)
        self.assertEqual(sorted(self.git("status", "--porcelain").splitlines()), sorted([" M report.md", *status.splitlines()]))
        self.assertEqual(self.kept(), ["report.md: before a save"])
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", REF), "report.md\n")
        self.assertEqual(self.git("log", "--format=%s"), "mine\n")
        self.assertEqual(self.backups_of(), [])
        self.git("fsck", "--strict")

    def test_in_the_middle_of_a_merge(self):
        self.init()
        self.make("report.md", "one\n")
        self.commit()
        self.git("switch", "-q", "-c", "side")
        self.make("report.md", "side\n")
        self.commit("side")
        self.git("switch", "-q", "main")
        self.make("report.md", "main\n")
        self.commit("main")
        self.git("merge", "side", check=False)
        before = self.state()
        self.assertIn("MERGE_HEAD", before)
        torn = (self.root / "report.md").read_bytes()
        core = self.serve()
        self.save(core, "report.md", "solved\n")
        self.assertEqual(self.state(), before)
        self.assertEqual(self.at(f"{REF}:report.md"), torn)

    @unittest.skipIf(os.name == "nt", "the hooks here are shell scripts")
    def test_no_hook_no_filter_and_no_signature_runs(self):
        self.init()
        ran = self.base / "ran"
        for name in ("post-commit", "pre-commit", "reference-transaction", "post-index-change", "commit-msg"):
            hook = self.root / ".git" / "hooks" / name
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(f'#!/bin/sh\ncat >/dev/null\necho {name} >> "{ran}"\n', encoding="utf-8")
            hook.chmod(0o755)
        self.make(".gitattributes", "*.md filter=loud text eol=crlf\n")
        self.make("report.md", b"one\r\ntwo\n")
        self.git("config", "filter.loud.clean", f'echo filter >> "{ran}"; cat')
        self.git("config", "commit.gpgSign", "true")
        self.git("config", "gpg.program", str(self.base / "no-such-program"))
        core = self.serve()
        self.save(core, "report.md", "three\n")
        self.assertFalse(ran.exists(), ran.read_text(encoding="utf-8") if ran.exists() else "")
        self.assertEqual(self.at(f"{REF}:report.md"), b"one\r\ntwo\n")

    def test_the_commits_do_not_carry_the_persons_name(self):
        self.init()
        self.make("report.md", "one\n")
        self.save(self.serve(), "report.md", "two\n")
        self.assertEqual(self.git("log", "--format=%an %ae %cn", REF), "pdfmd pdfmd@localhost pdfmd\n")

    def test_a_branch_named_pdfmd_takes_the_other_name(self):
        self.init()
        self.make("report.md", "one\n")
        self.commit()
        self.git("branch", "pdfmd")
        core = self.serve()
        warning = self.save(core, "report.md", "two\n")["warning"]
        self.assertEqual((warning["kind"], warning["branch"]), ("branch", "pdfmd-history"))
        self.assertEqual(self.kept("refs/heads/pdfmd-history"), ["report.md: before a save"])
        self.assertEqual(self.git("rev-parse", "pdfmd"), self.git("rev-parse", "main"))
        self.assertEqual(self.versions(core)["keeps"]["branch"], "pdfmd-history")

    def test_a_checked_out_branch_is_left_alone_and_a_copy_is_made(self):
        self.init()
        self.make("report.md", "one\n")
        self.commit()
        self.make("report.md", "typed\n")
        core = self.serve()
        self.save(core, "report.md", "two\n")
        tree = self.base / "tree"
        self.git("worktree", "add", "-q", str(tree), "pdfmd/history")
        self.save(self.serve(), "report.md", "three\n", T0 + timedelta(hours=1))
        self.assertEqual(len(self.kept()), 1)
        self.assertEqual([copy.read_bytes() for copy in self.backups_of()], [b"two\n"])
        self.assertEqual(self.git("status", "--porcelain", folder=tree), "")
        answer = self.versions(self.serve())
        self.assertIsNone(answer["keeps"]["branch"])
        self.assertEqual([item["source"] for item in answer["versions"]], ["copy", "history", "commit"], "what is there is still shown")

    def test_a_branch_that_only_points_to_another_is_not_written(self):
        self.init()
        self.make("report.md", "one\n")
        self.commit()
        self.git("symbolic-ref", REF, "refs/heads/main")
        self.save(self.serve(), "report.md", "two\n")
        self.assertEqual(self.git("log", "--format=%s", "main"), "mine\n")
        self.assertEqual(len(self.backups_of()), 1)


class WhatReviewFound(Repository):
    """Each of these lost a version, or wrote one where nobody looks."""

    def test_a_name_that_changes_only_its_capitals(self):
        self.init()
        self.git("config", "core.ignorecase", "true")                # as `git init` sets it on a Mac and on Windows
        self.make("report.md", "one\n")
        core = self.serve()
        self.save(core, "report.md", "two\n")
        (self.root / "report.md").rename(self.root / "Report.md")
        self.assertIsNone(self.save(core, "Report.md", "three\n", T0 + timedelta(hours=1))["failed"])
        found = [item for item in self.versions(core, "Report.md")["versions"] if item["source"] == "history"]
        self.assertEqual([self.text(core, item["id"], "Report.md") for item in found], ["two\n"])

    def test_a_version_that_is_not_there_is_not_called_kept(self):
        self.init()
        self.make("report.md", "one\n")
        core = self.serve()
        with mock.patch.object(branch, "_import", return_value="0" * 40):
            self.save(core, "report.md", "two\n")
        self.assertEqual([copy.read_bytes() for copy in self.backups_of()], [b"one\n"])

    def test_two_worktrees_do_not_count_as_one(self):
        self.init()
        self.make("report.md", "one\n")
        self.commit()
        other = self.base / "second"
        self.git("worktree", "add", "-q", "-b", "second", str(other))
        self.addCleanup(self.git, "worktree", "remove", "--force", str(other))
        self.make("report.md", "mine, here\n")
        self.save(self.serve(), "report.md", "two\n")
        (other / "report.md").write_bytes(b"mine, there\n")
        with mock.patch("pdfmd_history.keep._now", return_value=T0 + timedelta(minutes=2)):
            result = keep.keep_version(other / "report.md", [], mode="save", minutes=15, project_root=other)
        self.assertTrue(result.kept)
        self.assertEqual(self.at(f"{REF}:report.md"), b"mine, there\n")
        with mock.patch("pdfmd_history.keep._now", return_value=T0 + timedelta(minutes=3)):
            self.assertFalse(keep.keep_version(self.root / "report.md", [], mode="save", minutes=15, project_root=self.root).kept)

    def test_a_part_that_keeps_nothing(self):
        self.init()
        self.make("report.md", "---\npdfmd-options:\n  parts: auto\n---\n\n# A\n")
        self.make("parts/one.md", "---\npdfmd-options:\n  backup:\n    keep: 0\n---\n\nsecret\n")
        self.make("parts/two.md", "two\n")
        core = self.serve()
        from pdfmd_serve.history import prepare_build

        with mock.patch.object(core, "pdf_of", return_value=(None, [self.root / "parts" / "one.md", self.root / "parts" / "two.md"])):
            prepare_build(core, self.root / "report.md")
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", REF).splitlines(), ["parts/two.md", "report.md"])
        self.assertFalse((self.root / "parts" / ".backups").exists())

    def test_the_other_name_stays_when_the_branch_pdfmd_goes(self):
        self.init()
        self.make("report.md", "one\n")
        self.commit()
        self.git("branch", "pdfmd")
        core = self.serve()
        self.save(core, "report.md", "two\n")
        self.git("branch", "-D", "pdfmd")
        self.save(self.serve(), "report.md", "three\n", T0 + timedelta(hours=1))
        self.assertEqual(len(self.kept("refs/heads/pdfmd-history")), 2)
        self.assertEqual(self.kept(), [])

    def test_a_branch_without_a_commit_that_somebody_stands_on(self):
        self.init()
        self.git("checkout", "-q", "--orphan", "pdfmd/history")
        self.make("report.md", "one\n")
        self.save(self.serve(), "report.md", "two\n")
        self.assertEqual(self.kept(), [])
        self.assertEqual([copy.read_bytes() for copy in self.backups_of()], [b"one\n"])

    def test_a_program_named_in_the_configuration_makes_it_a_copy(self):
        self.init()
        self.git("config", "hook.mine.event", "reference-transaction")
        self.git("config", "hook.mine.command", "touch ran")
        self.make("report.md", "one\n")
        core = self.serve()
        self.save(core, "report.md", "two\n")
        self.assertEqual(self.kept(), [])
        self.assertEqual([copy.read_bytes() for copy in self.backups_of()], [b"one\n"])
        self.assertFalse((self.root / "ran").exists())
        self.assertIsNone(self.versions(core)["keeps"]["branch"])

    def test_a_failure_leaves_no_report_in_the_repository(self):
        self.init()
        self.make("report.md", "one\n")
        spot = branch.look(self.root)
        self.assertIsNone(branch._import(spot, b"nonsense\n"))
        self.assertEqual(list((self.root / ".git").glob("fast_import_crash*")), [])
        self.assertIsNone(branch.name_in(spot, self.root / "GIT~1" / "a.md"))

    def test_the_persons_own_archive_keeps_its_versions_itself(self):
        """Its working folder has a new name each time, so a repository around it would hold versions that nobody finds."""
        import zipfile

        from pdfmd_mdz import workspace
        from test_serve_history_keep import serve_core

        self.git("init", "-q", folder=self.base)
        archive = self.base / "book.mdz"
        with zipfile.ZipFile(archive, "w") as made:
            made.writestr("report.md", "one\n")
        space = workspace.open_archive(archive, self.base / "data" / "pdfmd" / "studio" / "mdz")
        self.addCleanup(space.unlock)
        space.enter()
        core = serve_core(space.folder, archive=space)
        self.addCleanup(core.close)
        self.assertEqual(core.handle("PUT", "/api/mdz", {"editing": True})[0], 200)
        self.save(core, "report.md", "two\n")
        self.assertEqual([copy.read_bytes() for copy in self.backups_of(space.folder)], [b"one\n"])
        self.assertEqual(self.git("for-each-ref", folder=self.base), "")
        self.assertIsNone(self.versions(core)["keeps"]["branch"])

    def test_a_folder_opened_with_other_capitals(self):
        self.init()
        self.make("Kap/report.md", "one\n")
        if not (self.root / "KAP" / "report.md").exists():
            self.skipTest("this disk tells capitals apart")
        spot = branch.look(self.root)
        self.assertEqual(branch.name_in(spot, self.root / "KAP" / "REPORT.md"), "Kap/report.md")
        self.save(self.serve(), "KAP/report.md", "two\n")
        self.assertEqual(self.at(f"{REF}:Kap/report.md"), b"one\n")

    def test_a_wrong_setting_costs_one_file_its_version(self):
        from pdfmd_serve.history import prepare_build

        self.make("report.md", "# A\n")
        self.make("ch.md", "---\npdfmd-options:\n  backup:\n    keep: abc\n---\n\nx\n")
        self.init()
        core = self.serve()
        with mock.patch.object(core, "pdf_of", return_value=(None, [self.root / "ch.md"])):
            keeps, version = prepare_build(core, self.root / "report.md")
        self.assertEqual(keeps["failed"]["code"], "backup_setting")
        self.assertTrue(version.startswith("history:"), version)
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", REF).split(), ["report.md"])

    def test_a_branch_of_the_persons_own_is_not_added_to(self):
        for name, copies in (("pdfmd-history", 0), ("pdfmd/history", 1)):
            with self.subTest(name):
                if not (self.root / ".git").exists():
                    self.init()
                    self.make("report.md", "one\n")
                    self.commit()
                else:
                    self.git("update-ref", "-d", REF)
                self.git("branch", name)
                before = self.git("rev-parse", name)
                self.make("report.md", f"{name}\n")
                self.save(self.serve(), "report.md", "two\n")
                self.assertEqual(self.git("rev-parse", name), before)
                self.assertEqual(len(self.backups_of()), copies)

    def test_the_top_of_a_disk(self):
        with mock.patch("os.path.ismount", return_value=True):
            self.assertEqual(branch.why_not_begin(self.root), "place")


class WhatGoesIn(Repository):
    def test_pictures_and_settings_go_in_and_others_do_not(self):
        self.init()
        self.make(".gitignore", "secret.png\n")
        self.make("report.md", "![a](images/a%20b.png) ![s](secret.png) ![big](big.png) ![w](https://example.org/w.png)\n\n<img src='h.gif'> [data](data.zip)\n\n![[embed.webp]]\n")
        for name in ("images/a b.png", "secret.png", "h.gif", "embed.webp", "data.zip", "unused.png"):
            self.make(name, PNG)
        self.make("big.png", PNG * 5000)
        self.make("metadata.yaml", "title: T\n")
        self.write_config("options:\n  history-picture-mb: 1\n")
        core = self.serve()
        first = self.save(core, "report.md", "two ![big](big.png)\n")["warning"]
        self.assertEqual(first["kind"], "branch")
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", REF).splitlines(),
                         ["embed.webp", "h.gif", "images/a b.png", "metadata.yaml", "report.md"])
        self.assertEqual(self.at(f"{REF}:images/a b.png"), PNG)
        second = self.save(self.serve(), "report.md", "three ![big](big.png)\n", T0 + timedelta(hours=1))["warning"]
        self.assertEqual((second["kind"], second["file"], second["limit"]), ("picture", "big.png", "1"))
        self.assertIsNone(self.save(self.serve(), "report.md", "four\n", T0 + timedelta(hours=2))["warning"], "said once")

    def test_the_size_of_pictures_is_a_setting(self):
        for number, there in (("0", False), ("-1", True)):
            with self.subTest(number):
                self.root = self.base / f"size{number}"                       # a new folder: Windows does not delete git's write-protected files
                self.root.mkdir()
                self.init()
                self.make("report.md", "![a](a.png)\n")
                self.make("a.png", PNG)
                self.write_config(f"options:\n  history-picture-mb: {number}\n")
                self.save(self.serve(), "report.md", "two\n")
                self.assertEqual("a.png" in self.git("ls-tree", "-r", "--name-only", REF), there)

    def test_a_changed_picture_is_new_and_an_old_one_comes_back(self):
        self.init()
        self.make("report.md", "one ![a](a.png)\n")
        self.make("a.png", PNG)
        self.save(self.serve(), "report.md", "two ![a](a.png)\n")
        self.make("a.png", PNG + b"more")
        self.save(self.serve(), "report.md", "three ![a](a.png)\n", T0 + timedelta(hours=1))
        self.assertEqual(self.at(f"{REF}:a.png"), PNG + b"more")
        self.assertEqual(self.at(f"{REF}~1:a.png"), PNG)

    @unittest.skipUnless(can_symlink(), "needs links")
    def test_nothing_from_outside_the_repository(self):
        self.init()
        (self.base / "out.png").write_bytes(b"private")
        (self.root / "link.png").symlink_to(self.base / "out.png")
        self.make("report.md", "![a](link.png) ![b](../out.png) ![c](.git/x.png) ![d](.GIT/x.png)\n")
        self.make(".git/x.png", PNG)
        self.save(self.serve(), "report.md", "two\n")
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", REF), "report.md\n")

    def test_an_ignored_text_gets_a_copy(self):
        self.init()
        self.make(".gitignore", "*.md\n")
        self.make("report.md", "one\n")
        keeps = self.save(self.serve(), "report.md", "two\n")
        self.assertIsNone(keeps["failed"])
        self.assertEqual(self.kept(), [])
        self.assertEqual(len(self.backups_of()), 1)

    def test_names_of_every_kind(self):
        self.init()
        names = ["мой отчёт.md", "it's a [b] {c}, #d.md", "-n.md", "sub dir/ünï.md"]
        if os.name != "nt":
            names += ['quo"te\\back.md', "tab\there.md", ":(top)x.md"]
        for name in names:
            with self.subTest(name):
                path = self.make(name, "one\n")
                kept = branch.keep(path, {path: b"one\n"}, [], f"{name}\n\nsecond: before a save", T0)
                self.assertTrue(kept.made)
                self.assertEqual([item.full for item in branch.log(path)], [kept.commit])
                self.assertEqual(branch.show_bytes(path, kept.commit), b"one\n")
        self.git("fsck", "--strict")

    def test_a_document_in_a_folder_of_the_repository_and_one_without_a_commit(self):
        self.init()
        folder = self.root / "deep" / "er"
        folder.mkdir(parents=True)
        (folder / "report.md").write_bytes(b"one\n")
        core = self.serve(folder)
        self.save(core, "report.md", "two\n")
        self.assertEqual(self.at(f"{REF}:deep/er/report.md"), b"one\n")
        self.assertEqual(self.text(core, self.versions(core)["versions"][0]["id"]), "one\n")

    def test_a_repository_with_sha256(self):
        if subprocess.run([GIT, "init", "-q", "--object-format=sha256"], cwd=self.root, capture_output=True).returncode:
            self.skipTest("this git has no SHA-256 repositories")
        self.make("report.md", "one\n")
        core = self.serve()
        self.save(core, "report.md", "two\n")
        with mock.patch("pdfmd_history.keep._now", return_value=T0 + timedelta(hours=1)):
            self.assertTrue(core.handle("POST", "/api/history", {"path": "report.md"})[1]["kept"])
            self.assertFalse(core.handle("POST", "/api/history", {"path": "report.md"})[1]["kept"])
        self.assertEqual([self.text(core, item["id"]) for item in self.versions(core)["versions"]], ["two\n", "one\n"])


class When(Repository):
    def test_the_minutes_count_from_the_newest_version(self):
        self.init()
        self.make("report.md", "0\n")
        for minutes, count in ((0, 1), (5, 1), (16, 2), (20, 2), (32, 3)):
            for core in (self.serve(), self.serve()):            # another window, and one that was just opened
                self.save(core, "report.md", f"{minutes} {id(core)}\n", T0 + timedelta(minutes=minutes))
            self.assertEqual(len(self.kept()), count, minutes)

    def test_a_window_does_not_ask_git_again_before_the_time(self):
        self.init()
        self.make("report.md", "0\n")
        core = self.serve()
        self.save(core, "report.md", "1\n")
        with mock.patch.object(git.subprocess, "run", side_effect=AssertionError("git was started")):
            self.save(core, "report.md", "2\n", T0 + timedelta(minutes=5))

    def test_the_settings_turn_it_off(self):
        self.init()
        self.make("report.md", "one\n")
        self.write_config("options:\n  history-git: off\n")
        self.save(self.serve(), "report.md", "two\n")
        self.assertEqual((self.kept(), len(self.backups_of())), ([], 1))
        self.write_config("options:\n  history-minutes: 0\n")
        self.save(self.serve(), "report.md", "three\n", T0 + timedelta(hours=1))
        self.write_config("")
        self.make("report.yaml", "pdfmd-options: {backup: {keep: 0}}\n")
        self.save(self.serve(), "report.md", "four\n", T0 + timedelta(hours=2))
        self.assertEqual((self.kept(), len(self.backups_of())), ([], 1))

    def test_the_limit_of_the_copies_is_not_one_of_the_commits(self):
        self.init()
        self.make("report.md", "0\n")
        self.write_config("options:\n  history-keep: 2\n  history-minutes: -1\n")
        core = self.serve()
        for number in range(1, 6):
            self.save(core, "report.md", f"{number}\n", T0 + timedelta(seconds=number))
        self.assertEqual(len(self.kept()), 5)

    def test_a_build_makes_one_version_of_the_document_and_its_parts(self):
        self.init()
        self.make("report.md", "---\ntitle: Book\npdfmd-options:\n  parts: auto\n---\n")
        self.make("parts/01-a.md", "# A\n")
        self.make("parts/02-b.md", "# B\n")
        core = self.serve(fake_build=True)
        with mock.patch("pdfmd_history.keep._now", return_value=T0):
            status, answer = core.handle("POST", "/api/build", {"file": "report.md"})
        self.assertEqual(status, 202, answer)
        list(core.find_job(answer["job"]).events())
        self.assertEqual(self.kept(), ["report.md: before a build"])
        self.assertEqual(self.git("ls-tree", "-r", "--name-only", REF).splitlines(), ["parts/01-a.md", "parts/02-b.md", "report.md"])
        self.assertEqual(self.backups_of(), [])
        self.assertEqual(self.versions(core, "parts/01-a.md")["versions"][0]["source"], "history")

    def test_two_that_keep_at_once_lose_nothing(self):
        self.init()
        paths = [self.make(f"{number}.md", f"{number}\n") for number in range(6)]
        gate, found = threading.Barrier(len(paths)), {}

        def run(path):
            gate.wait()
            found[path] = branch.keep(path, {path: path.read_bytes()}, [], path.name, T0)
        threads = [threading.Thread(target=run, args=(path,)) for path in paths]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for path in paths:
            if found[path] is None:                      # git refused (the branch was being written): a copy would be made, never a lost version said to be kept
                continue
            self.assertEqual(branch.show_bytes(path, found[path].commit), path.read_bytes())
            self.assertEqual([item.full for item in branch.log(path)], [found[path].commit])
        self.assertTrue(any(found.values()))


class ThroughTheWindow(Repository):
    def test_list_text_name_and_restore(self):
        self.init()
        self.make("report.md", "# A\n\none\n")
        self.commit("first of mine")
        core = self.serve()
        self.save(core, "report.md", "# A\n\ntwo\n")
        self.save(self.serve(), "report.md", "# A\n\nthree\n", T0 + timedelta(hours=1))
        answer = self.versions(core)
        newest = answer["versions"][0]
        self.assertEqual((newest["source"], newest["title"], newest["change"]["what"]), ("history", None, "changed"))
        self.assertEqual(self.text(core, newest["id"]), "# A\n\ntwo\n")
        self.assertEqual((answer["keeps"]["git"], answer["keeps"]["branch"], answer["keeps"]["offerGit"]), (True, "pdfmd/history", False))
        status, named = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": newest["id"], "name": "Sent"})
        self.assertEqual((status, named["version"]["title"]), (200, "Sent"))
        status, now = core.handle("PUT", "/api/history/name", {"path": "report.md", "id": "now", "name": "Now"})
        self.assertEqual((status, now["version"]["title"], now["version"]["source"]), (200, "Now", "history"))
        self.assertEqual([item["title"] for item in self.versions(core)["versions"]][:2], ["Now", "Sent"])

    def test_the_text_of_the_window_is_kept_first(self):
        self.init()
        self.make("report.md", "one\n")
        core = self.serve()
        status, answer = core.handle("POST", "/api/history", {"path": "report.md", "text": "typed\n"})
        self.assertEqual((status, answer["kept"], answer["version"]["source"]), (200, True, "history"))
        self.assertEqual(self.text(core, answer["version"]["id"]), "typed\n")
        self.assertEqual((self.root / "report.md").read_bytes(), b"one\n")

    def test_the_terminal_shows_and_restores_it(self):
        self.init()
        document = self.make("report.md", "one\n")
        self.save(self.serve(), "report.md", "two\n")
        self.assertRegex(self.pdfmd("--history", str(document)), r"kept +[0-9a-f]{7}  report.md: before a save")
        commit = branch.log(document)[0].full
        self.pdfmd("--history-restore", commit[:10], str(document))
        self.assertEqual(document.read_bytes(), b"one\n")

    def test_the_terminal_keeps_the_line_ends(self):
        """It wrote those of the system: git showed every line as changed."""
        self.init()
        for end in ("\n", "\r\n"):
            with self.subTest(end):
                document = self.make("report.md", f"one{end}more{end}")
                self.commit()
                document.write_bytes(f"two{end}more{end}".encode())
                self.pdfmd("--history-restore", self.git("rev-parse", "--short=10", "HEAD").strip(), str(document))
                self.assertEqual(document.read_bytes(), f"one{end}more{end}".encode())

    def test_the_copies_from_before_stay_in_the_list(self):
        self.make("report.md", "one\n")
        self.save(self.serve(), "report.md", "two\n")
        self.init()
        self.save(self.serve(), "report.md", "three\n", T0 + timedelta(hours=1))
        self.assertEqual([item["source"] for item in self.versions(self.serve())["versions"]], ["history", "copy"])

    def test_a_held_archive_starts_no_git(self):
        self.init()
        path = self.make("report.md", "one\n")
        with mock.patch.dict(os.environ, {HELD: str(self.root)}), mock.patch("pdfmd_mdz.asks_no_git", return_value=True), \
                mock.patch.object(git.subprocess, "run", side_effect=AssertionError("git was started")):
            self.assertIsNone(branch.keep(path, {path: b"one\n"}, [], "x", T0))
            self.assertEqual(branch.log(path), [])


class StartingARepository(Repository):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(branch, "in_cloud", wraps=branch.in_cloud)
        self.cloud = patch.start()
        self.addCleanup(patch.stop)

    def test_it_is_offered_and_starts_only_when_asked(self):
        self.make("report.md", "one\n")
        core = self.serve()
        keeps = self.versions(core)["keeps"]
        self.assertEqual((keeps["git"], keeps["branch"], keeps["offerGit"]), (False, None, True))
        self.assertFalse((self.root / ".git").exists())
        status, answer = core.handle("POST", "/api/history/git", {"path": "report.md"})
        self.assertEqual((status, answer["kept"], answer["version"]["source"]), (200, True, "history"), answer)
        self.assertEqual(answer["keeps"]["warning"]["kind"], "branch")
        self.assertEqual(self.git("status", "--porcelain"), "?? report.md\n")
        self.assertNotEqual(subprocess.run([GIT, "rev-parse", "--verify", "-q", "HEAD"], cwd=self.root, capture_output=True).returncode, 0, "no commit of the person's")
        status, answer = core.handle("POST", "/api/history/git", {"path": "report.md"})
        self.assertEqual((status, answer["code"]), (409, "there"))

    def test_where_it_is_not_offered(self):
        self.make("report.md", "one\n")
        for reason, change in (("cloud", mock.patch.object(branch, "in_cloud", return_value=True)), ("no_git", mock.patch.object(git, "_find_git", return_value=None)),
                               ("place", mock.patch.object(Path, "home", return_value=self.root)), ("place", mock.patch.object(Path, "home", return_value=self.root / "below"))):
            with self.subTest(reason), change:
                core = self.serve()
                self.assertFalse(self.versions(core)["keeps"]["offerGit"])
                self.assertEqual(core.handle("POST", "/api/history/git", {"path": "report.md"})[1]["code"], reason)
        self.write_config("options:\n  history-git: off\n")
        self.assertEqual(self.serve().handle("POST", "/api/history/git", {"path": "report.md"})[1]["code"], "off")
        self.assertFalse((self.root / ".git").exists())

    def test_folders_that_a_cloud_carries(self):
        for name in ("OneDrive - School", "Dropbox", "Dropbox (Personal)", "Google Drive", "GoogleDrive-me@example.org", "iCloudDrive", "CloudStorage", "Mobile Documents"):
            folder = self.base / name / "x"
            folder.mkdir(parents=True)
            self.assertTrue(branch.in_cloud(folder), name)
        with mock.patch.dict(os.environ, {"OneDrive": str(self.root)}):
            self.assertTrue(branch.in_cloud(self.root))
        for name in ("Boxes", "Dropboxes", "notes", "onedriver"):
            folder = self.base / name
            folder.mkdir()
            self.assertFalse(branch.in_cloud(folder), name)

    @unittest.skipUnless(sys.platform == "darwin", "a mark of macOS")
    def test_documents_in_icloud(self):
        folder, mark = self.root / "deep", b": com.apple.file-provider-domain-id\n"
        root = os.fsencode(self.root)
        for said, cloud in ((b"", False), (root + mark, True), (root + mark + root + b": com.apple.fileprovider.detached#B\n", False),
                            (root + b": com.apple.fileprovider.detached#B\n" + root + mark, False)):         # it was in iCloud once
            with self.subTest(said), mock.patch.object(branch.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, said, b"")):
                self.assertEqual(branch.in_cloud(folder), cloud)


if __name__ == "__main__":
    unittest.main()
