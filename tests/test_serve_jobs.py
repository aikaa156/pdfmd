"""A build started over HTTP: a job that streams its lines, ends with the result record and can be stopped (Colophon's Build)."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "gui" / "web"
sys.path.insert(0, str(ROOT / "lib"))

from pdfmd_serve import Core, Server  # noqa: E402

NODE = shutil.which("node")
TOKEN = {"Authorization": "Bearer tok-123"}

# what stands in for pdfmd: lines on stderr, the record on stdout, and (for `slow.md`) a child that would outlive it
FAKE = r'''
import json, os, subprocess, sys, time
from pathlib import Path
name = Path(sys.argv[1])
print("AUTO  engine", file=sys.stderr, flush=True)
if name.name == "slow.md":
    sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
    child, apart = subprocess.Popen(sleep), subprocess.Popen(sleep, start_new_session=os.name != "nt")      # a browser is started apart
    scratch = name.with_name(".scratch"); scratch.write_text("x", encoding="utf-8")
    name.with_name("pids").write_text(f"{os.getpid()} {child.pid} {apart.pid} .", encoding="utf-8")
    try:
        time.sleep(60)
    finally:
        print("Traceback of the interruption", file=sys.stderr, flush=True)
        scratch.unlink()              # what pdfmd tidies up when it is interrupted
if name.name == "held.md":            # the build has ended, but something it left behind still holds its pipes
    left = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    name.with_name("pids").write_text(f"{left.pid} .", encoding="utf-8")
    sys.exit(1)
if name.name == "odd.md":
    print(json.dumps({"outputs": [{"format": "pdf"}], "warnings": 5, "error": None})); sys.exit(0)
if name.name == "garbage.md":
    print("not a record"); sys.exit(1)
record = {"api": 1, "status": "ok", "outputs": [], "warnings": [], "error": None, "timings": {"total_s": 1.5}}
if name.name == "broken.md":
    record["warnings"] = [{"id": "tex-exhausted", "message": "failed", "source": None, "line": None},
                          {"id": "tex-error-location", "message": "near line 9", "source": str(name.resolve()), "line": 9}]
    record["error"] = {"id": "build-failed", "message": "Undefined control sequence.", "fix": None}
elif name.name == "fallback.md":
    record["outputs"] = [{"path": str(name.resolve().with_suffix(".pdf")), "format": "pdf"}]
    record["warnings"] = [{"id": "something", "message": "elsewhere", "source": str(name.resolve()), "line": 2}]
    record["notice"] = {"id": "engine-fallback", "summary": "Built with typst", "source": str(name.resolve()), "line": 9}
elif name.name == "away.md":
    record["outputs"] = [{"path": str(name.resolve().parent.parent / "away.pdf"), "format": "pdf"}]
else:
    record["outputs"] = [{"path": str(name.resolve().with_suffix(".pdf")), "format": "pdf"}]
print("OK    " + name.name + "  Ω", file=sys.stderr, flush=True)
print(json.dumps(record))
'''


def alive(pid: int) -> bool:
    """A killed child whose parent has not collected it yet is a zombie: it is dead for this question."""
    done = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8")
    return bool(done.stdout.strip()) and not done.stdout.strip().startswith("Z")


def until(condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("waited too long")
        time.sleep(0.02)


def parse_events(text: str) -> list[tuple[str, str, object]]:
    found = []
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            found.append((fields["id"], fields["event"], json.loads(fields["data"])))
    return found


def heed_interrupts(case):
    """A test run started in the background ignores SIGINT, and so would every process below it."""
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)
        case.addCleanup(signal.signal, signal.SIGINT, signal.SIG_IGN)


class Jobs(unittest.TestCase):
    def setUp(self):
        heed_interrupts(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "proj"
        (self.root / "sub").mkdir(parents=True)
        for name in ("report.md", "slow.md", "garbage.md", "broken.md", "away.md", "held.md", "odd.md", "sub/part.md"):
            (self.root / name).write_text("# A\n", encoding="utf-8")
        fake = Path(self.tmp.name) / "fake.py"
        fake.write_text(FAKE, encoding="utf-8")
        self.asked = []

        def command(source, engine, **export):
            self.asked.append((source, engine, export) if export else (source, engine))
            return [sys.executable, "-X", "utf8", str(fake), str(source)]

        from unittest.mock import patch
        there = patch("pdfmd_serve.undo.has_bin", return_value=True)      # each test puts a stand-in for the bin itself
        there.start()
        self.addCleanup(there.stop)
        self.core = Core(self.root, build_command=command)
        self.server = Server(self.core, WEB, "tok-123")
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def pids(self):
        file = self.root / "pids"
        until(lambda: file.exists() and file.read_text(encoding="utf-8").endswith("."))
        return [int(pid) for pid in file.read_text(encoding="utf-8").split()[:-1]]

    def stop(self):
        self.core.close()
        if self.core.job is not None:
            self.core.job.process.wait(30)       # Windows removes no folder that a process still works in
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)

    def ask(self, method, path, body=None, headers=TOKEN):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=30)
        try:
            connection.request(method, path, body=None if body is None else json.dumps(body), headers=dict(headers))
            response = connection.getresponse()
            data = response.read().decode("utf-8")
            kind = response.getheader("Content-Type")
            return response.status, (json.loads(data) if kind.startswith("application/json") else data), kind
        finally:
            connection.close()

    def start(self, file, **more):
        status, answer, _ = self.ask("POST", "/api/build", {"file": file, **more})
        self.assertEqual(status, 202, answer)
        return answer["job"]

    def events(self, job, headers=()):
        status, text, kind = self.ask("GET", f"/api/job/{job}/events", headers={**TOKEN, **dict(headers)})
        self.assertEqual((status, kind), (200, "text/event-stream; charset=utf-8"))
        return parse_events(text)

    @unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
    def test_private_result(self):
        self.core.shares = Path(self.tmp.name) / "shared"
        self.core.build_command = lambda source, engine, words, output: [
            sys.executable, str(ROOT / "pdfmd.py"), "--json", *words, "--out=" + str(output), str(source)]
        (self.root / "report.md").write_text("Rain falls.\n", encoding="utf-8")
        events = self.events(self.start("report.md", format="txt", keep=False))
        end = events[-1][2]
        self.assertTrue(end["ok"], events)
        self.assertNotIn("shared", str(events))
        result = end["result"]
        self.assertEqual((result["name"], result["extension"]), ("report.txt", "txt"))
        self.assertFalse((self.root / "report.txt").exists())
        url = "/api/result?id=" + result["id"]
        status, text, kind = self.ask("GET", url)
        self.assertEqual((status, text.strip(), kind), (200, "Rain falls.", "application/octet-stream"))
        self.assertEqual(result["size"], len(text.encode()))
        self.assertEqual(self.ask("GET", "/api/result?id=../report.md")[0], 404)
        self.assertEqual(self.ask("DELETE", url)[0], 200)
        self.assertEqual(self.ask("GET", url)[0], 404)
        self.assertFalse(list(self.core.shares.rglob("report.txt")))

    def sample_result(self):
        self.core.shares = Path(self.tmp.name) / "shared"
        script = ("import json, sys; from pathlib import Path; Path(sys.argv[1]).write_bytes(b'sample'); "
                  "print(json.dumps(dict(error=None, outputs=[])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        return self.events(self.start("report.md", format="txt", keep=False))[-1][2]["result"]

    def test_make_again_preserves_other_work(self):
        def save(result, again="", output="report.txt"):
            return self.ask("POST", "/api/result", {"id": result["id"], "output": output, "again": again})[:2]

        target = self.root / "report.txt"
        status, first = save(self.sample_result())
        self.assertEqual(status, 200, first)
        (self.root / "report.md").write_text("second", encoding="utf-8")
        result = self.sample_result()
        self.assertEqual(save(result, "unknown")[0], 409)
        other = self.root / "other.txt"
        other.write_bytes(b"mine")
        self.assertEqual(save(result, first["again"], other.name)[0], 409)
        self.assertEqual(other.read_bytes(), b"mine")
        status, second = save(result, first["again"])
        self.assertEqual(status, 200, second)
        self.assertNotEqual(first["again"], second["again"])
        self.assertEqual(save(result, first["again"])[0], 409)
        target.write_bytes(b"edited")
        self.assertEqual(save(result, second["again"])[0], 409)
        self.assertEqual(target.read_bytes(), b"edited")
        self.assertEqual(save(result, "", "report-2.txt")[0], 200)

    def test_save_private_result(self):
        from unittest.mock import patch
        result = self.sample_result()
        url = "/api/result"
        body = {"id": result["id"], "output": "report.txt"}
        target = self.root / "report.txt"
        self.assertEqual(self.ask("POST", url, {**body, "id": "../other"})[0], 404)
        self.assertEqual(self.ask("POST", url, {**body, "output": "report.md"})[1]["code"], "output_is_source")
        self.assertIn(self.ask("POST", url, {**body, "output": "../other"})[0], (400, 403))
        link = self.root / "link.txt"
        try:
            link.symlink_to("absent.txt")
        except OSError:
            # Windows without permission to make links: stand in for the directory entry.
            is_link = Path.is_symlink
            with patch.object(Path, "is_symlink", lambda p: p == link or is_link(p)):
                self.assertEqual(self.ask("POST", url, {**body, "output": link.name})[0], 409)
        else:
            self.assertEqual(self.ask("POST", url, {**body, "output": link.name})[0], 409)
            self.assertFalse((self.root / "absent.txt").exists())
        before = set(self.root.iterdir())
        with patch("pdfmd_serve.results.shutil.copyfileobj", side_effect=OSError("disk full")):
            self.assertGreaterEqual(self.ask("POST", url, body)[0], 400)
        self.assertEqual(set(self.root.iterdir()), before)

        def race(*args):
            target.write_bytes(b"another")
            raise FileExistsError()

        with patch("pdfmd_serve.results.publish", side_effect=race):
            status, answer, _ = self.ask("POST", url, body)
        self.assertEqual((status, answer["code"], answer["exists"]), (409, "exists", "report.txt"))
        self.assertEqual(target.read_bytes(), b"another")
        self.assertEqual(self.ask("POST", url, body)[0], 409)
        body["output"] = "sub/saved.txt"
        self.assertEqual(self.ask("POST", url, body)[0], 200)
        self.assertEqual((self.root / "sub/saved.txt").read_bytes(), b"sample")
        (self.root / "report.md").write_bytes(b"edit")
        body["output"] = "later.txt"
        status, answer, _ = self.ask("POST", url, body)
        self.assertEqual((status, answer["code"]), (409, "source_changed"))
        self.assertFalse((self.root / "later.txt").exists())

    def test_preview_needs_a_server(self):
        from pdfmd_serve.commands import _build_answer
        request = {"file": "report.md", "format": "txt", "keep": False}
        answer = _build_answer(self.core, json.dumps(request).encode(), None)
        self.assertEqual(answer["error"]["id"], "needs_server")

    def test_read_only_text_from_a_private_document(self):
        self.core.shares = Path(self.tmp.name) / "shared"
        script = ("import json, sys, zipfile; z=zipfile.ZipFile(sys.argv[1], 'w'); "
                  "z.writestr('word/document.xml','<doc><p>Only in the <t>result</t></p></doc>'); "
                  "z.writestr('secret.xml','<p>Omit me</p>'); z.close(); "
                  "print(json.dumps(dict(error=None, outputs=[])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        result = self.events(self.start("report.md", format="docx", keep=False))[-1][2]["result"]
        status, answer = self.core.handle("GET", "/api/result?text=1&id=" + result["id"])
        if not isinstance(answer, dict):
            answer.file.close()
        self.assertIsInstance(answer, dict)
        self.assertEqual(status, 200)
        self.assertEqual(answer["paragraphs"], [["p", "Only in the result"]])

    def test_preview_setting(self):
        from unittest.mock import patch
        from pdfmd_serve import commands
        self.addCleanup(os.chdir, Path.cwd())
        import pdfmd
        for said, limit, warn in (({}, 8, 20), ({"serve-results": 3, "serve-results-warn-percent": 50}, 3, 50),
                                  ({"serve-results": 0, "serve-results-warn-percent": -1}, 1, 0), ({"serve-results": -1}, None, 20)):
            with self.subTest(said), patch.object(pdfmd, "config_options", return_value=said):
                studio = commands.serve_core(self.root)
                self.addCleanup(studio.close)
                self.assertEqual((studio.result_limit, studio.result_warn), (limit, warn))

    def test_oldest_result_expires(self):
        self.core.result_limit = 2
        first, second, third = [self.sample_result()["id"] for _ in range(3)]
        for ident, status in [(first, 404), (second, 200), (third, 200)]:
            self.assertEqual(self.ask("GET", "/api/result?id=" + ident)[0], status)
        self.assertEqual(len(list(self.core.shares.rglob("report.txt"))), 2)

    def test_a_run_counts_as_one(self):
        from pdfmd_serve.results import Result, make_room
        home = Path(self.tmp.name) / "held"

        def held(ident, run=""):
            folder = home / ident
            folder.mkdir(parents=True)
            (folder / "a.txt").write_text("a", encoding="utf-8")
            result = Result(folder / "a.txt", folder / "a.md", "txt", b"", run=run)
            self.core.results[ident] = result
            return make_room(self.core, result)

        self.core.result_limit, self.core.result_warn = 2, 20
        for number in range(5):
            self.assertEqual(held(f"one{number}", "one"), {"count": 1, "limit": 2, "gone": [], "few": False})
        self.assertEqual(held("two", "two"), {"count": 2, "limit": 2, "gone": [], "few": True})
        for number in range(3):                                     # previews never cost a download
            self.assertEqual(held(f"look{number}")["gone"], ["look0"] if number == 2 else [])
        self.assertEqual(held("three", "three")["gone"], [f"one{number}" for number in range(5)])
        self.assertEqual(sorted(path.name for path in home.iterdir()), ["look1", "look2", "three", "two"])
        self.core.result_limit = None
        self.assertEqual(held("four", "four"), {"count": 3, "limit": None, "gone": [], "few": False})

    def test_when_few_places_are_left(self):
        from pdfmd_serve.results import few
        for count, limit, percent, said in ((6, 8, 20, False), (7, 8, 20, True), (8, 8, 20, True), (39, 50, 20, False), (40, 50, 20, True),
                                            (8, 8, 0, False), (99, None, 20, False), (1, 1, 20, True), (1, 3, 500, True)):
            with self.subTest((count, limit, percent)):
                self.assertEqual(few(count, limit, percent), said)

    def test_keep_more_is_written_into_the_setup(self):
        from unittest.mock import patch
        import pdfmd
        home = Path(self.tmp.name) / "config"
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home), "APPDATA": str(home)}):
            os.environ.pop("PDFMD_CONFIG", None)
            path = pdfmd.config_path()
            self.assertTrue(path.is_relative_to(home), path)
            path.parent.mkdir(parents=True)
            path.write_text("# mine\noptions:\n  engine: typst\n", encoding="utf-8")
            pdfmd.load_config.cache_clear()
            self.addCleanup(pdfmd.load_config.cache_clear)
            status, answer = self.ask("PUT", "/api/result", {"keep": 30})[:2]
            self.assertEqual((status, answer["limit"]), (200, 30))
            self.assertEqual(self.core.result_limit, 30)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("# mine\n") and "engine: typst" in text, text)
            self.addCleanup(os.chdir, Path.cwd())
            from pdfmd_serve import commands
            for keep, limit in ((30, 30), (-1, None)):
                self.ask("PUT", "/api/result", {"keep": keep})
                studio = commands.serve_core(self.root)
                self.addCleanup(studio.close)
                self.assertEqual(studio.result_limit, limit)
        for wrong in ({}, {"keep": 0}, {"keep": -2}, {"keep": True}, {"keep": "9"}, {"keep": 2.5}, {"keep": 3, "more": 1}):
            with self.subTest(wrong):
                self.assertEqual(self.ask("PUT", "/api/result", wrong)[0], 400)

    def picture_result(self):
        self.core.shares = Path(self.tmp.name) / "shared"
        script = ("import json, sys; from pathlib import Path; p=Path(sys.argv[1]).with_suffix(''); p.mkdir(); "
                  "(p/'001.png').write_bytes(b'one'); (p/'002.png').write_bytes(b'two'); "
                  "print(json.dumps(dict(error=None, outputs=[])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        end = self.events(self.start("report.md", format="png", keep=False))[-1][2]
        self.assertTrue(end["ok"], end)
        result = end["result"]
        url = "/api/result?id=" + result["id"]
        self.assertEqual(self.ask("GET", url)[1]["files"], ["001.png", "002.png"])
        self.assertEqual(self.ask("GET", url + "&file=../report.md")[0], 404)
        self.assertEqual(self.ask("GET", url + "&file=002.png")[1], "two")
        self.assertEqual(result["size"], 6)
        body = {"id": result["id"], "output": "report.png"}
        status, saved, _ = self.ask("POST", "/api/result", body)
        self.assertEqual(status, 200)
        self.assertEqual((self.root / "report/001.png").read_bytes(), b"one")
        self.assertEqual(self.ask("POST", "/api/result", body)[0], 409)

        return saved

    def test_picture_result(self):
        self.picture_result()

    @unittest.skipIf(os.name == "nt", "POSIX rights and links")
    def test_saved_files_are_like_any_other(self):
        """The rights of a new file, the pictures of a Word file beside it, and a data folder behind a link."""
        from unittest.mock import patch
        (Path(self.tmp.name) / "real").mkdir()
        (Path(self.tmp.name) / "shared").symlink_to("real")
        (self.root / "letter.docx").write_bytes(b"x")
        self.core.shares = Path(self.tmp.name) / "shared"
        script = ("import json, os, sys; from pathlib import Path; p=Path(sys.argv[1]); p.write_bytes(b'sample'); (p.parent/'media').mkdir(); "
                  "(p.parent/'media/a-1.png').write_bytes(b'dot'); print(json.dumps(dict(error=None, outputs=[])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        result = self.events(self.start("letter.docx", format="html", keep=False))[-1][2]["result"]
        usual = self.root / "usual"
        usual.write_bytes(b"")
        with patch("pdfmd_serve.results.os.link", side_effect=OSError("no links on this disk")):
            status, answer, _ = self.ask("POST", "/api/result", {"id": result["id"], "output": "sub/letter.html"})
        self.assertEqual(status, 200, answer)
        saved = self.root / "sub/letter.html"
        self.assertEqual(saved.read_bytes(), b"sample")
        self.assertEqual(saved.stat().st_mode, usual.stat().st_mode)
        self.assertEqual((self.root / "sub/media/a-1.png").read_bytes(), b"dot")
        (self.root / "media").write_bytes(b"a file of that name")
        before = set(self.root.iterdir())
        status, answer, _ = self.ask("POST", "/api/result", {"id": result["id"], "output": "letter.html"})
        self.assertEqual((status, answer["code"]), (409, "media"))
        self.assertEqual(set(self.root.iterdir()), before)

    def test_linked_pictures_are_named_and_taken_in_when_asked(self):
        (self.root / "note.rtf").write_text(r'{\rtf1 a{\field{\*\fldinst INCLUDEPICTURE "/x/one.png"}{\fldrslt b}}}', encoding="ascii")
        self.core.shares, asked = Path(self.tmp.name) / "shared", []

        def command(source, engine, words, output):
            asked.append("--include-linked" in words)
            script = ("import json, sys; from pathlib import Path; Path(sys.argv[1]).write_bytes(b'x'); "
                      "print(json.dumps(dict(error=None, outputs=[], warnings=[] if " + str(asked[-1]) + " else [dict(id='office-links-left-out')])))")
            return [sys.executable, "-c", script, str(output), str(source)]

        self.core.build_command = command
        first = self.events(self.start("note.rtf", format="html", keep=False))[-1][2]
        again = self.events(self.start("note.rtf", format="html", keep=False, linked=True))[-1][2]
        self.assertEqual((first["linked"], again.get("linked"), asked), (["one.png"], None, [False, True]))
        for body in ({"file": "note.rtf", "linked": True}, {"file": "note.rtf", "format": "html", "keep": False, "linked": 1}):
            status, _, _ = self.ask("POST", "/api/build", body)
            self.assertEqual(status, 400)

    def test_a_failed_preview_says_why_and_no_private_name(self):
        self.core.shares = Path(self.tmp.name) / "shared"
        script = ("import json, sys; print(json.dumps(dict(error=dict(id='x', message='long', summary='No Typst for ' + sys.argv[1]), outputs=[])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        answer = self.events(self.start("report.md", format="txt", keep=False))[-1][2]
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["error"]["summary"], "No Typst for report.txt")

    def test_without_a_bin_no_undo_is_offered(self):
        from unittest.mock import patch
        result = self.sample_result()
        with patch("pdfmd_serve.undo.has_bin", return_value=False):
            status, answer, _ = self.ask("POST", "/api/result", {"id": result["id"], "output": "report.txt"})
        self.assertEqual(status, 200, answer)
        self.assertNotIn("undo", answer)

    @unittest.skipUnless(sys.platform == "darwin", "the Mac's bin")
    def test_the_macs_bin_gets_a_plain_name(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from pdfmd_serve import undo
        path = self.root / "-a 'note'.txt"
        path.write_bytes(b"x")
        with patch("pdfmd_serve.undo.subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertFalse(undo.recycle(path))                 # it says yes, but the file is still there
        self.assertEqual(run.call_args[0][0], ["/usr/bin/trash", str(path)])

    def test_recycle_status(self):
        from unittest.mock import patch
        from pdfmd_serve import windows_bin

        for status, returned, expected in ((0, 1, True), (0x270008, 1, True), (-1, 1, False), (0, None, False)):
            def recycle(handler, item, folder, flags, out):
                windows_bin.c.cast(out, windows_bin.c.POINTER(windows_bin.PTR))[0] = returned
                return status

            with self.subTest(status=status, returned=returned), patch.object(windows_bin, "method", return_value=recycle), \
                    patch.object(windows_bin, "release") as release:
                self.assertEqual(windows_bin.recycle(None, None, None), expected)
                self.assertEqual(release.call_count, int(bool(returned)))

    @unittest.skipUnless(os.name == "nt", "Windows Shell")
    def test_windows_bin_binding_without_moving_a_file(self):
        from pdfmd_serve import windows_bin
        path = self.root / "report.md"
        seen = []
        def stand_in(handler, item, bin_folder):
            seen.append(bool(handler and item and bin_folder))
            return False
        self.assertFalse(windows_bin.move(path, operation=stand_in))
        self.assertEqual(seen, [True])
        self.assertTrue(path.exists())

    def test_undo_word_media(self):
        from unittest.mock import patch
        (self.root / "letter.docx").write_bytes(b"original")
        self.core.shares = Path(self.tmp.name) / "shared"
        media = self.root / "sub/media"
        media.mkdir()
        (media / "old.png").write_bytes(b"old")
        script = ("import json, sys; from pathlib import Path; p=Path(sys.argv[1]); p.write_bytes(b'![plot](media/chart.png)'); "
                  "m=p.parent/'media'; m.mkdir(); (m/'old.png').write_bytes(b'old'); (m/'chart.png').write_bytes(b'plot'); "
                  "(m/'edited.png').write_bytes(b'original'); print(json.dumps(dict(error=None, outputs=[])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        result = self.events(self.start("letter.docx", format="markdown", keep=False))[-1][2]["result"]

        def save(name):
            status, answer, _ = self.ask("POST", "/api/result", {"id": result["id"], "output": "sub/" + name})
            self.assertEqual(status, 200, answer)
            return answer["undo"]

        def recycle(path):
            path.rename(self.root.parent / path.name)
            return True

        with patch("pdfmd_serve.undo.has_bin", return_value=True), patch("pdfmd_serve.undo.recycle", recycle):
            first = save("letter.md")
            (media / "edited.png").write_bytes(b"new")
            status, answer, _ = self.ask("POST", "/api/undo", {"ids": [first]})
            self.assertEqual(status, 200)
            self.assertFalse((media / "chart.png").exists())
            self.assertEqual((media / "edited.png").read_bytes(), b"new")
            self.assertEqual((media / "old.png").read_bytes(), b"old")
            self.assertEqual(answer["left"], [{"file": "sub/media/edited.png", "why": "changed"}])
            (media / "edited.png").write_bytes(b"original")
            second = save("second.md")
            save("third.md")
            self.ask("POST", "/api/undo", {"ids": [second]})
            self.assertTrue((media / "chart.png").exists(), "the third export now shares that picture")
            self.assertEqual((self.root / "letter.docx").read_bytes(), b"original")

    def test_undo_results(self):
        from unittest.mock import patch
        result = self.sample_result()
        names = ["-a 'note' файл.txt", "edited.txt", "replaced.txt", "offline.txt", "gone.txt"]
        ids = []
        for name in names:
            status, answer, _ = self.ask("POST", "/api/result", {"id": result["id"], "output": name})
            self.assertEqual(status, 200, answer)
            self.assertIn("undo", answer)
            ids.append(answer["undo"])
        (self.root / names[1]).write_bytes(b"change")  # the same length
        (self.root / names[2]).rename(self.root / "old")
        (self.root / names[2]).write_bytes(b"sample")
        (self.root / names[4]).rename(self.root / "away")
        attempted = []

        def bin_item(path):
            attempted.append(path.name)
            if path.name == names[3]:
                return False
            path.rename(self.root.parent / path.name)
            return True

        with patch("pdfmd_serve.undo.recycle", bin_item):
            self.assertEqual(self.ask("POST", "/api/undo", {"ids": [ids[0], "report.md"]})[0], 404)
            status, answer, _ = self.ask("POST", "/api/undo", {"ids": ids})
            self.assertEqual(status, 200, answer)
            self.assertEqual(answer["moved"], names[:1])
            self.assertEqual([item["file"] for item in answer["left"]], names[1:])
            self.assertTrue(all(item["why"] for item in answer["left"]))
            self.assertEqual(attempted, [names[0], names[3]])
            self.assertEqual(self.ask("POST", "/api/undo", {"ids": ids})[0], 404)
        self.assertEqual((self.root / "report.md").read_text(encoding="utf-8"), "# A\n")
        self.assertEqual((self.root / names[3]).read_bytes(), b"sample")

    def test_undo_direct_export(self):
        from unittest.mock import patch
        script = ("import json, sys; from pathlib import Path; p=Path(sys.argv[1]); p.write_bytes(b'new'); "
                  "print(json.dumps(dict(error=None, outputs=[dict(path=str(p), format='txt')])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        def export(**more):
            return self.events(self.start("report.md", format="txt", output="report.txt", **more))[-1][2]
        answer = export()
        self.assertIn("undo", answer)
        self.assertNotIn("undo", export(replace=True))
        with patch("pdfmd_serve.undo.recycle") as move:
            reply = self.ask("POST", "/api/undo", {"ids": [answer["undo"]]})[1]
            self.assertEqual(reply["moved"], [])
            move.assert_not_called()

    def test_undo_direct_picture_export(self):
        from unittest.mock import patch
        script = ("import json, sys; from pathlib import Path; folder=Path(sys.argv[1]).with_suffix(''); folder.mkdir(); "
                  "pages=[folder/'001.png',folder/'002.png']; [p.write_bytes(b'page') for p in pages]; "
                  "print(json.dumps(dict(error=None, outputs=[dict(path=str(p), format='png') for p in pages])))")
        self.core.build_command = lambda source, engine, words, output: [sys.executable, "-c", script, str(output)]
        end = self.events(self.start("report.md", format="png", output="report.png"))[-1][2]
        self.assertIn("undo", end)
        with patch("pdfmd_serve.undo.recycle", return_value=True) as move:
            answer = self.ask("POST", "/api/undo", {"ids": [end["undo"]]})[1]
            self.assertEqual(answer["moved"], ["report"])
            move.assert_called_once_with(self.root / "report")

    def test_undo_folder(self):
        from unittest.mock import patch
        saved = self.picture_result()
        self.assertIn("undo", saved)
        (self.root / "report/extra.txt").write_bytes(b"keep")
        with patch("pdfmd_serve.undo.recycle") as move:
            reply = self.ask("POST", "/api/undo", {"ids": [saved["undo"]]})[1]
            self.assertEqual(reply["left"][0]["file"], "report")
            move.assert_not_called()

    def test_preview_in_protected_archive(self):
        from types import SimpleNamespace
        self.core.archive = SimpleNamespace(protected=True, archive=Path("test.mdz"))
        try:
            request = {"file": "report.md", "format": "txt", "keep": False}
            for route in ("build", "result", "undo"):
                self.assertEqual(self.ask("POST", "/api/" + route, request)[0], 403)
            self.assertFalse(self.asked)
        finally:
            self.core.archive = None

    def test_result_belongs_only_to_its_server(self):
        result = self.sample_result()
        shared = self.core.shares
        url = "/api/result?id=" + result["id"]
        other = Core(self.root, shares=shared)
        self.addCleanup(other.close)
        self.assertEqual(other.handle("GET", url)[0], 404)
        self.assertEqual(self.ask("GET", url)[1], "sample")
        self.core.close()
        self.assertFalse(list(shared.rglob("report.txt")))
        self.assertEqual(self.ask("DELETE", url)[0], 404)

    def test_the_lines_come_first_and_the_record_ends_the_stream(self):
        job = self.start("report.md", engine="typst")
        found = self.events(job)
        self.assertEqual([(kind, data) for _, kind, data in found[:-1]], [("line", "AUTO  engine"), ("line", "OK    report.md  Ω")])
        self.assertEqual(found[-1][1], "end")
        end = found[-1][2]
        self.assertEqual((end["ok"], end["pdf"], end["result"]["status"], end["error"]), (True, "report.pdf", "ok", None))
        self.assertEqual(self.asked, [(self.root / "report.md", "typst")])
        # who asks later, or does not stream, gets the same
        status, whole, _ = self.ask("GET", f"/api/job/{job}")
        self.assertEqual((status, whole["state"], whole["lines"], whole["pdf"]), (200, "ended", ["AUTO  engine", "OK    report.md  Ω"], "report.pdf"))
        self.assertEqual(self.events(job, {"Last-Event-ID": "0"}), found[1:], "a stream that broke goes on where it was")

    def test_a_build_by_another_engine_names_the_place_of_its_notice(self):
        (self.root / "fallback.md").write_text("x\n", encoding="utf-8")
        (self.root / "fallback.pdf").write_bytes(b"%PDF")
        end = self.events(self.start("fallback.md"))[-1][2]
        self.assertEqual((end["ok"], end["pdf"], end["place"]), (True, "fallback.pdf", {"file": "fallback.md", "line": 9}))

    def test_a_failure_names_the_file_and_the_line(self):
        end = self.events(self.start("broken.md"))[-1][2]
        self.assertEqual((end["ok"], end["pdf"], end["place"]), (False, None, {"file": "broken.md", "line": 9}))
        self.assertEqual(end["error"]["message"], "Undefined control sequence.")

    def test_a_pdf_outside_the_project_has_no_project_name(self):
        end = self.events(self.start("away.md"))[-1][2]
        self.assertEqual((end["ok"], end["pdf"]), (True, None))

    def test_an_answer_that_is_no_record_is_a_failed_build(self):
        end = self.events(self.start("garbage.md"))[-1][2]
        self.assertEqual((end["ok"], end["error"]["id"], end["result"]), (False, "build-failed", None))

    @unittest.skipIf(os.name == "nt", "asks ps about the processes")
    def test_a_stopped_build_ends_with_everything_it_started(self):
        job = self.start("slow.md")
        pids = self.pids()
        # one build at a time: the second is told which one runs
        status, busy, _ = self.ask("POST", "/api/build", {"file": "report.md"})
        self.assertEqual((status, busy["code"], busy["job"]), (409, "build_running", job))
        self.assertEqual(self.ask("GET", f"/api/job/{job}")[1]["state"], "running")
        self.assertEqual(self.ask("DELETE", f"/api/job/{job}")[0], 200)
        end = self.events(job)[-1]
        self.assertNotIn("Traceback", str(self.events(job)))
        self.assertEqual((end[1], end[2]["ok"], end[2]["stopped"], end[2]["error"]["id"]), ("end", False, True, "build-stopped"))
        until(lambda: not any(alive(pid) for pid in pids))
        self.assertFalse((self.root / ".scratch").exists(), "it was asked to end before it was killed, and tidied up")
        self.assertEqual(self.ask("DELETE", f"/api/job/{job}")[0], 200, "stopping twice is no error")
        self.assertTrue(self.events(self.start("report.md"))[-1][2]["ok"], "the next build starts")

    @unittest.skipIf(os.name == "nt", "asks ps about the processes")
    def test_closing_the_project_stops_its_build(self):
        self.start("slow.md")
        pids = self.pids()
        self.core.close()
        until(lambda: not any(alive(pid) for pid in pids))
        status, answer, _ = self.ask("POST", "/api/build", {"file": "report.md"})
        self.assertEqual((status, answer["code"]), (503, "closing"), "nothing starts after the end")

    @unittest.skipIf(os.name == "nt", "asks ps about the processes")
    def test_a_build_whose_pipes_are_held_can_be_stopped(self):
        job = self.start("held.md")
        pids = self.pids()
        until(lambda: self.core.job.process.poll() is not None)
        self.assertEqual(self.ask("GET", f"/api/job/{job}")[1]["state"], "running")
        self.ask("DELETE", f"/api/job/{job}")
        self.assertTrue(self.events(job)[-1][2]["stopped"])
        until(lambda: not any(alive(pid) for pid in pids))
        self.assertTrue(self.events(self.start("report.md"))[-1][2]["ok"])

    def test_a_record_of_an_unknown_shape_ends_the_build_all_the_same(self):
        end = self.events(self.start("odd.md"))[-1][2]
        self.assertEqual((end["ok"], end["error"]["id"]), (False, "build-failed"))

    def test_what_is_refused(self):
        for body, status, code in (({"file": "report.md", "args": ["--shell"]}, 400, "body"), ({"file": "ghost.md"}, 404, "no_file"),
                                   ({"file": "../x.md"}, 403, "outside"), ({}, 400, "path"), ({"file": "sub"}, 404, "no_file"),
                                   ({"file": "report.md", "engine": 5}, 400, "body"), ({"file": "report.md", "engine": "a\0b"}, 400, "body"),
                                   ({"file": "report.md", "engine": "./pdflatex"}, 400, "body"), ({"file": "report.md", "engine": "sub\\x.exe"}, 400, "body"),
                                   ({"file": "report.md", "engine": "--shell-escape"}, 400, "body")):
            with self.subTest(body=body):
                answer = self.ask("POST", "/api/build", body)
                self.assertEqual((answer[0], answer[1]["code"]), (status, code))
        self.assertEqual(self.asked, [], "nothing was started")
        self.assertEqual(self.ask("GET", "/api/job/0123456789abcdef")[1]["code"], "no_job")
        self.assertEqual(self.ask("GET", "/api/job/0123456789abcdef/events")[0], 404)
        self.assertEqual(self.ask("PUT", "/api/job/0123456789abcdef", {})[0], 405)
        self.assertEqual(self.ask("GET", "/api/build")[0], 405)
        job = self.start("report.md")
        self.assertEqual(self.ask("GET", f"/api/job/{job}/events", headers={})[0], 403, "the stream needs the token")
        self.assertEqual(self.ask("POST", "/api/build", {"file": "report.md"}, {**TOKEN, "Origin": "http://evil.example"})[0], 403)

    def test_the_export_table(self):
        from unittest.mock import patch
        import pdfmd  # noqa: F401  (bind the core, as in the running server)
        with patch("subprocess.Popen", side_effect=AssertionError("listing must not start a program")):
            status, answer, _ = self.ask("GET", "/api/formats")
        rows = answer["formats"]
        self.assertEqual((status, len({row["id"] for row in rows})), (200, len(rows)))
        self.assertEqual([row["id"] for row in rows][:2], ["md", "pdf"])
        for row in rows:
            office = {"office"} if row["programs"] and row["pdfmd"][1] == "pdf" else set()
            self.assertEqual(set(row), {"id", "title", "extension", "menu", "pdfmd", "needs", "programs"} | office)
            self.assertLessEqual({p["name"] for p in row.get("office", ())}, {"soffice"})
            self.assertTrue(row["pdfmd"] == ["--merge"] or row["pdfmd"][0] == "-t", row)

        from pdfmd_bridge import converters
        by_id = {row["id"]: row["programs"] for row in rows}
        self.assertEqual([p["name"] for p in by_id["epub"]], converters.builtins()["epub"])
        self.assertIn("typst", [p["name"] for p in by_id["pdf"]])
        self.assertNotIn("tex", [p["name"] for p in by_id["pdf"]])
        self.assertEqual([p["name"] for p in by_id["mediawiki"]], ["pandoc"])
        self.assertEqual((by_id["png"], by_id["md"]), ([], []))
        for choices in by_id.values():
            for p in choices:
                self.assertEqual(set(p), {"name", "title", "found"})
                self.assertIsInstance(p["found"], bool)

    @unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
    def test_program_that_made_the_preview(self):
        self.core.shares = Path(self.tmp.name) / "shared"
        self.core.build_command = lambda source, engine, words, output: [
            sys.executable, str(ROOT / "pdfmd.py"), "--json", *words, "--out=" + str(output), str(source)]
        end = self.events(self.start("report.md", format="txt", program="pandoc", keep=False))[-1][2]
        self.assertTrue(end["ok"], end)
        self.assertEqual(end["result"].get("engine"), {"used": "pandoc"})
        self.assertFalse((self.root / "report.txt").exists())

    @unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
    def test_auto_writer_uses_the_completed_route(self):
        self.core.shares = Path(self.tmp.name) / "shared"
        self.core.build_command = lambda source, engine, words, output: [
            sys.executable, str(ROOT / "pdfmd.py"), "--json", *words, "--out=" + str(output), str(source)]
        end = self.events(self.start("report.md", format="txt", output="report.txt"))[-1][2]
        self.assertTrue(end["ok"], end)
        self.assertEqual(end["result"]["engine"]["used"], "pandoc", end["result"]["routes"])
        preview = self.events(self.start("report.md", format="txt", keep=False))[-1][2]
        self.assertEqual(preview["result"]["engine"]["used"], "pandoc")

    def test_select_program(self):
        self.core.which = lambda name: "installed"
        self.events(self.start("report.md", format="epub", output="out.epub", program="pandoc"))
        self.events(self.start("report.md", format="pdf", output="out.pdf", program="typst"))
        self.events(self.start("report.md", format="mediawiki", output="out.wiki", program="pandoc"))
        self.assertEqual(self.asked[2][2]["words"], ("-t", "mediawiki"))
        self.assertEqual(self.asked[0][2]["words"], ("-t", "epub", "--converter", "epub=pandoc"))
        self.assertEqual(self.asked[1][2]["words"], ("-t", "pdf", "-e", "typst"))

    def test_program_refused(self):
        request = {"file": "report.md", "format": "txt", "keep": False}
        for value in ["--engine", "../typst", "typst", "pandoc,soffice", ["pandoc"], None, "", "kit"]:
            status, answer, _ = self.ask("POST", "/api/build", {**request, "program": value})
            self.assertEqual((status, answer["code"]), (400, "program"), value)
        self.assertEqual(self.ask("POST", "/api/build", {"file": "report.md", "program": "typst"})[0], 400)
        self.assertFalse(self.asked)

    def test_an_office_file_becomes_a_pdf_through_libreoffice_only(self):
        """pdfmd would take LibreOffice whatever the request says, so another name is refused, not passed over in silence."""
        self.core.which = lambda name: "installed"
        (self.root / "letter.docx").write_bytes(b"PK")
        for name in ("typst", "xelatex", "calibre"):
            status, answer, _ = self.ask("POST", "/api/build", {"file": "letter.docx", "format": "pdf", "keep": False, "program": name})
            self.assertEqual((status, answer["code"]), (400, "program"), name)
        self.events(self.start("letter.docx", format="pdf", output="a.pdf", program="soffice"))
        self.events(self.start("letter.docx", format="odt", output="a.odt", program="pandoc"))
        self.assertEqual([asked[2]["words"] for asked in self.asked], [("-t", "pdf", "-e", "soffice"), ("-t", "odt", "--converter", "odt=pandoc")])

    def test_program_missing(self):
        self.core.which = lambda name: None
        for target, program in [("pdf", "typst"), ("epub", "pandoc")]:
            request = {"file": "report.md", "format": target, "keep": False, "program": program}
            status, answer, _ = self.ask("POST", "/api/build", request)
            self.assertEqual((status, answer["code"]), (409, "converter-missing"))
        self.assertFalse(self.asked)

    def test_an_export_names_a_format_and_a_file(self):
        self.events(self.start("report.md", format="docx", output="sub/out.docx"))
        self.events(self.start("report.md", format="pdf:typst", output="report.pdf"))
        self.assertEqual(self.asked, [(self.root / "report.md", "", {"words": ("-t", "docx"), "output": self.root / "sub/out.docx"}),
                                      (self.root / "report.md", "", {"words": ("-t", "pdf", "-e", "typst"), "output": self.root / "report.pdf"})])

    def test_an_export_replaces_a_file_only_when_told_to(self):
        (self.root / "out.docx").write_bytes(b"mine")
        (self.root / "pic").mkdir()
        for output, format, there in (("out.docx", "docx", "out.docx"), ("sub/../out.docx", "docx", "out.docx"), ("pic.png", "png", "pic/")):
            with self.subTest(output=output):
                body = {"file": "report.md", "format": format, "output": output}
                status, answer, _ = self.ask("POST", "/api/build", body)
                self.assertEqual((status, answer["code"], answer["exists"]), (409, "exists", there))
                self.assertEqual(self.asked, [])
                self.events(self.start(**body, replace=True))
                self.assertEqual(len(self.asked), 1)
                self.asked.clear()
        self.events(self.start("report.md", format="docx", output="pic.docx"))      # a folder of that name is in the way of pictures only

    def test_what_an_export_refuses(self):
        export = {"file": "report.md", "format": "docx", "output": "a.docx"}
        for change, status, code in (({"format": "exe"}, 400, "format"), ({"format": ["docx"]}, 400, "format"), ({"format": None}, 400, "format"),
                                     ({"output": "../a.docx"}, 403, "outside"), ({"output": ".git/a.docx"}, 403, "outside"), ({"output": ""}, 400, "path"),
                                     ({"output": None}, 400, "path"), ({"output": "sub"}, 400, "output"), ({"output": "."}, 400, "output"),
                                     ({"output": "report.md", "replace": True}, 400, "output_is_source"),
                                     ({"output": "sub/../report.md", "replace": True}, 400, "output_is_source"),
                                     ({"engine": "typst"}, 400, "body"), ({"replace": "yes"}, 400, "body"), ({"words": ["--lua-filter=x"]}, 400, "body")):
            with self.subTest(change=change):
                answer = self.ask("POST", "/api/build", {**export, **change})
                self.assertEqual((answer[0], answer[1]["code"]), (status, code))
        self.assertEqual(self.ask("POST", "/api/build", {"file": "report.md", "output": "a.pdf"})[1]["code"], "body")
        self.assertEqual(self.asked, [], "nothing was started")

    def test_a_core_without_a_builder_says_so(self):
        status, answer = Core(self.root).handle("POST", "/api/build", {"file": "report.md"})
        self.assertEqual((status, answer["code"]), (501, "no_build"))


class CommandLine(unittest.TestCase):
    def serve(self, folder):
        process = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "pdfmd"), "--serve"], cwd=folder, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                   env={**os.environ, "PDFMD_CONFIG": ""})
        self.addCleanup(process.communicate, timeout=30)
        return process, json.loads(process.stdout.readline())

    def request(self, info, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=60)
        try:
            connection.request(method, path, body=None if body is None else json.dumps(body), headers={"Authorization": "Bearer " + info["token"]})
            return connection.getresponse().read().decode("utf-8")
        finally:
            connection.close()

    def test_the_server_builds_a_real_document(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            (folder / "doc.md").write_text("# Hello\n\nText.\n", encoding="utf-8")
            process, info = self.serve(folder)
            self.addCleanup(process.kill)
            job = json.loads(self.request(info, "POST", "/api/build", {"file": "doc.md", "engine": "inkmd"}))["job"]
            found = parse_events(self.request(info, "GET", f"/api/job/{job}/events"))
            self.assertEqual((found[-1][1], found[-1][2]["ok"], found[-1][2]["pdf"]), ("end", True, "doc.pdf"), found)
            self.assertTrue((folder / "doc.pdf").read_bytes().startswith(b"%PDF-"))
            if os.name != "nt":                       # a server told to end closes the project (and with it a build) and says 0
                process.send_signal(signal.SIGTERM)
                self.assertEqual(process.wait(30), 0)
            process.kill()                            # Windows removes no folder that a process still works in
            process.wait(30)

    @unittest.skipIf(os.name == "nt", "signals of POSIX")
    def test_two_signals_at_once_still_end_the_build(self):
        script = r'''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from pdfmd_serve import Core, run
root = Path(sys.argv[2])
core = Core(root, build_command=lambda source, engine: [sys.executable, "-X", "utf8", str(root.parent / "fake.py"), str(source)])
sys.exit(run(core, root, announce=lambda info: (core.start_build({}, {"file": "slow.md"}), print("ready", flush=True))))
'''
        for pair, ignored in (((signal.SIGHUP, signal.SIGTERM), False), ((signal.SIGINT, signal.SIGINT), False),
                              ((signal.SIGTERM, signal.SIGHUP), False), ((signal.SIGINT, signal.SIGTERM), True)):
            before = signal.signal(signal.SIGINT, signal.SIG_IGN if ignored else signal.default_int_handler)
            self.addCleanup(signal.signal, signal.SIGINT, before)
            with self.subTest(pair=pair, ignored=ignored), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve() / "proj"
                root.mkdir()
                (root / "slow.md").write_text("# A\n", encoding="utf-8")
                (root.parent / "fake.py").write_text(FAKE, encoding="utf-8")
                server = subprocess.Popen([sys.executable, "-c", script, str(ROOT / "lib"), str(root)], stdout=subprocess.PIPE, text=True, encoding="utf-8")
                try:
                    self.assertEqual(server.stdout.readline().strip(), "ready")
                    until(lambda: (root / "pids").exists() and (root / "pids").read_text(encoding="utf-8").endswith("."))
                    pids = [int(pid) for pid in (root / "pids").read_text(encoding="utf-8").split()[:-1]]
                    for number in pair:
                        server.send_signal(number)
                        time.sleep(0.005)
                    # The second signal may come when the server has ended its build and given the signals back: it ends the process then.
                    self.assertIn(server.wait(30), (0, -pair[1]))
                    self.assertFalse((root / ".scratch").exists(), "the build could tidy up")
                    until(lambda: not any(alive(pid) for pid in pids))
                finally:
                    server.kill()
                    server.communicate(timeout=30)


@unittest.skipUnless(NODE, "needs node")
class Page(unittest.TestCase):
    def test_the_page_follows_a_build_and_can_stop_it(self):
        script = r'''
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const asked = [], streams = [];
let started = {status: 202, body: {job: "ab12"}}, alive = true, gate = null;
class EventSource {
  constructor(url) { this.url = url; this.on = {}; streams.push(this); }
  addEventListener(kind, f) { this.on[kind] = f; }
  close() { this.closed = true; }
}
const context = {FIXTURES: {settingsSchema: [], syntaxes: {roles: []}}, location: {protocol: "http:", hash: ""}, performance, EventSource, setTimeout, clearTimeout,
  fetch: async (url, opts = {}) => {
    asked.push([opts.method || "GET", url, opts.body ? JSON.parse(opts.body) : null]);
    if (url === "/api/build" && gate) await gate;
    if (url === "/api/build") return {ok: started.status < 400, status: started.status, json: async () => started.body};
    if (url.startsWith("/api/job/") && !alive) throw new Error("no server");
    return {ok: true, status: 200, json: async () => ({api: 1})};
  }};
context.window = context;
vm.runInNewContext(fs.readFileSync(path.join(process.argv[1], "js/api.js"), "utf8"), context);
const api = context.api, tick = () => new Promise(r => setTimeout(r, 5)), plain = v => JSON.parse(JSON.stringify(v));
(async () => {
  let lines = [], done = api.build({file: "a.md", engine: "typst"}, l => lines.push(l)); await tick();
  assert.deepEqual(plain(asked.at(-1)), ["POST", "/api/build", {file: "a.md", engine: "typst"}]);
  assert.equal(streams[0].url, "/api/job/ab12/events");
  streams[0].on.line({data: '"AUTO  engine"'});
  streams[0].on.end({data: JSON.stringify({ok: true, pdf: "a b.pdf", place: null, error: null, result: {timings: {total_s: 2.5}}})});
  let r = await done;
  assert.deepEqual(lines, ["AUTO  engine"]); assert.equal(streams[0].closed, true);
  assert.deepEqual([r.ok, r.output, r.seconds, r.summary], [true, "a b.pdf", 2.5, ""]);
  assert.match(await api.pdfUrl("a b.pdf"), /^\/api\/raw\?path=a%20b\.pdf&v=/);

  done = api.build({file: "a.md"}, () => {}); await tick(); await api.stopBuild();
  assert.deepEqual(plain(asked.at(-1)), ["DELETE", "/api/job/ab12", null]);
  streams[1].on.end({data: JSON.stringify({ok: false, stopped: true, pdf: null, place: null, error: {id: "build-stopped", message: "stopped"}, result: null})});
  r = await done; assert.deepEqual([r.ok, r.stopped], [false, true]);

  done = api.build({file: "a.md"}, () => {}); await tick();
  streams[2].on.end({data: JSON.stringify({ok: false, pdf: null, place: {file: "a.md", line: 9}, error: {message: "Undefined", summary: "Undefined: \\\\x"}, result: {timings: {}}})});
  r = await done; assert.deepEqual(plain([r.failed, r.message, r.summary, r.place]), [true, "Undefined", "Undefined: \\\\x", {file: "a.md", line: 9}]);

  let begun = 0;           // an export: another body
  done = api.build({file: "a.md", format: "pdf:typst", output: "b.pdf", started: () => begun++}, () => {}); await tick();
  assert.deepEqual(plain(asked.at(-1)), ["POST", "/api/build", {file: "a.md", format: "pdf:typst", output: "b.pdf", replace: false}]); assert.equal(begun, 1);
  streams.at(-1).on.end({data: JSON.stringify({ok: true, pdf: "b.pdf", outputs: ["b.pdf"], place: null, error: null, result: {timings: {total_s: 1}}})});
  r = await done; assert.deepEqual(plain(r.outputs), ["b.pdf"]); const seen = streams.length;
  for (const [code, more] of [["exists", {exists: "b.pdf"}], ["build_running", {job: "ff"}]]) {
    started = {status: 409, body: {error: "no", code, ...more}}; r = await api.build({file: "a.md", format: "pdf", output: "b.pdf", started: () => begun++}, () => {});
    assert.deepEqual([r.ok, r.code, r.exists], [false, code, more.exists]); }
  assert.equal(begun, 1); assert.equal(streams.length, seen, "another build is not taken for the export"); started = {status: 202, body: {job: "ab12"}};

  let release; gate = new Promise(r => { release = r; });          // Stop pressed before the server has answered the start
  done = api.build({file: "a.md"}, () => {}); const stopping = api.stopBuild(); await tick();
  assert.equal(asked.at(-1)[0], "POST"); release(); await stopping;
  assert.deepEqual(plain(asked.at(-1)), ["DELETE", "/api/job/ab12", null]); gate = null; await tick();
  streams.at(-1).on.end({data: JSON.stringify({ok: false, stopped: true, pdf: null, place: null, error: {message: "stopped"}, result: null})}); await done;
  const before = asked.length; await api.stopBuild(); assert.equal(asked.length, before, "nothing runs: nothing is asked");

  started = {status: 404, body: {error: "no such file", code: "no_file"}};
  r = await api.build({file: "a.md"}, () => {}); assert.deepEqual([r.ok, r.failed, r.message], [false, true, "no such file"]);

  // the page was loaded again while a build ran: it follows that one, and can stop it
  started = {status: 409, body: {error: "a build is running", code: "build_running", job: "0ld1"}}; lines = [];
  done = api.build({file: "a.md"}, l => lines.push(l)); await tick();
  assert.equal(streams.at(-1).url, "/api/job/0ld1/events"); assert.match(lines[0], /already running/);
  await api.stopBuild(); assert.deepEqual(plain(asked.at(-1)), ["DELETE", "/api/job/0ld1", null]);
  streams.at(-1).on.end({data: JSON.stringify({ok: true, pdf: "a.pdf", place: {file: "a.md", line: 3}, error: null, result: {timings: {total_s: 1}, notice: {summary: "Built with typst"}}})});
  r = await done; assert.deepEqual(plain([r.ok, r.summary, r.place]), [true, "Built with typst", {file: "a.md", line: 3}]);

  started = {status: 202, body: {job: "cd34"}};
  done = api.build({file: "a.md"}, () => {}); await tick();
  await streams.at(-1).onerror(); assert.ok(!streams.at(-1).closed, "the server is there: the stream comes back by itself");
  alive = false; await streams.at(-1).onerror();
  r = await done; assert.deepEqual([r.ok, r.failed, streams.at(-1).closed], [false, true, true]); assert.match(r.message, /server/);
})().catch(e => {console.error(e); process.exitCode = 1;});
'''
        done = subprocess.run([NODE, "-e", script, str(WEB)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", timeout=30, env={**os.environ})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
