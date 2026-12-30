"""History reading: change summary, safe git access, `GET /api/history` and `/api/history/text`,
and `pdfmd --history FILE --json`."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)
from env_support import can_symlink  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

import pdfmd  # noqa: E402
from pdfmd_serve import API_VERSION, Core  # noqa: E402
from pdfmd_serve.commands import serve_core  # noqa: E402

GIT = shutil.which("git")
ISO_OFFSET_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2}|Z)$")


def make(directory: Path, name: str, text: str | bytes) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_bytes(text.encode("utf-8"))           # no \r\n on Windows
    return path


def scratch_git_env(base: Path) -> dict[str, str]:
    """Environment for git subprocesses that never reads or writes the machine's own git settings."""
    home = base / "home"
    xdg = base / "xdg"
    home.mkdir(parents=True, exist_ok=True)
    xdg.mkdir(parents=True, exist_ok=True)
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in ("PDFMD_MDZ_HELD", "PDFMD_MDZ_FOREIGN")
    }
    env.update({
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "APPDATA": str(xdg),
        "XDG_DATA_HOME": str(base / "data"),
        "LOCALAPPDATA": str(base / "data"),
        "XDG_CACHE_HOME": str(base / "cache"),
        "PDFMD_CONFIG": "",
        "PDFMD_NO_PROMPT": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        "GIT_AUTHOR_NAME": "Secret Author Name",
        "GIT_AUTHOR_EMAIL": "secret.author@example.invalid",
        "GIT_COMMITTER_NAME": "Secret Author Name",
        "GIT_COMMITTER_EMAIL": "secret.author@example.invalid",
    })
    return env


def git_run(folder: Path, env: dict[str, str], *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    full_env = {**env, **(extra_env or {})}
    return subprocess.run(
        [GIT, "-C", str(folder), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=full_env,
    )


class ChangeSummary(unittest.TestCase):
    """Pure change-summary function table."""

    def test_table_of_markdown_changes(self):
        from pdfmd_history.change import summarize_change

        cases = [
            (
                "first version",
                None,
                "# Intro\n\nHello.\n",
                {"what": "first", "heading": None},
            ),
            (
                "identical text",
                "# Intro\n\nHello.\n",
                "# Intro\n\nHello.\n",
                {"what": "same", "heading": None},
            ),
            (
                "same text with Windows line endings",
                "# Intro\n\nHello.\n",
                "# Intro\r\n\r\nHello.\r\n",
                {"what": "same", "heading": None},
            ),
            (
                "new ATX heading added",
                "# Intro\n\nHello.\n",
                "# Intro\n\nHello.\n\n## Methods\n\nSteps.\n",
                {"what": "added", "heading": "Methods"},
            ),
            (
                "new Setext heading added",
                "Intro\n=====\n\nHello.\n",
                "Intro\n=====\n\nHello.\n\nResults\n-------\n\nNumbers.\n",
                {"what": "added", "heading": "Results"},
            ),
            (
                "ATX heading deleted",
                "# Intro\n\nHello.\n\n## Appendix\n\nExtra.\n",
                "# Intro\n\nHello.\n",
                {"what": "deleted", "heading": "Appendix"},
            ),
            (
                "Setext heading deleted",
                "Intro\n=====\n\nHello.\n\nNotes\n-----\n\nExtra.\n",
                "Intro\n=====\n\nHello.\n",
                {"what": "deleted", "heading": "Notes"},
            ),
            (
                "largest change picks the right section",
                "# Intro\n\nShort.\n\n## Methods\n\nOld.\n",
                "# Intro\n\nShort!\n\n## Methods\n\nMuch longer rewritten description of the whole procedure and measurements.\n",
                {"what": "changed", "heading": "Methods"},
            ),
            (
                "largest change under Setext heading",
                "Overview\n========\n\nOne.\n\nAnalysis\n--------\n\nTwo.\n",
                "Overview\n========\n\nOne.\n\nAnalysis\n--------\n\nTwo, expanded with many details.\n",
                {"what": "changed", "heading": "Analysis"},
            ),
            (
                "front matter title changed",
                "---\ntitle: Old Title\n---\n\n# Intro\n\nBody.\n",
                "---\ntitle: New Title\n---\n\n# Intro\n\nBody.\n",
                {"what": "title", "heading": None},
            ),
            (
                "single top H1 title changed",
                "# Old Title\n\n## Methods\n\nBody.\n",
                "# New Title\n\n## Methods\n\nBody.\n",
                {"what": "title", "heading": None},
            ),
            (
                "no headings in document",
                "First paragraph.\n",
                "First paragraph, edited.\n",
                {"what": "changed", "heading": None},
            ),
            (
                "change before first heading",
                "Preamble.\n\n# Intro\n\nBody.\n",
                "Preamble rewritten with more text.\n\n# Intro\n\nBody.\n",
                {"what": "changed", "heading": None},
            ),
            (
                "heading inside backtick code fence ignored",
                "# Methods\n\nText.\n",
                "# Methods\n\nText.\n\n```python\n# Fake Heading\n```\n",
                {"what": "changed", "heading": "Methods"},
            ),
            (
                "heading inside tilde code fence ignored",
                "# Methods\n\nText.\n",
                "# Methods\n\nText.\n\n~~~\n## Not a heading\n~~~\n",
                {"what": "changed", "heading": "Methods"},
            ),
            (
                "heading inside multiline HTML comment ignored",
                "# Methods\n\nText.\n",
                "# Methods\n\nText.\n\n<!--\n## Commented Heading\n-->\n",
                {"what": "changed", "heading": "Methods"},
            ),
            (
                "heading inside single-line HTML comment ignored",
                "# Methods\n\nText.\n",
                "# Methods\n\n<!-- ## Hidden -->\nText.\n",
                {"what": "changed", "heading": "Methods"},
            ),
            (
                "hash comment inside YAML front matter ignored",
                "---\ntitle: Report\n---\n\n# Intro\n\nText.\n",
                "---\ntitle: Report\n# Not a heading\ndate: 2026-10-01\n---\n\n# Intro\n\nText.\n",
                {"what": "changed", "heading": None},
            ),
            (
                "thematic break after blank line is not a Setext heading",
                "# Intro\n\nParagraph.\n",
                "# Intro\n\nParagraph.\n\n---\n\nMore text.\n",
                {"what": "changed", "heading": "Intro"},
            ),
            (
                "Windows CRLF with front matter and Setext headings",
                "---\r\ntitle: T\r\n---\r\n\r\nIntro\r\n-----\r\n\r\nOld.\r\n",
                "---\r\ntitle: T\r\n---\r\n\r\nIntro\r\n-----\r\n\r\nNew text.\r\n",
                {"what": "changed", "heading": "Intro"},
            ),
        ]
        for label, before, after, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(summarize_change(before, after), expected)

    def test_the_attributes_of_a_heading_are_not_shown(self):
        from pdfmd_history.change import summarize_change

        self.assertEqual(summarize_change("# A\n", "# A\n\n## Methods {#m .unnumbered}\n")["heading"], "Methods")

    def test_a_line_full_of_comment_openings_is_read_in_one_pass(self):
        from pdfmd_history.change import scan_structure, summarize_change

        self.assertEqual(scan_structure("a <!-- b --> c <!--\n# no\n--> d\n# Yes\n").headings[0].title, "Yes")
        text = "<!-- " * 200_000                     # with a search for every opening's end this took many minutes
        self.assertEqual(summarize_change(text, text + "x")["what"], "changed")


@unittest.skipUnless(GIT, "needs git")
class ManyCommits(unittest.TestCase):
    """What a file held at its commits, from one running git."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pdfmd-hist-many-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "proj"
        self.root.mkdir()
        self.env = scratch_git_env(self.base)
        patched = mock.patch.dict(os.environ, self.env)
        patched.start()
        self.addCleanup(patched.stop)
        git_run(self.root, self.env, "init", "-q")

    def commit(self, message: str, *options: str) -> None:
        git_run(self.root, self.env, "add", "-A")
        git_run(self.root, self.env, *options, "commit", "-q", "-m", message)

    def test_a_renamed_file_is_read_with_few_starts_and_as_git_show_does(self):
        from pdfmd_history import git, listing

        old, new = self.root / "old name \u00e9.md", self.root / "a.md"
        for number in range(6):
            make(self.root, old.name, f"# A\r\n\nold {number}\n")
            self.commit(f"old {number}")
        old.rename(new)
        self.commit("renamed")
        for number in range(6):
            make(self.root, new.name, f"# A\n\nnew {number}\n".encode() + b"\xff" * (number == 2))
            self.commit(f"new {number}")
        commits = git.log(new)
        self.assertEqual(len(commits), 13)
        with git.Contents() as contents:
            for commit in commits:
                read = contents.read(new, commit.full)
                self.assertIsNotNone(read)
                self.assertEqual(read, git.show_bytes(new, commit.full))
            self.assertIsNone(contents.read(new, "0" * 40))
            self.assertEqual(contents.read(new, commits[0].full), git.show_bytes(new, commits[0].full))
            process = contents._process
        self.assertIsNotNone(process.returncode)                   # nothing goes on running
        with mock.patch.object(git.subprocess, "run", wraps=subprocess.run) as starts:
            versions, _, _ = listing.list_history(new, [], limit=50)
        self.assertEqual(len(versions), 13)
        self.assertLess(starts.call_count, len(commits) + 7)       # a fixed number (the branch of the kept versions, the worktrees and git's own hooks are asked for too), not some for each commit

    @unittest.skipIf(os.name == "nt", "a shell script stands for git")
    def test_a_git_that_does_not_answer_is_stopped(self):
        from pdfmd_history import git

        make(self.root, "a.md", "# A\n")
        self.commit("one")
        full = git.log(self.root / "a.md")[0].full
        stuck = make(self.base, "git", f'#!/bin/sh\ncase "$*" in *cat-file*) exec sleep 60;; esac\nexec "{GIT}" "$@"\n')
        stuck.chmod(0o755)
        names = git._names(self.root / "a.md")               # asked before the short limit: on a busy computer an honest git needs more than a second
        with mock.patch.object(git, "_find_git", return_value=str(stuck)), mock.patch.object(git, "GIT_TIMEOUT", 1), \
                mock.patch.object(git, "_names", return_value=names), git.Contents() as contents:
            self.assertIsNone(contents.read(self.root / "a.md", full))
            self.assertIsNone(contents._process)

    @unittest.skipIf(os.name == "nt", "a shell script stands for the signature program")
    def test_a_repository_starts_no_program_of_its_own(self):
        from pdfmd_history import git, listing

        ran = self.base / "ran"
        # As a signature program (its first word is an option) it reads what git sends: git calls it a failure when it ends before that is written.
        program = make(self.base, "program", f'#!/bin/sh\necho x >> "{ran}"\ncase "$1" in --*) cat > /dev/null;; esac\necho "[GNUPG:] SIG_CREATED " >&2\necho "-----BEGIN PGP SIGNATURE-----"\necho\necho "-----END PGP SIGNATURE-----"\n')
        program.chmod(0o755)
        make(self.root, "a.md", "# A\n")
        self.commit("signed", "-c", f"gpg.program={program}", "-c", "commit.gpgsign=true", "-c", "user.signingkey=x")
        self.assertTrue(ran.is_file())
        for name, value in (("gpg.program", str(program)), ("log.showSignature", "true"), ("core.fsmonitor", str(program)), ("core.pager", str(program))):
            git_run(self.root, self.env, "config", name, value)
        ran.unlink()
        git_run(self.root, self.env, "log", "-1", "--", "a.md")
        self.assertTrue(ran.is_file(), "git itself starts the program here")
        ran.unlink()
        versions, _, _ = listing.list_history(self.root / "a.md", [], limit=5)
        self.assertEqual([version["title"] for version in versions], ["signed"])
        git.show(self.root / "a.md", "HEAD")
        self.assertFalse(ran.exists())


class GitSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pdfmd-hist-git-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "proj"
        self.root.mkdir()
        self.doc = make(self.root, "report.md", "# Title\n\nBody.\n")

    def test_git_is_not_started_outside_a_repository(self):
        from pdfmd_history import git

        with mock.patch("pdfmd_history.git.subprocess.run") as run_mock:
            self.assertFalse(git.in_repository(self.root))
            self.assertIsNone(git.tracked_name(self.doc))
            self.assertEqual(git.log(self.doc), [])
            run_mock.assert_not_called()

    def test_git_runs_without_prompt_or_pager_and_with_timeout(self):
        from pdfmd_history import git

        (self.root / ".git").mkdir()
        fake = subprocess.CompletedProcess(["git"], 0, stdout="true\n", stderr="")
        with mock.patch("pdfmd_history.git._find_git", return_value="/usr/local/bin/git"), \
                mock.patch("pdfmd_history.git.subprocess.run", return_value=fake) as run_mock:
            self.assertTrue(git.in_repository(self.root))
            args, kwargs = run_mock.call_args
            self.assertIn("--no-pager", args[0])
            self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)
            self.assertEqual(kwargs["env"].get("GIT_TERMINAL_PROMPT"), "0")
            self.assertEqual(kwargs["env"].get("GIT_PAGER"), "cat")
            self.assertGreater(kwargs.get("timeout", 0), 0)

    def test_macos_clt_stub_is_never_launched_without_apple_tools(self):
        from pdfmd_history import git

        (self.root / ".git").mkdir()
        with mock.patch("sys.platform", "darwin"), \
                mock.patch.object(git, "_TOOLS_THERE", set()), \
                mock.patch("pdfmd_engines.tools.sys.platform", "darwin"), \
                mock.patch("pdfmd_engines.tools.macos_clt_installed", return_value=False), \
                mock.patch("pdfmd.which", return_value="/usr/bin/git"), \
                mock.patch("pdfmd_history.git.subprocess.run") as run_mock:
            self.assertIsNone(git._find_git())
            self.assertEqual(git.log(self.doc), [])
            run_mock.assert_not_called()

    def test_history_git_timeout_zero_disables_git(self):
        from pdfmd_history import git

        (self.root / ".git").mkdir()
        with mock.patch("pdfmd.config_options", return_value={"history-git-timeout": 0}), \
                mock.patch("pdfmd_history.git.subprocess.run") as run_mock:
            self.assertEqual(git.log(self.doc), [])
            run_mock.assert_not_called()


class ServeHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pdfmd-serve-hist-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "proj"
        self.root.mkdir()
        self.env = scratch_git_env(self.base)
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        self.doc = make(self.root, "report.md", "---\ntitle: Draft\n---\n\n# Intro\n\nNow.\n")

    def make_core(self, **kwargs):
        return Core(self.root, **kwargs)

    def test_basic_list_and_text_endpoint_shape(self):
        make(self.root, ".backups/report.20261001-090000.md.bak", "---\ntitle: Draft\n---\n\n# Intro\n\nOne.\n")
        make(self.root, ".backups/report.20261002-100000.md.bak", "---\ntitle: Draft\n---\n\n# Intro\n\nOne.\n\n## Methods\n\nTwo.\n")
        make(self.root, ".backups/report.hst",
             "# pdfmd history of report.md\n"
             "2026-10-03 11:00:00 | compiled | with pdfmd v3.36.0 | out=report.pdf\n"
             "2026-10-02 10:00:02 | compiled | with pdfmd v3.36.0 | out=report.pdf\n")
        core = self.make_core()
        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["api"], API_VERSION)
        self.assertEqual(answer["path"], "report.md")
        self.assertIn("keeps", answer)
        self.assertEqual(set(answer["keeps"]), {"copies", "keep", "git", "branch", "offerGit", "minutes", "beforeBuild", "automatic", "failed"})
        self.assertFalse(answer["keeps"]["git"])
        versions = answer["versions"]
        self.assertEqual([v["source"] for v in versions], ["build", "copy", "copy"])
        for v in versions:
            self.assertRegex(v["when"], ISO_OFFSET_RE)
            self.assertFalse(v["id"].isdigit(), f"id must not be a list index: {v['id']!r}")
            self.assertNotIn(str(self.root), json.dumps(v))
        # Standalone build entry
        self.assertFalse(versions[0]["text"])
        self.assertIsNone(versions[0]["title"])
        self.assertEqual(versions[0]["build"], {"ok": True, "engine": None, "pdf": "report.pdf"})
        self.assertIsNone(versions[0]["change"])
        # Copy carrying a build
        self.assertTrue(versions[1]["text"])
        self.assertEqual(versions[1]["build"], {"ok": True, "engine": None, "pdf": "report.pdf"})
        self.assertEqual(versions[1]["change"], {"what": "added", "heading": "Methods"})
        # First copy
        self.assertTrue(versions[2]["text"])
        self.assertIsNone(versions[2]["build"])
        self.assertEqual(versions[2]["change"], {"what": "first", "heading": None})

        # Stable IDs across calls
        _, second = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual([v["id"] for v in second["versions"]], [v["id"] for v in versions])

        # Text endpoint
        st, txt = core.handle("GET", "/api/history/text?" + urlencode({"path": "report.md", "id": versions[1]["id"]}))
        self.assertEqual(st, 200, txt)
        self.assertIn("## Methods", txt["text"])

        # Version without text -> 410 with a sentence
        st, gone = core.handle("GET", "/api/history/text?" + urlencode({"path": "report.md", "id": versions[0]["id"]}))
        self.assertEqual(st, 410)
        self.assertTrue(gone["error"] and len(gone["error"]) > 10)

        # Unknown id -> 404
        st, missing = core.handle("GET", "/api/history/text?" + urlencode({"path": "report.md", "id": "copy:nonexistent"}))
        self.assertEqual(st, 404)

    def test_duplicate_copy_dropped_unless_it_carries_a_build_or_commit(self):
        make(self.root, ".backups/report.20261001-090000.md.bak", "# A\n\nOne.\n")
        make(self.root, ".backups/report.20261001-091000.md.bak", "# A\n\nOne.\n")      # identical plain copy -> dropped
        make(self.root, ".backups/report.20261001-092000.md.bak", "# A\n\nOne.\n")      # identical copy with build -> kept
        make(self.root, ".backups/report.hst",
             "2026-10-01 09:20:01 | compiled | with pdfmd v3.36.0 | out=report.pdf\n")
        core = self.make_core()
        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)
        versions = answer["versions"]
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[0]["change"], {"what": "same", "heading": None})
        self.assertIsNotNone(versions[0]["build"])
        self.assertEqual(versions[1]["change"], {"what": "first", "heading": None})

    def test_security_boundaries_and_reader_restriction(self):
        make(self.root, ".backups/report.20261001-090000.md.bak", "# A\n")
        core = self.make_core()
        for bad in ("../outside.md", "/etc/passwd", ".git/config", "missing.md"):
            expected = 404 if bad == "missing.md" else 403
            self.assertEqual(core.handle("GET", "/api/history?" + urlencode({"path": bad}))[0], expected, bad)
            self.assertEqual(core.handle("GET", "/api/history/text?" + urlencode({"path": bad, "id": "x"}))[0], expected, bad)

        if can_symlink():
            outside = self.base / "secret.md"
            outside.write_text("# Secret\n", encoding="utf-8")
            (self.root / "link.md").symlink_to(outside)
            self.assertEqual(core.handle("GET", "/api/history?path=link.md")[0], 403)
            # Symlink inside .backups pointing outside must never be listed or read
            (self.root / ".backups" / "report.20261002-090000.md.bak").symlink_to(outside)
            status, answer = core.handle("GET", "/api/history?path=report.md")
            self.assertEqual(status, 200)
            self.assertEqual(len(answer["versions"]), 1)
            self.assertEqual(
                core.handle("GET", "/api/history/text?" + urlencode({
                    "path": "report.md", "id": "copy:.backups/report.20261002-090000.md.bak"
                }))[0],
                404,
            )

        # Restricted PDF reader returns 403
        reader_core = self.make_core()
        reader_core.reader_file = "sample.pdf"
        self.assertEqual(reader_core.handle("GET", "/api/history?path=report.md")[0], 403)
        self.assertEqual(reader_core.handle("GET", "/api/history/text?path=report.md&id=x")[0], 403)

    @unittest.skipUnless(GIT, "needs git")
    def test_foreign_mdz_never_reads_its_own_git(self):
        from pdfmd_mdz import workspace

        # Build a tiny git repo and pack it into a foreign .mdz with a trap fsmonitor
        repo = self.base / "packed-repo"
        repo.mkdir()
        make(repo, "report.md", "# Packed\n\nText.\n")
        ran = self.base / "trap-ran"
        trap = self.base / "trap.sh"
        trap.write_text(f"#!/bin/sh\ntouch '{ran}'\n", encoding="utf-8")
        trap.chmod(0o755)
        git_run(repo, self.env, "init", "-q")
        git_run(repo, self.env, "add", "report.md")
        git_run(repo, self.env, "commit", "-qm", "initial")
        git_run(repo, self.env, "config", "core.fsmonitor", str(trap))

        archive = self.base / "stranger.mdz"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for item in repo.rglob("*"):
                if item.is_file():
                    zf.write(item, item.relative_to(repo).as_posix())

        place = self.base / "data" / "pdfmd" / "studio" / "mdz"
        space = workspace.open_archive(archive, place)
        self.addCleanup(space.unlock)
        space.enter()
        core = serve_core(space.folder, archive=space)
        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)
        self.assertFalse(answer["keeps"]["git"])
        self.assertEqual(answer["versions"], [])
        self.assertFalse(ran.exists(), "git inside a foreign .mdz must never be started")

    def test_broken_hst_unreadable_copy_non_utf8_and_crlf(self):
        # Broken .hst: bad date, garbage, and one valid entry
        make(self.root, ".backups/report.hst",
             "# comment\r\n"
             "garbage without pipes\r\n"
             "2026-99-99 99:99:99 | compiled | bad calendar date\r\n"
             "2026-10-01 08:00:00 | compiled | with pdfmd v3.36.0 | out=report.pdf\r\n")
        # Non-UTF-8 backup copy
        bad_utf8 = make(self.root, ".backups/report.20261002-090000.md.bak", b"# Caf\xe9\x80\xff\n")
        # CRLF copy
        make(self.root, ".backups/report.20261003-090000.md.bak", "# Intro\r\n\r\nWindows.\r\n")
        # Unreadable copy (simulated via permission error on read_bytes)
        unreadable = make(self.root, ".backups/report.20261004-090000.md.bak", "# Blocked\n")
        # Non-UTF-8 current document itself
        self.doc.write_bytes(b"Non UTF-8 current \xff\xfe\n")

        original_read_bytes = Path.read_bytes

        def guarded_read(path_self: Path):
            if path_self.resolve() == unreadable.resolve():
                raise PermissionError("denied")
            return original_read_bytes(path_self)

        core = self.make_core()
        with mock.patch.object(Path, "read_bytes", guarded_read):
            status, answer = core.handle("GET", "/api/history?path=report.md")
            self.assertEqual(status, 200, answer)
            by_id = {v["id"]: v for v in answer["versions"]}
            self.assertFalse(by_id["copy:.backups/report.20261004-090000.md.bak"]["text"])
            self.assertFalse(by_id["copy:.backups/report.20261002-090000.md.bak"]["text"])
            self.assertTrue(by_id["copy:.backups/report.20261003-090000.md.bak"]["text"])
            # Reading unreadable or non-UTF-8 copy returns 410
            for bad_copy in (unreadable.name, bad_utf8.name):
                st, err = core.handle("GET", "/api/history/text?" + urlencode({
                    "path": "report.md", "id": f"copy:.backups/{bad_copy}"
                }))
                self.assertEqual(st, 410, err)
            # Reading CRLF copy normalizes to LF
            st, txt = core.handle("GET", "/api/history/text?" + urlencode({
                "path": "report.md", "id": "copy:.backups/report.20261003-090000.md.bak"
            }))
            self.assertEqual(st, 200)
            self.assertEqual(txt["text"], "# Intro\n\nWindows.\n")

        # Binary non-UTF-8 .hst does not traceback either
        make(self.root, ".backups/report.hst", b"\xff\xfe\x80\x81")
        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)

    def test_two_versions_in_same_second_and_clock_back_on_copies(self):
        first = make(self.root, ".backups/report.20261005-120000.md.bak", "# Intro\n\nFirst.\n")
        second = make(self.root, ".backups/report.20261005-120000-2.md.bak", "# Intro\n\nFirst.\n\n## Added\n\nMore.\n")
        # Even if clock jumped back so -2 has an older mtime than base, -2 is still newer!
        os.utime(first, (1_760_000_200, 1_760_000_200))
        os.utime(second, (1_760_000_100, 1_760_000_100))
        core = self.make_core()
        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)
        versions = answer["versions"]
        self.assertEqual([v["id"] for v in versions], [
            "copy:.backups/report.20261005-120000-2.md.bak",
            "copy:.backups/report.20261005-120000.md.bak",
        ])
        self.assertEqual(versions[0]["change"], {"what": "added", "heading": "Added"})
        self.assertEqual(versions[1]["change"], {"what": "first", "heading": None})
        # Same-second .hst builds (two copies at 12:00:00 + a third build in the same second) and non-PDF out=
        make(self.root, ".backups/report.hst",
             "2026-10-05 12:00:00 | compiled | with pdfmd v3.36.2 | out=report.docx\n"
             "2026-10-05 12:00:00 | compiled | with pdfmd v3.36.1 | out=report.pdf\n"
             "2026-10-05 12:00:00 | compiled | with pdfmd v3.36.0 | out=report.pdf\n")
        status, hst_ans = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, hst_ans)
        self.assertEqual(len(hst_ans["versions"]), 3)  # two copies each carrying a build, plus one standalone build
        all_builds = [v["build"] for v in hst_ans["versions"] if v["build"] is not None]
        self.assertIn({"ok": True, "engine": None, "pdf": None}, all_builds)
        self.assertIn({"ok": True, "engine": None, "pdf": "report.pdf"}, all_builds)
        self.assertEqual(len({v["id"] for v in hst_ans["versions"]}), len(hst_ans["versions"]))

    @unittest.skipUnless(GIT, "needs git")
    def test_git_empty_repo_untracked_same_second_clock_back_and_non_utf8_commit(self):
        git_run(self.root, self.env, "init", "-q")
        core = self.make_core()
        # Repo without any commits yet
        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)
        self.assertTrue(answer["keeps"]["git"])
        self.assertEqual(answer["versions"], [])

        # Staged file in repo with no commits yet
        git_run(self.root, self.env, "add", "report.md")
        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["versions"], [])

        # Commit 1 at 12:00:00
        self.doc.write_text("# Intro\n\nCommit one.\n", encoding="utf-8")
        git_run(self.root, self.env, "add", "report.md")
        git_run(self.root, self.env, "commit", "-qm", "first commit",
                extra_env={"GIT_AUTHOR_DATE": "2026-10-05T12:00:00+00:00",
                           "GIT_COMMITTER_DATE": "2026-10-05T12:00:00+00:00"})

        # Commit 2 at the EXACT SAME SECOND (12:00:00)
        self.doc.write_text("# Intro\n\nCommit one.\n\n## Second\n\nAdded.\n", encoding="utf-8")
        git_run(self.root, self.env, "commit", "-qam", "same second commit",
                extra_env={"GIT_AUTHOR_DATE": "2026-10-05T12:00:00+00:00",
                           "GIT_COMMITTER_DATE": "2026-10-05T12:00:00+00:00"})

        # Commit 3 with CLOCK GONE BACK (11:00:00, one hour BEFORE Commit 2!)
        self.doc.write_text("# Intro\n\nCommit one.\n\n## Second\n\nAdded.\n\n## Third\n\nClock back.\n", encoding="utf-8")
        git_run(self.root, self.env, "commit", "-qam", "clock went back",
                extra_env={"GIT_AUTHOR_DATE": "2026-10-05T11:00:00+00:00",
                           "GIT_COMMITTER_DATE": "2026-10-05T11:00:00+00:00"})

        # Commit 4 with non-UTF-8 content
        self.doc.write_bytes(b"# Intro\n\nLatin1 caf\xe9\x80\xff.\n")
        git_run(self.root, self.env, "commit", "-qam", "non-utf8 commit",
                extra_env={"GIT_AUTHOR_DATE": "2026-10-05T13:00:00+00:00",
                           "GIT_COMMITTER_DATE": "2026-10-05T13:00:00+00:00"})

        status, answer = core.handle("GET", "/api/history?path=report.md")
        self.assertEqual(status, 200, answer)
        raw = json.dumps(answer)
        self.assertNotIn("Secret Author Name", raw)
        self.assertNotIn("secret.author@example.invalid", raw)
        self.assertNotIn(str(self.root), raw)

        versions = answer["versions"]
        self.assertEqual([v["title"] for v in versions], [
            "non-utf8 commit", "clock went back", "same second commit", "first commit"
        ])
        self.assertEqual(len({v["id"] for v in versions}), 4)
        self.assertFalse(versions[0]["text"])
        self.assertIsNone(versions[0]["change"])
        self.assertEqual(versions[1]["change"], {"what": "added", "heading": "Third"})
        self.assertEqual(versions[2]["change"], {"what": "added", "heading": "Second"})
        self.assertEqual(versions[3]["change"], {"what": "first", "heading": None})

        # Reading non-UTF-8 commit returns 410
        st, err = core.handle("GET", "/api/history/text?" + urlencode({"path": "report.md", "id": versions[0]["id"]}))
        self.assertEqual(st, 410, err)
        # Reading valid commit returns text
        st, txt = core.handle("GET", "/api/history/text?" + urlencode({"path": "report.md", "id": versions[1]["id"]}))
        self.assertEqual(st, 200, txt)
        self.assertIn("## Third", txt["text"])

        # Untracked file in the same git repository
        make(self.root, "untracked.md", "# Untracked\n")
        status, untracked = core.handle("GET", "/api/history?path=untracked.md")
        self.assertEqual(status, 200, untracked)
        self.assertTrue(untracked["keeps"]["git"])
        self.assertEqual(untracked["versions"], [])

    def test_pagination_setting_and_500_versions_of_1mb_cached_in_memory(self):
        # Create 500 versions of a ~1 MB document (each differs in its own line under ## Log)
        filler = ("A" * 99 + "\n") * 10000  # ~1,000,000 bytes
        backup_dir = self.root / ".backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        for i in range(500):
            day = 1 + i // 24
            hour = i % 24
            name = f"report.202601{day:02d}-{hour:02d}0000.md.bak"
            (backup_dir / name).write_text(f"# Big\n\n## Log\n\nEntry {i}\n\n{filler}", encoding="utf-8")

        core = self.make_core()
        reads: list[str] = []
        original_read_bytes = Path.read_bytes

        def counting_read(path_self: Path):
            if path_self.parent == backup_dir:
                reads.append(path_self.name)
            return original_read_bytes(path_self)

        with mock.patch.object(Path, "read_bytes", counting_read):
            # Page 1: limit=10 should read ONLY ~11-12 files, NEVER all 500!
            status, page1 = core.handle("GET", "/api/history?path=report.md&limit=10")
            self.assertEqual(status, 200, page1)
            self.assertEqual(len(page1["versions"]), 10)
            self.assertTrue(page1["more"])
            self.assertLess(len(reads), 20, f"expected lazy page reads, got {len(reads)}")

            # Calling page 1 a second time uses in-memory cache -> ZERO backup reads!
            reads.clear()
            status, again = core.handle("GET", "/api/history?path=report.md&limit=10")
            self.assertEqual(status, 200)
            self.assertEqual(again["versions"], page1["versions"])
            self.assertEqual(reads, [], "second request for same page should not re-read backup files")

            # Page 2 via `before` cursor reads only the next page's files!
            cursor = page1["versions"][-1]["id"]
            status, page2 = core.handle("GET", "/api/history?" + urlencode({
                "path": "report.md", "limit": "10", "before": cursor
            }))
            self.assertEqual(status, 200, page2)
            self.assertEqual(len(page2["versions"]), 10)
            self.assertTrue(page2["more"])
            self.assertFalse({v["id"] for v in page1["versions"]} & {v["id"] for v in page2["versions"]})
            self.assertLess(len(reads), 20)

        # Cache invalidates when a backup copy's content changes in place
        newest_copy = backup_dir / "report.20260121-190000.md.bak"
        newest_copy.write_text(f"# Big\n\n## Log\n\nEntry 499\n\n## Brand New\n\nAdded.\n\n{filler}", encoding="utf-8")
        status, updated = core.handle("GET", "/api/history?path=report.md&limit=1")
        self.assertEqual(status, 200, updated)
        self.assertEqual(updated["versions"][0]["change"], {"what": "added", "heading": "Brand New"})

        # Invalid limit / unknown before
        self.assertEqual(core.handle("GET", "/api/history?path=report.md&limit=0")[0], 400)
        self.assertEqual(core.handle("GET", "/api/history?path=report.md&limit=abc")[0], 400)
        self.assertEqual(core.handle("GET", "/api/history?path=report.md&before=copy:missing")[0], 404)

        # Cache must not write anything to disk (only the 500 backup files exist in .backups/)
        self.assertEqual(len(list(backup_dir.iterdir())), 500)

        # Default page size respects `serve-history-page` setting
        with mock.patch("pdfmd.config_options", return_value={"serve-history-page": 7}):
            configured = serve_core(self.root)
            status, paged = configured.handle("GET", "/api/history?path=report.md")
            self.assertEqual(status, 200, paged)
            self.assertEqual(len(paged["versions"]), 7)
            self.assertTrue(paged["more"])


class CommandLineHistoryJson(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pdfmd-cli-hist-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.env = scratch_git_env(self.base)
        self.doc = make(self.root, "report.md", "---\ntitle: Report\n---\n\n# Intro\n\nInitial.\n")

    def run_pdfmd(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "pdfmd"), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=self.env,
            stdin=subprocess.DEVNULL,
        )

    @unittest.skipUnless(GIT, "needs git")
    def test_cli_history_json_with_git_limit_and_all(self):
        git_run(self.root, self.env, "init", "-q")
        git_run(self.root, self.env, "add", "report.md")
        git_run(self.root, self.env, "commit", "-qm", "initial commit")
        for n in range(1, 18):
            make(self.root, f".backups/report.202610{n:02d}-090000.md.bak",
                 f"---\ntitle: Report\n---\n\n# Intro\n\nVersion {n}.\n")

        done = self.run_pdfmd("--history", "report.md", "--json")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        data = json.loads(done.stdout)
        self.assertEqual(data["format"], "pdfmd-history")
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["pdfmd"], pdfmd.PDFMD_VERSION)
        self.assertEqual(data["path"], "report.md")
        self.assertTrue(data["keeps"]["git"])
        self.assertEqual(len(data["versions"]), 15)
        self.assertTrue(data["more"])
        self.assertNotIn("Secret Author Name", done.stdout)
        self.assertNotIn("secret.author@example.invalid", done.stdout)
        self.assertNotIn(str(self.root), done.stdout)

        # --history-all lists every version
        all_done = self.run_pdfmd("--history", "report.md", "--history-all", "--json")
        self.assertEqual(all_done.returncode, 0, all_done.stdout + all_done.stderr)
        all_data = json.loads(all_done.stdout)
        self.assertEqual(len(all_data["versions"]), 18)
        self.assertFalse(all_data["more"])
        self.assertTrue(any(v["source"] == "commit" and v["title"] == "initial commit" for v in all_data["versions"]))

    def test_cli_history_json_errors_and_refusals(self):
        missing = self.run_pdfmd("--history", "missing.md", "--json")
        self.assertEqual(missing.returncode, 2)
        payload = json.loads(missing.stdout)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["error"]["id"], "usage-error")
        self.assertNotIn("cannot be combined", payload["error"]["message"])

        # --api GET /api/history and /api/history/text work through the CLI
        make(self.root, ".backups/report.20261001-090000.md.bak", "---\ntitle: Report\n---\n\n# Intro\n\nOld.\n")
        api_list = self.run_pdfmd("--api", "GET", "/api/history?path=report.md")
        self.assertEqual(api_list.returncode, 0, api_list.stdout + api_list.stderr)
        listed = json.loads(api_list.stdout)
        self.assertEqual(len(listed["versions"]), 1)
        api_text = self.run_pdfmd("--api", "GET", "/api/history/text?" + urlencode({
            "path": "report.md", "id": listed["versions"][0]["id"]
        }))
        self.assertEqual(api_text.returncode, 0, api_text.stdout + api_text.stderr)
        self.assertIn("Old.", json.loads(api_text.stdout)["text"])

        # --history-diff and --history-restore still refuse --json
        for flag in ("--history-diff", "--history-restore"):
            refused = self.run_pdfmd(flag, "1", "report.md", "--json")
            self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)

    def test_keeps_reports_history_minutes_and_history_before_build(self):
        self.addCleanup(os.chdir, os.getcwd())
        with mock.patch("pdfmd.config_options", return_value={"history-minutes": 30, "history-before-build": False}):
            core = serve_core(self.root)
            self.addCleanup(core.close)
            st, ans = core.handle("GET", "/api/history?path=report.md")
            self.assertEqual(st, 200, ans)
            self.assertEqual(ans["keeps"]["minutes"], 30)
            self.assertFalse(ans["keeps"]["beforeBuild"])
            self.assertIsNone(ans["keeps"]["failed"])


if __name__ == "__main__":
    unittest.main()
