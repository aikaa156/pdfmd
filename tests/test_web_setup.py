"""Colophon's first window (`gui/web/js/setup.js`), executed under node without a browser: what it offers, what it asks the server for, and what it says."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "gui" / "web"
NODE = shutil.which("node")

# `make(...)` is the window without its drawing, over a server that is a few variables: `here` (what is found), `queue` (its downloads) and `sent` (what it was asked).
START = r'''
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const web = process.argv[1], root = {}; vm.runInNewContext(fs.readFileSync(path.join(web, "js/setup.js"), "utf8"), {window: root, setTimeout, Promise, Map});
const words = JSON.parse(fs.readFileSync(path.join(web, "words/en.json"), "utf8")), MB = 1e6, plain = x => JSON.parse(JSON.stringify(x));
const P = (id, goal, name, start, download, disk, needs = [], more = {}) => ({id, goal, name, start, needs, path: id + "-path", size: {download: download * MB, disk: disk * MB}, fetchable: true, ...more});
let programs = [P("pandoc", "base", "Pandoc", "ticked", 46, 251), P("git", "base", "Git", "shown", 38, 110), P("typst", "pdf", "Typst", "ticked", 22, 45, ["pandoc"]), P("tectonic", "pdf", "Tectonic", "shown", 20, 60, ["pandoc"])];
let folder = {path: "C:\\Users\\A\\AppData\\Local\\pdfmd", short: "", free: 41e9, writable: true}, here = {}, queue = [], steps = [], sent = [], place = {}, picked = "/x/typst", system = "windows", refuse = null, status = "";
const Q = (id, state, done = 0, total = 0, more = {}) => ({id, state, done: done * MB, total: total * MB, ...more});
const api = {
  programs: async () => { if (refuse) throw refuse; return plain({system, folder, drives: [], programs, queue}); }, programsFound: async () => ({found: plain(here)}),
  programsQueue: async () => { if (steps.length) queue = steps.shift(); if (queue instanceof Error) throw queue; return plain({queue}); },
  getPrograms: async ids => { sent.push(["get", [...ids]]); if (refuse) throw refuse; queue = [...queue.filter(q => !ids.includes(q.id)), ...ids.map(id => Q(id, "waiting", 0, 40))]; return plain({queue}); },
  stopProgram: async id => { sent.push(["stop", id]); queue = queue.filter(q => q.id !== id); return plain({queue}); },
  placeProgram: async (id, p) => { sent.push(["place", id, p]); return place; }, programsFolder: async p => ({...folder, path: p, free: 9e11}),
};
const make = () => root.AppSetup.start({api, words, every: 1, draw() {}, pick: async () => picked, status: s => { status = s; }});
const row = (m, id) => m.view().rows.find(r => r.id === id), boxes = m => Object.fromEntries(m.view().rows.map(r => [r.id, r.box]));
// node ends quietly when it waits for something that never comes: only a test that reached its end has passed
const run = f => { process.exitCode = 1; f().then(() => { process.exitCode = 0; }, e => console.error(e)); };
'''


@unittest.skipUnless(NODE, "needs node")
class FirstWindow(unittest.TestCase):
    def run_js(self, script: str) -> None:
        done = subprocess.run([NODE, "-e", START + script, str(WEB)], env={**os.environ}, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_what_is_ticked_at_the_start_and_what_download_asks_for(self):
        self.run_js(r'''run(async () => {
  const m = make(); assert.equal(m.view().says, words.first.lookingAll); assert.equal(m.view().main, null, "nothing to press while it looks");
  await m.look(); assert.deepEqual(plain(boxes(m)), {pandoc: true, git: false, typst: true, tectonic: false}); assert.equal(m.view().says, "68 MB to download");
  assert.deepEqual(plain([m.view().buttons, m.view().main]), [["without"], "download"]); assert.deepEqual(sent, [], "looking downloads nothing");
  steps = [[Q("pandoc", "done", 46, 46), Q("typst", "done", 22, 22)]]; await m.download(); assert.deepEqual(sent, [["get", ["pandoc", "typst"]]]);
  assert.equal(m.view().lead, words.first.leadDone); assert.deepEqual(plain([m.view().buttons, m.view().main]), [["openFolder", "openPdf"], "write"]);
});''')

    def test_without_pandoc_the_programs_that_need_it_lose_their_box_and_get_their_tick_back(self):
        self.run_js(r'''run(async () => {
  const m = make(); await m.look(); await m.tick("pandoc", false);
  assert.deepEqual(plain(boxes(m)), {pandoc: false, git: false, typst: null, tectonic: null}); assert.equal(row(m, "typst").right, "Needs Pandoc"); assert.equal(row(m, "pandoc").says, words.programs.pandocWithout);
  assert.deepEqual(plain([m.view().buttons, m.view().main]), [["without"], null], "no Download for nothing"); await m.download(); assert.deepEqual(sent, []);
  await m.tick("git", true); assert.equal(m.view().main, "download", "git needs no Pandoc");
  await m.tick("pandoc", true); assert.equal(row(m, "typst").box, true);
});''')

    def test_what_is_there_is_not_offered_again_unless_it_is_too_old(self):
        self.run_js(r'''run(async () => {
  here = {pandoc: {state: "found", version: "3.6", from: "homebrew"}, typst: {state: "old", version: "0.11"}, git: {state: "gone", path: "D:\\Git\\git.exe"}};
  const m = make(); await m.look(); assert.equal(row(m, "pandoc").right, "From Homebrew, 3.6"); assert.equal(row(m, "typst").box, true); assert.match(row(m, "typst").says, /too old: 0\.11/); assert.match(row(m, "git").says, /not in D:/);
  steps = [[Q("typst", "done", 22, 22)]]; await m.download(); assert.deepEqual(sent, [["get", ["typst"]]]);
  queue = []; here = {pandoc: {state: "found", version: "3.6"}, typst: {state: "found", version: "0.15"}}; await m.look(); assert.equal(m.view().lead, m.say("leadFound")); assert.equal(m.view().main, "write");
});''')

    def test_only_programs_that_can_be_fetched_have_a_row(self):
        self.run_js(r'''run(async () => {
  programs.push(P("tesseract", "scans", "Tesseract", "no", 1, 1), P("office", "office", "LibreOffice", "shown", 350, 900, [], {fetchable: false}));
  const m = make(); await m.look(); assert.deepEqual(plain(Object.keys(boxes(m))), ["pandoc", "git", "typst", "tectonic"]);
  here = {office: {state: "found", version: "26"}}; await m.look(); assert.equal(row(m, "office").right, "Found, 26");
});''')

    def test_too_little_room_is_said_before_anything_is_fetched(self):
        self.run_js(r'''run(async () => {
  folder.free = 180e6; const m = make(); await m.look(); assert.equal(row(m, "pandoc").box, null); assert.equal(row(m, "pandoc").says, "It needs 251 MB, and C: has 180 MB free. Change the folder below, or make some room and press Look Again.");
  assert.equal(m.view().main, "lookAgain"); assert.equal(m.view().folder.free, "180 MB free"); await m.download(); assert.deepEqual(sent, []);
  folder.free = 270e6; await m.look(); assert.equal(m.view().says, "Together they need 296 MB, and C: has 270 MB free."); assert.equal(m.view().main, "lookAgain", "each fits, both do not");
  await m.folder("D:\\p"); assert.equal(m.view().main, "download");
  here = {pandoc: {state: "own", version: "3.15"}}; await m.folder("E:\\p"); assert.equal(row(m, "pandoc").box, null, "what stands in the new folder is not fetched again"); here = {}; folder.writable = false; await m.look(); assert.equal(m.view().says, "Colophon may not write there."); assert.equal(m.view().main, "lookAgain");
});''')

    def test_the_downloads_say_how_far_they_are_and_each_can_be_stopped(self):
        self.run_js(r'''run(async () => {
  queue = [Q("pandoc", "fetching", 31.9, 46), Q("typst", "waiting", 0, 22)]; const m = make(); api.programsQueue = () => new Promise(() => {}); await m.look();
  const v = m.view(); assert.equal(v.title, "Colophon is ready"); assert.equal(v.says, "31 of 68 MB", "never more than has arrived"); assert.equal(row(m, "pandoc").right, "31 of 46 MB"); assert.equal(row(m, "typst").right, "Waiting"); assert.equal(v.main, "write");
  assert.equal(status, "Installing Pandoc, 31 of 46 MB"); m.tick("git", true); await new Promise(setImmediate); assert.deepEqual(sent, [["get", ["git"]]], "a tick during the downloads adds the program");
  await m.stop("typst"); assert.deepEqual(sent.at(-1), ["stop", "typst"]); assert.equal(row(m, "typst").box, false, "what was stopped is not ticked again");
});''')

    def test_a_program_that_failed_says_why_and_the_others_go_on(self):
        self.run_js(r'''run(async () => {
  const says = {damaged: /damaged or changed/, broken: /does not start/, "broke-off": /after 12 of 22 MB/, "no-checksum": /could not be checked/, "no-room": /needs 45 MB/, occupied: /Something else/, "never heard of": /could not be reached/};
  for (const [reason, text] of Object.entries(says)) {
    queue = [Q("pandoc", "done", 46, 46), Q("typst", "failed", 12, 22, {reason})]; const m = make(); await m.look(); assert.match(row(m, "typst").says, text); assert.equal(row(m, "typst").end, "again"); assert.equal(m.view().lead, words.first.leadPart);
    sent = []; steps = [[Q("pandoc", "done", 46, 46), Q("typst", "done", 22, 22)]]; await m.again("typst"); assert.deepEqual(sent, [["get", ["typst"]]]); assert.equal(row(m, "typst").end, "tick");
  }
  queue = [Q("pandoc", "done", 46, 46), Q("typst", "failed", 22, 22, {reason: "blocked"})]; const m = make(); await m.look(); assert.equal(row(m, "typst").says, "Windows blocked it. PDFs are made with Edge instead."); assert.match(m.why("typst").text[0], /Microsoft Edge/);
  system = "mac"; await m.look(); assert.equal(row(m, "typst").says, "macOS blocked it."); assert.doesNotMatch(m.why("typst").text.join(), /Edge/, "Edge is promised on Windows alone");
});''')

    def test_without_internet_there_is_one_sentence_and_the_ticks_stay(self):
        self.run_js(r'''run(async () => {
  queue = ["pandoc", "typst"].map(id => Q(id, "failed", 0, 40, {reason: "offline"})); const m = make(); await m.look();
  assert.equal(m.view().says, words.first.offline); assert.equal(row(m, "pandoc").box, true); assert.equal(m.view().main, "tryAgain"); steps = [[Q("pandoc", "done", 1, 1), Q("typst", "done", 1, 1)]]; await m.download(); assert.deepEqual(sent, [["get", ["pandoc", "typst"]]]);
});''')

    def test_a_program_that_is_there_already_can_be_shown(self):
        self.run_js(r'''run(async () => {
  const m = make(); await m.look(); place = {state: "other", file: "/x/word"}; await m.have("typst"); assert.equal(row(m, "typst").says, "word is not Typst. Show another or download it."); assert.equal(row(m, "typst").box, true);
  place = {state: "other"}; await m.have("typst"); assert.equal(row(m, "typst").says, "typst is not Typst. Show another or download it.", "the name of what was picked");
  place = {state: "old", version: "0.9", file: "/x/typst"}; await m.have("typst"); assert.match(row(m, "typst").says, /Yours is 0\.9, too old/);
  place = {state: "yours", version: "0.15", file: "/x/typst"}; await m.have("typst"); assert.equal(row(m, "typst").right, "Yours, 0.15"); assert.equal(row(m, "typst").says, "Uses /x/typst"); assert.deepEqual(sent.at(-1), ["place", "typst", "/x/typst"]);
  const asked = sent.length; picked = null; await m.have("git"); assert.equal(sent.length, asked, "nothing was picked, nothing is said");
});''')

    def test_a_server_that_does_not_answer(self):
        self.run_js(r'''run(async () => {
  const m = make(); refuse = new Error("no answer"); await m.look(); assert.equal(m.view().says, "no answer"); assert.deepEqual(plain([m.view().buttons, m.view().main]), [["without"], "lookAgain"], "the window can always be left");
  refuse = null; await m.look(); assert.equal(m.view().error, ""); steps = [new Error("gone for a moment"), [Q("pandoc", "done", 1, 1), Q("typst", "done", 1, 1)]]; await m.download(); assert.equal(m.view().error, ""); assert.equal(row(m, "pandoc").end, "tick");
});''')

    def test_a_long_path_loses_its_middle(self):
        self.run_js(r'''const s = root.AppSetup.short; assert.equal(s("C:\\a\\b"), "C:\\a\\b");
const long = s("C:\\Users\\somebody\\with a long name\\and many folders\\inside\\pdfmd", 40); assert.ok(long.length <= 40, long); assert.match(long, /^C:\\Users\\…\\.*pdfmd$/);''')


class Words(unittest.TestCase):
    def test_every_word_of_the_first_window_is_there_and_is_used(self):
        words = json.loads((WEB / "words" / "en.json").read_text(encoding="utf-8"))
        script = (WEB / "js" / "setup.js").read_text(encoding="utf-8")
        named = set(re.findall(r"\bw\.(\w+)", script)) | set(re.findall(r"""["'](\w+)["']""", script))
        self.assertEqual(sorted(set(words["first"]) - named - {"pdf", "office"}), [], "words that nothing says (a heading is read by its goal)")
        self.assertEqual(sorted(set(re.findall(r"\bw\.(\w+)|\bsay\(\"(\w+)\"", script)) - {(k, "") for k in words["first"]} - {("", k) for k in words["first"]}), [])


if __name__ == "__main__":
    unittest.main()
