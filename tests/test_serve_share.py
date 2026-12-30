"""A copy of a project for sharing, made by the studio's server (`lib/pdfmd_serve/share.py`, docs/design/mdz.md, "The choice for a shared copy")."""

from __future__ import annotations

import http.client
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import FOREIGN, HELD, trust, workspace  # noqa: E402
from pdfmd_serve import Server, share  # noqa: E402
from pdfmd_serve.commands import serve_core, unsaved_place  # noqa: E402

ENGINE = next((name for name in ("typst", "tectonic", "xelatex") if shutil.which(name)), None)
READS_PDF = bool(getattr(pdfmd, "pypdf", None) or shutil.which("pdftotext"))

# what stands in for `pdfmd --share`: it notes its words, writes the copy and ends as the text of the document says
FAKE = r'''
import json, os, sys, time
from pathlib import Path
words, source = sys.argv[1:-1], Path(sys.argv[-1])
out = Path(next(word[len("--share="):] for word in words if word.startswith("--share=")))
(source.parent.parent / "words.json").write_text(json.dumps(words), encoding="utf-8")
how, error, warnings, notes = source.read_text(encoding="utf-8").strip(), None, [], []
if how == "code":
    warnings = [{"id": "mdz-share-not-kept", "message": "WARN  config.yaml: your choices were not remembered: x", "source": None, "line": None}]
    notes = [{"id": "mdz-share-code", "message": f"{out}: it holds code (a.lua): whoever opens it is asked before it runs", "source": None, "line": None}]
if how != "unwritten":
    out.write_bytes(b"PK copy of " + how.encode())
if how == "slow":
    print("begun", file=sys.stderr, flush=True)
    time.sleep(60)
if how == "alone":
    print(f"CHECK {out}: isolated build matches: 1 page", file=sys.stderr, flush=True)
if how == "unchecked":
    warnings = [{"id": "mdz-share-check-skipped", "message": f"{out}: no PDF text extractor available", "source": None, "line": None}]
if how == "broken":
    error = {"id": "mdz-share-check-failed", "message": f"ERROR  {out}: page count differs: original 2, shared 1", "fix": None, "summary": "x"}
if how == "unwritten":
    error = {"id": "mdz-write-error", "message": f"ERROR  {out}: could not write shared .mdz (No space left on device)", "fix": None, "summary": "x"}
print(json.dumps({"api": 1, "outputs": [], "warnings": warnings, "notes": notes, "error": error}))
sys.exit(1 if error else 0)
'''


class Shares(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.env = {key: value for key, value in os.environ.items() if key not in (HELD, FOREIGN, "TEXINPUTS")}
        self.env.update({"XDG_CONFIG_HOME": str(self.root / "cfg"), "APPDATA": str(self.root / "cfg"), "XDG_DATA_HOME": str(self.root / "data"),
                         "LOCALAPPDATA": str(self.root / "data"), "XDG_CACHE_HOME": str(self.root / "cache"), "PDFMD_NO_PROMPT": "1"})
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        self.place = self.root / "data" / "pdfmd" / "studio" / "shared"

    def project(self, text: str = "# Hi\n", name: str = "My report", fake: bool = False):
        self.folder = self.root / name
        self.folder.mkdir()
        (self.folder / "report.md").write_text(text, encoding="utf-8")
        self.core = serve_core(self.folder)
        self.addCleanup(self.core.close)
        if fake:
            script = self.root / "fake.py"
            script.write_text(FAKE, encoding="utf-8")
            self.core.build_command = lambda source, engine, words=(): [sys.executable, str(script), *words, str(source)]
        return self.core

    def ask(self, method: str, path: str, body: dict | None = None, status: int = 200):
        got, answer = self.core.handle(method, path, body)
        self.assertEqual(got, status, answer)
        return answer

    def share(self, **body) -> dict:
        """Starts one, waits for its end and gives its answer."""
        job = self.ask("POST", "/api/share", {"file": "report.md", **body}, 202)["job"]
        return list(self.core.find_job(job).events())[-1][2]

    def copies(self) -> list[str]:
        return sorted(path.name for path in self.place.rglob("*") if path.is_file() and path.name != "lock")

    def fetched(self) -> tuple[bytes, dict]:
        part = self.ask("GET", "/api/share")
        with part.file:
            return part.file.read(), part.headers


class Plan(Shares):
    def setUp(self):
        super().setUp()
        self.project("# Hi\n\n![A](images/a.png)\n")
        for name, data in {"images/a.png": b"png", "images/b.png": b"png2", "images/old.bak": b"x", "with=sign/c.txt": b"c", ".backups/report.hst": b"h"}.items():
            path = self.folder / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)

    def plan(self, **body) -> dict:
        answer = self.ask("POST", "/api/share/plan", {"file": "report.md", **body})
        answer["by"] = {row["name"]: row for row in answer["rows"]}
        return answer

    def test_the_rows_are_told_and_nothing_is_written(self):
        before = sorted(self.folder.rglob("*"))
        answer = self.plan()
        self.assertEqual((answer["source"], answer["name"], answer["excluded_used"]), ("report.md", "My report.mdz", []))
        self.assertEqual({name: answer["by"][name]["choice"] for name in ("./", "pictures", "images", "backups", "history")},
                         {"./": "in", "pictures": "all", "images": "in", "backups": "out", "history": "out"})
        self.assertEqual((answer["folder"], answer["code"]), ("", []))
        self.assertEqual(answer["by"]["images"]["left_out"], ["images/old.bak"])
        self.assertNotIn(str(self.root), json.dumps(answer))
        self.assertEqual(sorted(self.folder.rglob("*")), before)
        self.assertFalse(self.place.exists())

    def test_a_changed_choice_is_answered(self):
        answer = self.plan(**{"with": ["pictures=used", "images/old.bak"], "without": ["images/a.png"]})
        self.assertEqual(answer["by"]["pictures"]["choice"], "used")
        self.assertEqual(answer["by"]["images"]["left_out"], ["images/a.png", "images/b.png"])
        self.assertEqual(answer["excluded_used"], ["images/a.png"])
        self.assertIn("images/a.png", answer["warnings"][0])

    def test_a_name_with_an_equals_sign_is_a_name(self):
        """It was read as `row=value`, so a folder that was left out went in."""
        self.assertEqual(self.plan(without=["with=sign"])["by"]["with=sign"]["choice"], "out")
        self.assertEqual(self.plan(without=["with=sign/c.txt"])["by"]["with=sign"]["left_out"], ["with=sign/c.txt"])

    def test_a_document_in_a_folder_below(self):
        below = self.folder / "Lab 1" / "text"
        (below / "images").mkdir(parents=True)
        (below / "main.md").write_text("# Hi\n\n![A](images/x.png)\n", encoding="utf-8")
        (below / "images" / "x.png").write_bytes(b"png")
        answer = self.plan(file="Lab 1/text/main.md", without=["images"])
        self.assertEqual((answer["name"], answer["folder"], answer["source"], answer["excluded_used"]), ("text.mdz", "Lab 1/text", "main.md", ["images/x.png"]))
        self.assertEqual(answer["by"]["./"]["files"], ["main.md"])
        self.assertEqual(answer["by"]["images"]["files"], ["images/x.png"])

    def test_what_is_no_request_is_refused(self):
        for body in ({"with": "images"}, {"whole": 1}, {"with": [1]}, {"without": [""]}, {"with": ["a\0b"]}, {"keep": True}, {"output": "x.mdz"}, {"with": ["a\ud800"]}, {"file": "a\ud800.md"}):
            self.ask("POST", "/api/share/plan", {"file": "report.md", **body}, 400)
        self.ask("POST", "/api/share/plan", {"file": "../x.md"}, 403)
        self.ask("POST", "/api/share/plan", {"file": "none.md"}, 404)
        self.assertIn("pictures must be", self.ask("POST", "/api/share/plan", {"file": "report.md", "with": ["pictures=few"]}, 422)["error"])


class Copy(Shares):
    def test_a_copy_that_builds_alone(self):
        self.project("alone", fake=True)
        self.ask("GET", "/api/share", status=404)
        answer = self.share(**{"with": ["history"], "without": ["images", "-odd"], "keep": True})
        self.assertEqual((answer["ok"], answer["name"], answer["size"], answer["error"]), (True, "My report.mdz", 16, None))
        self.assertEqual(answer["check"], {"ok": True, "skipped": False, "says": "isolated build matches: 1 page"})
        words = json.loads((self.root / "words.json").read_text(encoding="utf-8"))
        self.assertEqual(words[1:], ["--share-with=history", "--share-without=images", "--share-without=-odd", "--share-keep"])
        self.assertEqual(self.copies(), ["My report.mdz"])
        self.assertEqual([path.name for path in self.folder.iterdir()], ["report.md"], "nothing in the project")
        data, headers = self.fetched()
        self.assertEqual(data, b"PK copy of alone")
        self.assertTrue(headers["Content-Disposition"].startswith("attachment; "))
        self.assertNotIn(str(self.root), json.dumps(answer))

    def test_one_of_your_own_holds_everything_and_is_not_built(self):
        self.project("whole", fake=True)
        answer = self.share(whole=True, without=["backups"])
        words = json.loads((self.root / "words.json").read_text(encoding="utf-8"))
        self.assertEqual(words[1:], ["--share-without=backups", "--share-whole"])
        self.assertEqual((answer["ok"], answer["name"], answer["check"], answer["error"]), (True, "My report.mdz", None, None))
        self.ask("POST", "/api/share", {"file": "report.md", "whole": True, "keep": True}, 400)

    def test_one_that_does_not_is_kept_and_says_why(self):
        self.project("broken", fake=True)
        answer = self.share()
        self.assertEqual((answer["ok"], answer["name"]), (False, "My report.mdz"))
        self.assertEqual(answer["check"], {"ok": False, "skipped": False, "says": "page count differs: original 2, shared 1"})
        self.assertEqual(self.fetched()[0], b"PK copy of broken")

    def test_one_that_could_not_be_checked_says_so(self):
        self.project("unchecked", fake=True)
        answer = self.share()
        self.assertEqual((answer["ok"], answer["check"]["skipped"], answer["check"]["says"]), (True, True, "no PDF text extractor available"))

    def test_one_with_code_says_so(self):
        self.project("code", fake=True)
        answer = self.share(keep=True)
        self.assertEqual(answer["code"], "it holds code (a.lua): whoever opens it is asked before it runs")
        self.assertEqual(answer["not_kept"], "config.yaml: your choices were not remembered: x")
        (self.folder / "report.md").write_text("alone", encoding="utf-8")
        answer = self.share()
        self.assertEqual((answer["code"], answer["not_kept"]), (None, None))

    def test_one_that_was_not_written(self):
        self.project("unwritten", fake=True)
        answer = self.share()
        self.assertEqual((answer["ok"], answer["name"], answer["check"]), (False, None, None))
        self.assertIn("No space left", answer["error"]["message"])
        self.assertNotIn(str(self.root), json.dumps(answer))
        self.ask("GET", "/api/share", status=404)
        self.assertEqual(self.copies(), [])

    def test_a_stopped_one_leaves_nothing_and_there_is_one_job_at_a_time(self):
        self.project("slow", fake=True)
        job = self.ask("POST", "/api/share", {"file": "report.md"}, 202)["job"]
        lines = self.core.find_job(job).events()
        self.assertEqual(next(lines)[2], "begun")
        self.ask("GET", "/api/share", status=404)
        self.assertEqual(self.ask("POST", "/api/share", {"file": "report.md"}, 409)["job"], job)
        # a page follows the build that runs already (`build_running`): a copy is none
        self.assertEqual(self.ask("POST", "/api/build", {"file": "report.md"}, 409)["code"], "share_running")
        self.ask("DELETE", "/api/job/" + job)
        self.assertTrue(next(lines)[2]["stopped"])
        self.assertEqual(self.copies(), [])
        self.ask("GET", "/api/share", status=404)

    def test_the_next_one_and_the_end_take_the_old_one_away(self):
        self.project("alone", fake=True)
        self.place.mkdir(parents=True)
        (self.place / "somebody else's").write_text("x", encoding="utf-8")
        self.share()
        self.share()
        self.assertEqual(len(list(self.place.iterdir())), 2)
        self.core.close()
        self.assertEqual([path.name for path in self.place.iterdir()], ["somebody else's"])

    def test_a_name_that_is_no_text_takes_nothing_away(self):
        self.project("alone", fake=True)
        self.share()
        for body in ({"with": ["a\ud800"]}, {"without": ["a\udcff"]}, {"file": "a\ud800.md"}):
            self.ask("POST", "/api/share", {"file": "report.md", **body}, 400)
        self.assertEqual(self.fetched()[0], b"PK copy of alone")

    def test_what_a_server_left_that_was_killed(self):
        self.project("alone", fake=True)
        script = f"""
import os, sys
sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / "lib")!r}]
import pdfmd
from pathlib import Path
from pdfmd_serve.commands import serve_core
core = serve_core(Path({str(self.folder)!r}))
core.build_command = lambda source, engine, words=(): [sys.executable, {str(self.root / "fake.py")!r}, *words, str(source)]
status, answer = core.handle("POST", "/api/share", {{"file": "report.md"}})
list(core.find_job(answer["job"]).events())
print("made", flush=True)
sys.stdin.read()
"""
        other = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.addCleanup(other.stdin.close)
        self.addCleanup(other.stdout.close)
        self.assertEqual(other.stdout.readline().strip(), "made")
        theirs = [path for path in self.place.rglob("*.mdz")]
        self.assertEqual(len(theirs), 1)
        mine = self.place / "my notes"
        mine.mkdir()
        (mine / "lock").write_text("", encoding="utf-8")
        self.share()
        self.assertTrue(theirs[0].is_file(), "its server lives")
        other.kill()
        other.wait()
        self.share()
        self.assertFalse(theirs[0].exists())
        self.assertEqual(self.copies(), ["My report.mdz"])
        self.core.close()
        self.assertEqual([path.name for path in self.place.iterdir()], ["my notes"], "only what a server made")

    def test_windows_tries_again_while_a_program_looks_at_a_file(self):
        """A virus scanner opens a new file for a moment, and Windows then neither renames nor deletes its folder: the copy stayed on the disk until the
        next server. Told here by a rename and a deletion that are refused; on Windows a file is really open, too."""
        def folder():
            path = self.root / secrets.token_hex(8)
            path.mkdir()
            (path / "copy.txt").write_text("x", encoding="utf-8")
            return path

        rename, rmtree = Path.rename, shutil.rmtree
        for renames, deletions, stays in ((0, 0, False), (2, 0, False), (1, 2, False), (99, 0, True), (0, 99, True)):
            refused = {"rename": renames, "rmtree": deletions}

            def held(kind, do, *args, **options):
                if refused[kind]:
                    refused[kind] -= 1
                    if kind == "rename":
                        raise PermissionError(13, "held")
                    return None
                return do(*args, **options)

            with self.subTest(renames=renames, deletions=deletions), mock.patch.object(share, "os", SimpleNamespace(name="nt")), \
                    mock.patch.object(share, "HELD", (0, 0, 0, 0, 0)), \
                    mock.patch.object(Path, "rename", lambda path, new: held("rename", rename, path, new)), \
                    mock.patch.object(share.shutil, "rmtree", lambda path, **options: held("rmtree", rmtree, path, **options)):
                path = folder()
                share._take_away(path, None)
                self.assertEqual(path.exists() or path.with_name(share.GONE + path.name).exists(), stays)
        if os.name == "nt":
            path = folder()
            handle = (path / "copy.txt").open("rb")
            closing = threading.Timer(share.HELD[1] + share.HELD[2], handle.close)
            closing.start()
            share._take_away(path, None)
            closing.join()
            self.assertFalse(path.exists() or path.with_name(share.GONE + path.name).exists())

    @unittest.skipIf(os.name == "nt", "Windows deletes no folder with an open file in it")
    def test_a_folder_that_somebody_deleted_is_made_anew(self):
        self.project("alone", fake=True)
        self.share()
        shutil.rmtree(self.place)
        self.assertTrue(self.share()["ok"])
        self.assertEqual(self.copies(), ["My report.mdz"])
        self.core.close()
        self.assertEqual(list(self.place.iterdir()), [])

    def test_many_servers_at_once_take_nothing_from_each_other(self):
        place = self.root / "shares"
        script = """import sys
from types import SimpleNamespace
sys.path[:0] = sys.argv[1:3]
import pdfmd
from pathlib import Path
from pdfmd_serve import share
print("ready", flush=True); sys.stdin.readline()
for turn in range(int(sys.argv[4])):
    me = SimpleNamespace(shares=Path(sys.argv[3]), share_home=None, share_folders=[], shared=None)
    share._tidy(me)
    copy = share._home(me) / "copy"
    copy.mkdir()
    share._tidy(me)
    if not copy.is_dir():
        sys.exit("another one took the folder of a server that lives")
    if turn % 2:
        share.end(me)
    elif me.share_home[1] is not None:
        me.share_home[1].close()        # as if it was killed
"""
        servers = [subprocess.Popen([sys.executable, "-c", script, str(ROOT), str(ROOT / "lib"), str(place), "150"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    encoding="utf-8", env={**os.environ}) for _ in range(6)]
        for server in servers:
            server.stdout.readline()
        for server in servers:
            server.stdin.write("go\n")
            server.stdin.flush()
        said = [server.communicate(timeout=60)[1] for server in servers]
        self.assertEqual([server.returncode for server in servers], [0] * len(servers), "".join(said))
        share._tidy(SimpleNamespace(shares=place))
        self.assertEqual(list(place.iterdir()), [])

    def test_a_name_no_header_can_hold(self):
        name = "Отчёт 100% (é)" + ("" if os.name == "nt" else ' "a"\r\nX: y')
        self.project("alone", name=name, fake=True)
        self.assertTrue(self.share()["ok"])
        said = self.fetched()[1]["Content-Disposition"]
        self.assertTrue(said.isascii())
        self.assertNotRegex(said, r"[\r\n]")
        self.assertEqual(said.count('"'), 2)
        self.assertEqual(unquote(said.rsplit("UTF-8''", 1)[1]), name + ".mdz")

    def test_a_request_names_no_place(self):
        self.project("alone", fake=True)
        for body in ({"output": "x.mdz"}, {"name": "x"}, {"keep": 1}, {"with": "x"}):
            self.ask("POST", "/api/share", {"file": "report.md", **body}, 400)

    def test_over_http_it_is_a_download(self):
        self.project("alone", fake=True)
        self.share()
        server = Server(self.core, ROOT / "gui" / "web", "tok")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        self.addCleanup(connection.close)
        connection.request("GET", "/api/share", headers={"Authorization": "Bearer tok"})
        answer = connection.getresponse()
        self.assertEqual((answer.status, answer.getheader("Content-Type"), answer.getheader("Content-Length")), (200, "application/zip", "16"))
        self.assertIn("attachment", answer.getheader("Content-Disposition"))
        self.assertEqual(answer.read(), b"PK copy of alone")
        connection.request("GET", "/api/share")
        self.assertEqual(connection.getresponse().status, 403, "without the token")


class Refused(Shares):
    def test_a_text_without_a_place(self):
        folder = unsaved_place() / "one"
        folder.mkdir(parents=True)
        (folder / "untitled.md").write_text("# Hi\n", encoding="utf-8")
        self.core = serve_core(folder)
        for path in ("/api/share", "/api/share/plan"):
            self.assertEqual(self.ask("POST", path, {"file": "untitled.md"}, 409)["code"], "unsaved")

    def test_the_command_line_has_its_own_command(self):
        self.project()
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), "--api", "POST", "/api/share", '{"file": "report.md"}'], cwd=self.folder, capture_output=True, text=True,
                              encoding="utf-8", env=self.env, timeout=60)
        self.assertEqual((done.returncode, json.loads(done.stdout)["code"]), (1, "needs_server"), done.stderr)
        self.assertFalse(self.place.exists())


class OfAnArchive(Shares):
    def serve(self, saved: bool):
        self.archive = self.root / "lab.v2.mdz"
        with zipfile.ZipFile(self.archive, "w") as zf:
            zf.writestr("report.md", "alone")
        if saved:
            trust.record_saved(self.archive)
        space = workspace.open_archive(self.archive, self.root / "data" / "pdfmd" / "studio" / "mdz")
        self.addCleanup(space.unlock)
        space.enter()
        self.core = serve_core(space.folder, archive=space)
        self.addCleanup(self.core.close)

    def test_a_protected_one_is_not_shared(self):
        self.serve(saved=False)
        for path in ("/api/share", "/api/share/plan"):
            self.assertEqual(self.ask("POST", path, {"file": "report.md"}, 403)["code"], "protected")
        self.ask("GET", "/api/share", status=404)

    def test_the_copy_has_the_archives_name(self):
        self.serve(saved=True)
        answer = self.ask("POST", "/api/share/plan", {"file": "report.md"})
        self.assertEqual((answer["name"], answer["source"]), ("lab.v2.mdz", "report.md"))
        self.assertNotIn(str(self.root), json.dumps(answer))


@unittest.skipUnless(shutil.which("pandoc") and ENGINE and READS_PDF, "needs Pandoc, a PDF engine and a reader of PDFs")
class Real(Shares):
    def test_a_small_document(self):
        self.project(f"---\npdf-engine: {ENGINE}\n---\n\n# Hi\n\ntext\n")
        (self.folder / "notes").mkdir()
        (self.folder / "notes" / "private.txt").write_text("x", encoding="utf-8")
        answer = self.share(without=["notes"], keep=True)
        self.assertTrue(answer["ok"], answer)
        self.assertRegex(answer["check"]["says"], "1 page$")
        with tempfile.TemporaryFile() as file:
            file.write(self.fetched()[0])
            with zipfile.ZipFile(file) as zf:
                self.assertIn("report.md", zf.namelist())
                self.assertNotIn("notes/private.txt", zf.namelist())
        self.assertIn("notes: out", (self.folder / ".pdfmd" / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), [".pdfmd", "notes", "report.md"])


if __name__ == "__main__":
    unittest.main()
