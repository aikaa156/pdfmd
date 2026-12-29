"""Pictures from the web in the live view: only on a request of the page itself, never from this computer's own network, within a size and a time."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
import tempfile  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from pdfmd_serve import web_picture  # noqa: E402
from pdfmd_serve.core import Core  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
SVG = b"<svg xmlns='http://www.w3.org/2000/svg'/>"


class Addresses(unittest.TestCase):
    def test_only_public_addresses_are_asked(self):
        for address in ("127.0.0.1", "10.0.0.1", "172.16.3.4", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255",
                        "::1", "::", "fe80::1%en0", "fc00::1", "fec0::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:192.168.1.1", "::127.0.0.1",
                        "2002:7f00:1::1", "64:ff9b::192.168.1.1", "64:ff9b:1::1"):
            with self.subTest(address=address):
                self.assertFalse(web_picture.public(address))
        for address in ("8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8", "64:ff9b::8.8.8.8"):
            with self.subTest(address=address):
                self.assertTrue(web_picture.public(address))


class Fetch(unittest.TestCase):
    def setUp(self):
        self.asked, self.answers = [], {}
        outer = self

        class Web(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.asked.append((self.path, dict(self.headers)))
                status, headers, body = outer.answers[self.path]
                if callable(body):
                    return body(self)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.web = ThreadingHTTPServer(("127.0.0.1", 0), Web)
        self.web.daemon_threads = True
        threading.Thread(target=self.web.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        self.port = self.web.server_address[1]
        self.base = f"http://pictures.test:{self.port}"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "a.md").write_text("# A\n", encoding="utf-8")

    def names(self, table, public=("127.0.0.1",)):
        """The names of a test's web, and which numbers count as public there."""
        real = socket.getaddrinfo

        def look_up(host, port, *rest, **more):
            if host.replace(".", "").isdigit():         # the connection to a number that was checked
                return real(host, port, *rest, **more)
            if host not in table:
                raise socket.gaierror("unknown")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in table[host]]
        for patch in (mock.patch.object(web_picture.socket, "getaddrinfo", look_up), mock.patch.object(web_picture, "public", lambda address: address in public)):
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self, url, **limits):
        core = Core(self.root, **limits)
        status, answer = core.handle("POST", "/api/picture", {"url": url})
        if isinstance(answer, dict):
            return status, answer["code"], answer["error"]
        with answer.file:
            return status, answer.mime, answer.file.read()

    def test_pictures_are_known_by_what_they_are(self):
        self.names({"pictures.test": ["127.0.0.1"]})
        self.answers = {"/a.png": (200, {"Content-Type": "text/html"}, PNG), "/b": (200, {"Content-Type": "image/svg+xml; charset=utf-8"}, SVG), "/c.svg": (200, {"Content-Type": "text/plain"}, SVG),
                        "/page.png": (200, {"Content-Type": "image/png"}, b"<html>sign in</html>"), "/gone.png": (404, {}, b""), "/packed.svg": (200, {"Content-Type": "image/svg+xml", "Content-Encoding": "gzip"}, SVG),
                        "/%C3%A9.png?q=1": (200, {}, PNG)}
        self.assertEqual(self.ask(self.base + "/a.png"), (200, "image/png", PNG))
        self.assertEqual(self.ask(self.base + "/b"), (200, "image/svg+xml", SVG))
        self.assertEqual(self.ask(self.base + "/c.svg"), (200, "image/svg+xml", SVG))
        self.assertEqual(self.ask(self.base + "/\u00e9.png?q=1#part"), (200, "image/png", PNG))
        for path, code in (("/page.png", "not_a_picture"), ("/gone.png", "picture"), ("/packed.svg", "not_a_picture")):
            with self.subTest(path=path):
                self.assertEqual(self.ask(self.base + path)[:2], (502, code))
        told = self.asked[0][1]
        self.assertEqual({key.lower() for key in told}, {"host", "user-agent", "accept", "accept-encoding"}, "nothing about the person or the document")
        self.assertEqual(told["User-Agent"], "pdfmd")

    def test_the_own_network_is_not_asked_not_even_after_a_redirect(self):
        self.names({"pictures.test": ["127.0.0.1"], "router.test": ["192.168.1.1"], "both.test": ["192.168.1.1", "127.0.0.1"]})
        self.answers = {"/a.png": (200, {}, PNG), "/in": (302, {"Location": "http://router.test/x.png"}, b""), "/on": (301, {"Location": "a.png"}, b""), "/round": (302, {"Location": "/round"}, b""),
                        "/file": (302, {"Location": "file:///etc/hosts"}, b"")}
        self.assertEqual(self.ask("http://router.test/x.png")[:2], (403, "own_network"))
        self.assertEqual(self.ask(self.base + "/in")[:2], (403, "own_network"))
        self.assertEqual(self.ask(self.base + "/on")[:2], (200, "image/png"))
        self.assertEqual(self.ask(self.base + "/round")[:2], (502, "picture"))
        self.assertEqual(self.ask(self.base + "/file")[:2], (400, "url"))
        self.assertEqual(self.ask(f"http://both.test:{self.port}/a.png")[:2], (200, "image/png"), "only its public number is asked")
        self.assertEqual(self.ask("http://nowhere.test/a.png")[:2], (502, "picture"))

    def test_the_real_check_refuses_this_computer(self):
        for url in (f"http://127.0.0.1:{self.port}/a.png", f"http://localhost:{self.port}/a.png", f"http://2130706433:{self.port}/a.png"):
            with self.subTest(url=url):
                self.assertIn(self.ask(url)[1], ("own_network", "picture"))
        self.assertEqual(self.asked, [])

    def test_other_addresses_are_refused(self):
        for url in (None, 5, "", "a.png", "file:///etc/hosts", "ftp://pictures.test/a.png", "http://", "http://me:secret@pictures.test/a.png", "http://[::1", "http://pictures.test:99999/a.png",
                    "http://a..b/x.png", "http://" + "a" * 70 + ".test/x.png"):
            with self.subTest(url=url):
                self.assertEqual(self.ask(url)[:2], (400, "url"))

    def test_size_and_time_are_limited(self):
        def slow(handler):
            handler.send_response(200)
            handler.end_headers()
            try:
                for _ in range(200):
                    handler.wfile.write(b"0")
                    handler.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass

        def slow_head(handler):
            try:
                handler.wfile.write(b"HTTP/1.1 200 OK\r\n")
                for _ in range(200):
                    handler.wfile.write(b"X: 0\r\n")
                    handler.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass

        self.names({"pictures.test": ["127.0.0.1"]})
        self.answers = {"/a.png": (200, {}, PNG), "/slow": (200, {}, slow), "/head": (200, {}, slow_head), "/short.png": (200, {"Content-Length": "900"}, PNG)}
        self.assertEqual(self.ask(self.base + "/a.png", max_picture_bytes=len(PNG))[0], 200)
        status, code, says = self.ask(self.base + "/a.png", max_picture_bytes=len(PNG) - 1)
        self.assertEqual((status, code), (502, "picture"))
        self.assertIn("serve-picture-mb", says)
        for path in ("/slow", "/head"):
            with self.subTest(path=path):
                started = time.monotonic()
                self.assertIn("serve-picture-seconds", self.ask(self.base + path, picture_seconds=0.4)[2])
                self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(self.ask(self.base + "/short.png")[:2], (502, "picture"), "half a picture is none")
        asked = len(self.asked)
        for off in ({"max_picture_bytes": 0}, {"picture_seconds": 0}):
            with self.subTest(off=off):
                self.assertEqual(self.ask(self.base + "/a.png", **off)[:2], (403, "pictures_off"))
        self.assertEqual(len(self.asked), asked)

    def test_the_settings_reach_the_server(self):
        import pdfmd  # noqa: F401 - binds the core that the command reads
        from pdfmd_base import core
        from pdfmd_serve import commands
        self.addCleanup(os.chdir, os.getcwd())
        for options, expected in (({}, (20 * 1048576, 15)), ({"serve-picture-mb": 0.5, "serve-picture-seconds": 0.5}, (524288, 0.5)), ({"serve-picture-mb": 0, "serve-picture-seconds": -1}, (0, None))):
            with self.subTest(options=options), mock.patch.object(core, "config_options", lambda: options):
                studio = commands.serve_core(self.root)
                self.assertEqual((studio.max_picture_bytes, studio.picture_seconds), expected)

    def test_a_document_cannot_ask_by_an_address(self):
        """`<img src="/api/picture?url=...">` in a text is a GET, which has no answer."""
        self.assertEqual(Core(self.root).handle("GET", "/api/picture?url=http://pictures.test/a.png")[0], 405)


if __name__ == "__main__":
    unittest.main()
