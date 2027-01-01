"""An opened `.mdz` in a real browser without a window: MDZip's hostile file (T-016 of its specification) and the way from read only to a saved file.

Needs Pandoc, node 22 or newer and Chrome, Chromium or Edge (`PDFMD_TEST_BROWSER` names another one). A CI run does it only when that variable is set."""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "vendor" / "mdzip-spec" / "fixtures"
PLACES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
          r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


@functools.lru_cache(maxsize=None)
def missing(pandoc: bool = True) -> str:
    """What this computer lacks, else "" (the browser is `browser()`)."""
    if os.environ.get("CI") and not os.environ.get("PDFMD_TEST_BROWSER"):
        return "a CI run names the browser in PDFMD_TEST_BROWSER"
    node = shutil.which("node")
    if not node or pandoc and not shutil.which("pandoc"):
        return "needs node and Pandoc" if pandoc else "needs node"
    said = subprocess.run([node, "-p", "typeof WebSocket"], capture_output=True, text=True, encoding="utf-8", timeout=30).stdout.strip()
    return "needs node 22 or newer" if said != "function" else "" if browser() else "needs Chrome, Chromium or Edge"


def browser() -> str | None:
    named = os.environ.get("PDFMD_TEST_BROWSER")
    return named or next((found for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge") if (found := shutil.which(name))), None) \
        or next((place for place in PLACES if Path(place).is_file()), None)


# waits for what is to happen, not for a time that a busy machine misses
WAIT = '''const soon = async what => { for (let i = 0; i < 400; i++) { const r = await what(); if (r) return r; await new Promise(r => setTimeout(r, 50)); } throw new Error("did not happen: " + what); };
const $ = s => document.querySelector(s), press = (box, label) => { const b = [...$(box).querySelectorAll("button")].find(b => b.textContent === label); if (!b) throw new Error("no button " + label + " in: " + $(box).textContent); b.click(); };
await soon(() => $("#live").children.length && window.__app.cur);
'''


class InABrowser(unittest.TestCase):
    def setUp(self):
        if missing():
            self.skipTest(missing())
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.env = {**os.environ, "XDG_CONFIG_HOME": str(self.root / "cfg"), "APPDATA": str(self.root / "cfg"), "XDG_DATA_HOME": str(self.root / "data"),
                    "LOCALAPPDATA": str(self.root / "data"), "XDG_CACHE_HOME": str(self.root / "cache"), "PDFMD_NO_PROMPT": "1"}

    def in_page(self, archive: Path, script: str, shown: str = ""):
        server = subprocess.Popen([sys.executable, str(ROOT / "pdfmd.py"), "--serve", str(archive)], cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", env=self.env)
        try:
            url = json.loads(server.stdout.readline())["url"]
            shot = os.environ.get("PDFMD_TEST_SCREENSHOTS")
            done = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "page_in_browser.js"), browser(), url, *([str(Path(shot, self.id().split(".")[-1] + shown + ".png"))] if shot else [])],
                                  input=WAIT + script, capture_output=True, text=True, encoding="utf-8", timeout=90, env=self.env)
        finally:
            server.terminate()
            server.communicate(timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def test_hostile_content_reaches_nobody(self):
        cases = json.loads((FIXTURES / "hostile-content-cases.json").read_text(encoding="utf-8"))
        asked = []

        class Canary(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_):
                pass
        try:
            canary = HTTPServer(("127.0.0.1", int(cases["canary"].rsplit(":", 1)[1])), Canary)
        except OSError as error:
            self.skipTest(f"the port that the file names is taken: {error}")
        threading.Thread(target=canary.serve_forever, daemon=True).start()
        self.addCleanup(canary.server_close)
        self.addCleanup(canary.shutdown)
        archive = self.root / "hostile-content.mdz"
        shutil.copyfile(FIXTURES / "hostile-content.mdz", archive)
        seen = self.in_page(archive, '''
          await soon(() => [...document.querySelectorAll("#live img")].some(i => i.alt === "archive image" && i.complete && i.naturalWidth));
          const link = [...document.querySelectorAll("#live a")].find(a => /javascript-link/.test(a.textContent)); if (link) link.click();
          await new Promise(r => setTimeout(r, 3000));      // the specification's "a few seconds"
          return {here: location.pathname, bar: $("#mdzBar").textContent, scripts: [...document.querySelectorAll("#live *")].filter(e => [e.getAttribute("href"), e.getAttribute("src"), e.getAttribute("xlink:href")].some(v => /^[\\x00-\\x20]*javascript:/i.test(v || ""))).map(e => e.outerHTML)};''')
        self.assertEqual([path for path in asked if path != "/favicon.ico"], [])
        self.assertEqual(seen["scripts"], [])
        self.assertIn("Enable Editing", seen["bar"])

    def test_pictures_from_the_web_wait_for_the_button(self):
        """A stranger's text asks for nothing by itself. The button has pdfmd fetch the pictures, which refuses this computer; what it brings is shown, and stays for the next render."""
        asked = []

        class Canary(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_):
                pass
        canary = HTTPServer(("127.0.0.1", 0), Canary)
        threading.Thread(target=canary.serve_forever, daemon=True).start()
        self.addCleanup(canary.server_close)
        self.addCleanup(canary.shutdown)
        here = f"http://127.0.0.1:{canary.server_address[1]}"
        archive = self.root / "web.mdz"
        with zipfile.ZipFile(archive, "w") as made:
            made.writestr("report.md", f"# Badges\n\n![Build]({here}/a.png) <picture><source srcset=\"{here}/dark.png\"><img src=\"{here}/b.png\" srcset=\"{here}/b2.png 2x\"></picture>\n\n![Own](own.png)\n\n"
                                       f"<img src=\"/api/picture?url={here}/c.png\">\n")
            made.writestr("own.png", b"\x89PNG\r\n\x1a\n")
        seen = self.in_page(archive, '''
          const strip = $("#liveWeb"), web = () => document.querySelectorAll("#live img[data-web]").length;
          await soon(() => !strip.hidden); const seen = {before: strip.textContent, waiting: web(), alt: [...document.querySelectorAll("#live img[data-web]")].map(i => i.alt)};
          press("#liveWeb", "Show Pictures"); await soon(() => /Try Again/.test(strip.textContent)); seen.refused = strip.textContent;
          const real = window.api.webPicture, wanted = [], c = Object.assign(document.createElement("canvas"), {width: 60, height: 20}); c.getContext("2d").fillRect(0, 0, 60, 20);
          window.api.webPicture = async url => { wanted.push(new URL(url).pathname); return URL.createObjectURL(await new Promise(r => c.toBlob(r))); };
          press("#liveWeb", "Try Again"); await soon(() => strip.hidden && [...document.querySelectorAll("#live img[src^=blob]")].filter(i => i.naturalWidth === 60).length === 2); seen.wanted = wanted.sort();
          window.appCommand("reload"); await new Promise(r => setTimeout(r, 1500)); seen.after = [web(), document.querySelectorAll("#live img[src^=blob]").length, wanted.length, strip.hidden];
          return seen;''')
        self.assertEqual(asked, [])
        self.assertIn("2 pictures from the web are not shown (127.0.0.1", seen["before"])
        self.assertEqual((seen["waiting"], seen["alt"]), (2, ["Build", "Picture"]))
        self.assertIn("own network", seen["refused"])
        self.assertEqual((seen["wanted"], seen["after"]), (["/a.png", "/b.png"], [0, 2, 2, True]))

    def test_a_strangers_style_cannot_hide_the_line(self):
        archive = self.root / "report.mdz"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("report.md", "# Hi\n\n<style>#mdzBar { display: none !important }</style>\n\n<div style=\"position: fixed; inset: 0; z-index: 99\">over all</div>\n")
        seen = self.in_page(archive, '''const b = $("#mdzBar button").getBoundingClientRect(), at = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
          return {styles: document.querySelectorAll("#live style").length, shown: $("#mdzBar").checkVisibility(), button: at && at.textContent};''')
        self.assertEqual(seen, {"styles": 0, "shown": True, "button": "Enable Editing"})

    def test_the_line_is_a_part_of_the_sheet_under_the_tab(self):
        archive = self.root / "report.mdz"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("report.md", "# Hi\n\ntext\n")
        seen = self.in_page(archive, '''
          const box = s => { const r = $(s).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom].map(Math.round); }, corner = (s, c) => getComputedStyle($(s))["border" + c + "Radius"];
          const at = () => ({bar: box("#mdzBar"), text: box("#editorPane"), result: box("#previewPane"), work: box("#work"), tab: box("#tabs .tab.on"), corners: [corner("#mdzBar", "TopRight"), corner("#mdzBar", "BottomRight"), corner("#editorPane", "TopRight"), corner("#previewPane", "TopRight")]});
          const seen = {}; for (const layout of ["split", "editor", "preview", "focus"]) { document.body.dataset.layout = layout; await new Promise(r => setTimeout(r, 60)); seen[layout] = at(); }
          document.body.dataset.layout = "split"; press("#mdzBar", "Enable Editing"); await soon(() => $("#mdzBar").hidden); await new Promise(r => setTimeout(r, 60)); seen.without = at(); return seen;''')
        for layout, sheet in (("split", "text"), ("editor", "text"), ("focus", "text"), ("preview", "result")):
            with self.subTest(layout):
                bar, under, work = seen[layout]["bar"], seen[layout][sheet], seen[layout]["work"]
                self.assertEqual((bar[0], bar[2], bar[3]), (under[0], under[2], under[1]))         # as wide as the sheet, and nothing between them
                self.assertEqual(bar[1], work[1])                                                  # the tab runs straight into it
        self.assertEqual(seen["split"]["result"][1], seen["split"]["work"][1])                     # the result keeps its whole height
        self.assertEqual(seen["split"]["corners"], ["11px", "0px", "0px", "11px"])
        self.assertEqual((seen["without"]["text"][1], seen["without"]["corners"][2]), (seen["without"]["work"][1], "11px"))

    def test_from_read_only_to_a_saved_file(self):
        archive = self.root / "report.mdz"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("report.md", "# Hi\n\ntext\n")
            zf.writestr("latexmkrc", "system('x');\n")
        seen = self.in_page(archive, '''
          const S = window.__app, seen = {name: document.title, bars: [$("#mdzBar").textContent]}, type = async t => { document.execCommand("insertText", false, t); await new Promise(r => setTimeout(r, 100)); };
          S.editor.focus(); await type("X"); S.editor.replaceSelection("Y"); seen.locked = S.editor.getText();
          press("#mdzBar", "Enable Editing"); await soon(() => !S.mdz.readOnly()); seen.bars.push($("#mdzBar").textContent);
          S.editor.setSelection(0); S.editor.focus(); await type("Mine "); seen.typed = S.editor.getText();
          seen.status = await soon(() => !$("#stMdz").hidden && $("#stMdz").textContent); $("#stMdz").click(); await soon(() => $("#stMdz").hidden);
          window.appCommand("file.build"); await soon(() => $("#dialog").open); seen.question = $("#dialog").textContent; seen.files = document.querySelectorAll("#dialog details").length;
          press("#dialog", "Cancel"); await soon(() => !$("#dialog").open); await new Promise(r => setTimeout(r, 100)); seen.built = S.building; seen.dirty = window.appDirty(); return seen;''')
        self.assertTrue(seen["name"].startswith("report"))
        self.assertIn("not saved in pdfmd on this computer", seen["bars"][0])
        self.assertEqual(seen["locked"], "# Hi\n\ntext\n")
        self.assertIn("latexmkrc", seen["bars"][1])
        self.assertEqual(seen["typed"], "Mine # Hi\n\ntext\n")
        self.assertIn("report.mdz", seen["status"])
        self.assertIn("Leave It Out", seen["question"])
        self.assertEqual((seen["files"], seen["built"], seen["dirty"]), (1, False, False))
        with zipfile.ZipFile(archive) as zf:
            self.assertEqual(zf.read("report.md"), b"Mine # Hi\n\ntext\n")
            self.assertEqual(zf.read("latexmkrc"), b"system('x');\n")

    def test_latex_that_came_in_it_waits_in_the_same_question(self):
        archive = self.root / "latex.mdz"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("latex.md", "# Hi\n\nWater $\\ce{H2O}$\n\n\\input{other}\n")
        seen = self.in_page(archive, '''
          const S = window.__app, seen = {};
          press("#mdzBar", "Enable Editing"); await soon(() => !S.mdz.readOnly()); seen.bar = $("#mdzBar").textContent;
          window.appCommand("file.build"); await soon(() => $("#dialog").open); seen.question = $("#dialog").textContent;
          press("#dialog", "Allow While Open"); await soon(() => !$("#dialog").open); await soon(() => !/left out/.test($("#mdzBar").textContent || "")); seen.after = $("#mdzBar").hidden ? "" : $("#mdzBar").textContent;
          return seen;''')
        self.assertIn("LaTeX", seen["bar"])
        self.assertIn("left out", seen["bar"])
        self.assertIn("Allow the LaTeX that came in latex.mdz?", seen["question"])
        self.assertIn("\\input{other}", seen["question"])
        self.assertNotIn("left out", seen["after"])

    def test_the_choice_for_a_shared_copy(self):
        """The copy itself is tests/test_serve_share.py's: here the server is asked for its plan alone, and what makes the copy is stood in for."""
        folder = self.root / "report"
        for name, text in {"report.md": "# Hi\n\n![A](images/a.png)\n", "images/a.png": "png" * 9000, "images/b.png": "png" * 90000, "data/raw.csv": "a,b\n", "data/more.csv": "a\n", ".backups/report.hst": "h", "notes.txt": "n", "report.lua": "return {}\n"}.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text, encoding="utf-8")
        for look in ("light", "dark"):
            seen = self.in_page(folder, """
          document.documentElement.dataset.look = "%s"; const box = key => [...document.querySelectorAll("#dialog [data-key]")].find(e => e.dataset.key === key), ready = () => soon(() => box("go") && !box("go").disabled);
          const seen = {}, sent = []; window.api.share = async choice => { sent.push(choice); return {ok: false, name: "report.mdz", size: 9, check: {ok: false, skipped: false, says: "page count differs: original 2, shared 1"}}; };
          window.appCommand("file.share"); await ready(); seen.rows = [...document.querySelectorAll(".shareRow")].map(r => r.querySelector(".shareName").textContent);
          box("open images").click(); box("file images/a.png").focus(); box("file images/a.png").click(); await ready(); seen.warned = $(".shareWarn").textContent; seen.focus = document.activeElement.dataset.key;
          box("row data").click(); await ready(); seen.data = box("row data").checked;
          const d = $("#dialog"), wide = d.getBoundingClientRect(); seen.fits = wide.left >= 0 && wide.right <= innerWidth && wide.bottom <= innerHeight && d.scrollWidth <= d.clientWidth && $(".shareRows").scrollWidth <= $(".shareRows").clientWidth;
          seen.back = getComputedStyle(d).backgroundColor; box("go").click(); await soon(() => box("anyway")); seen.failed = d.textContent; seen.sent = sent;
          press("#dialog", "Close"); await soon(() => !d.open); window.api.share = async () => ({ok: true, name: "report.mdz", size: 9, check: {ok: true, skipped: true, says: "x"}, not_kept: null}); window.appCommand("file.share"); await ready(); seen.code = $(".shareSays").textContent;
          box("open ./").click(); seen.main = [box("file report.md").checked, box("file report.md").disabled, box("file notes.txt").disabled]; box("go").click(); await soon(() => box("anyway")); seen.made = d.textContent;
          press("#dialog", "Cancel"); await soon(() => !d.open); window.api.share = async choice => { sent.push(choice); return {ok: false, error: {message: "no space"}}; }; window.appCommand("file.pack"); await ready();
          seen.whole = {title: $("#dialog h2").textContent, rows: [...document.querySelectorAll(".shareRow .shareName")].map(e => e.textContent), history: box("row history").checked, keep: !!box("keep"), code: $(".shareSays").textContent};
          box("go").click(); await soon(() => /no space/.test(d.textContent)); press("#dialog", "Cancel"); await soon(() => !d.open); window.appCommand("file.share"); await ready(); box("open images").click(); box("file images/a.png").click(); box("open ./").click(); await ready(); $(".shareRows").scrollTop = 0; return seen;""" % look, look)
            self.assertTrue(any("Folder images" in text for text in seen["rows"]), seen["rows"])
            self.assertIn("Files beside the document", seen["rows"])
            self.assertFalse(any(".backups" in text for text in seen["rows"]), seen["rows"])
            self.assertIn("report.lua", seen["code"])
            self.assertIn("asked before", seen["code"])
            self.assertEqual(seen["main"], [True, True, False])
            self.assertIn("could not be checked", seen["made"])
            self.assertIn("images/a.png", seen["warned"])
            self.assertEqual((seen["focus"], seen["data"], seen["fits"]), ("file images/a.png", False, True))
            self.assertIn("Its PDF has 1 page, yours has 2.", seen["failed"])
            self.assertEqual(seen["sent"], [{"file": "report.md", "with": [], "without": ["data", "images/a.png"], "keep": False}, {"file": "report.md", "with": [], "without": [], "whole": True}])
            self.assertEqual({key: seen["whole"][key] for key in ("title", "history", "keep", "code")}, {"title": "Save as .mdz", "history": True, "keep": False, "code": ""})
            self.assertFalse(any("None here" in text for text in seen["whole"]["rows"]), seen["whole"]["rows"])


if __name__ == "__main__":
    unittest.main()
