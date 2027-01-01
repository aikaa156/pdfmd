"""Save for Sharing on Colophon's page (`gui/web/js/share.js`), executed under node without a browser. The server's half is tests/test_serve_share.py, the
dialog as it is drawn tests/test_mdz_browser.py."""

from __future__ import annotations

import os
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

# `plan(...)` is what POST /api/share/plan gives; `m` the part of the page that is tested, with an api that notes what it was sent.
START = r'''
const plain = x => JSON.parse(JSON.stringify(x));
const row = (name, kind, choice, more = {}) => ({name, kind, choice, default: choice, options: ["in", "out"], size_bytes: 10, files: [], ...more});
const plan = more => ({source: "report.md", name: "report.mdz", total_bytes: 1000, excluded_used: [], warnings: [], deltas: {}, rows: [
  row("pictures", "pictures", "all", {options: ["all", "used", "none"], files: ["images/a.png"]}), row("images", "folder", "in", {files: ["images/a.png", "images/b.png"], left_out: []}),
  row("package:nulab", "package", "in", {files: ["nulab.sty", "logo.pdf"], licence: "LPPL 1.3c"}), row("history", "history", "out")], ...more});
let answers = [], sent = [], delivered = [], ended = 0, left = "", made = {ok: true, name: "report.mdz", size: 9, check: {ok: true, skipped: false, says: ""}}, stops = 0, texts = 0;
const api = {
  sharePlan: async c => { sent.push(["plan", plain(c)]); const a = answers.shift() || plan(); if (a instanceof Error) throw a; return a; },
  share: async c => { sent.push(["share", plain(c)]); return made; },
  stopBuild: async () => { stops++; },
};
const make = () => window.AppShare.start({api, file: "report.md", draw() {}, saveTexts: async () => { texts++; return left; }, deliver: r => delivered.push(r.name), ended: () => { ended++; }});
const of = (m, name) => m.view().plan.rows.find(r => r.name === name), tick = () => new Promise(r => setImmediate(r));
const run = f => f().catch(e => {console.error(e); process.exitCode = 1;});
'''


@unittest.skipUnless(NODE, "needs node")
class SaveForSharing(unittest.TestCase):
    def run_js(self, script: str) -> None:
        harness = (ROOT / "tests" / "web_app_harness.js").read_text(encoding="utf-8")
        done = subprocess.run([NODE, "-e", harness + "\n" + START + script, str(WEB)], env={**os.environ, "PLATFORM": "Win32"},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_row_of_a_kit_says_what_it_is_and_which_licences_go_along(self):
        self.run_js(r'''
const kit = (more = {}) => window.AppShare.describe(row("kit:demo", "kit", "in", {files: ["demo.kit", "LICENSE"], ...more}));
assert.deepEqual(plain(kit({licence: "with LICENSE"})), {label: "The kit demo", note: "with LICENSE", nothing: false});
assert.equal(kit({note: "No licence file was found for it."}).note, "No licence file was found for it.");
''')

    def test_the_choices_are_sent_in_the_commands_words(self):
        self.run_js(r'''run(async () => {
  const m = make(); await m.ask(); assert.deepEqual(sent, [["plan", {file: "report.md", with: [], without: []}]]);
  await m.choose(of(m, "pictures"), "used"); await m.choose(of(m, "history"), "in"); await m.choose(of(m, "package:nulab"), "out"); await m.chooseFile(of(m, "images"), "images/b.png", false);
  assert.deepEqual(sent.at(-1)[1], {file: "report.md", with: ["pictures=used", "history"], without: ["package:nulab", "images/b.png"]});
  await m.choose(of(m, "images"), "out"); assert.deepEqual(sent.at(-1)[1].without, ["package:nulab", "images"], "the whole folder: its file is not named any more");
  m.setKeep(true); await m.save(); assert.equal(sent.at(-1)[0], "share"); assert.equal(sent.at(-1)[1].keep, true); assert.deepEqual(sent.at(-1)[1].with, ["pictures=used", "history"]);
  assert.deepEqual(delivered, ["report.mdz"]); assert.equal(ended, 1); assert.equal(texts, 1, "every text is saved first");
});''')

    def test_one_question_at_a_time_and_the_newest_answer_counts(self):
        self.run_js(r'''run(async () => {
  const m = make(); await m.ask(); const go = []; let running = 0, most = 0;
  api.sharePlan = c => { sent.push(["plan", plain(c)]); most = Math.max(most, ++running); return new Promise(r => go.push(p => { running--; r(p); })); }; sent = [];
  m.choose(of(m, "history"), "in"); m.choose(of(m, "images"), "out"); const last = m.choose(of(m, "history"), "out");
  assert.equal(m.choiceOf(of(m, "images")), "out", "shown at once"); assert.equal(m.hasFile(of(m, "images"), "images/a.png"), false); assert.equal(m.view().ready, false);
  await m.save(); assert.equal(sent.length, 1, "nothing is made before the answer");
  go[0](plan({total_bytes: 1})); await tick(); assert.equal(m.view().plan.total_bytes, 1000, "an old answer is not shown");
  assert.equal(sent.length, 2, "one question for the two that waited"); assert.deepEqual(sent[1][1], {file: "report.md", with: [], without: ["history", "images"]});
  go[1](plan({total_bytes: 2})); await last; assert.equal(m.view().plan.total_bytes, 2); assert.equal(most, 1); assert.equal(m.view().ready, true);
  assert.equal(m.choiceOf(of(m, "images")), "in", "what the server says is what will happen");
});''')

    def test_a_plan_that_failed_holds_the_copy_back(self):
        self.run_js(r'''run(async () => {
  answers = [new Error("no such file")]; const m = make(); await m.ask(); assert.equal(m.view().error, "no such file"); assert.equal(m.view().ready, false); await m.save(); assert.equal(sent.length, 1);
  await m.ask(); assert.equal(m.view().error, ""); assert.equal(m.view().ready, true);
});''')

    def test_a_file_that_the_build_used_is_named_once(self):
        self.run_js(r'''run(async () => {
  answers = [plan({excluded_used: ["images/a.png"], warnings: ["images/a.png is used by the build but excluded; the isolated check may fail on it", "another"]})];
  const m = make(); await m.ask(); assert.deepEqual(plain(m.view().missing), ["images/a.png"]); assert.deepEqual(plain(m.view().warnings), ["another"]);
});''')

    def test_a_copy_that_did_not_build_is_handed_over_only_when_wanted(self):
        self.run_js(r'''run(async () => {
  made = {ok: false, name: "report.mdz", size: 9, check: {ok: false, skipped: false, says: "isolated build failed (      near line 7 of report.mdz: \\input{a})"}};
  let m = make(); await m.ask(); await m.save(); assert.equal(m.view().phase, "failed"); assert.equal(m.view().why, "near line 7 of report.mdz: \\input{a}"); assert.deepEqual(delivered, []);
  m.close(); m.anyway(); assert.deepEqual(delivered, [], "closed is closed"); assert.equal(stops, 0);
  m = make(); await m.ask(); await m.save(); m.anyway(); m.anyway(); assert.deepEqual(delivered, ["report.mdz"]);
  const why = window.AppShare.why; assert.match(why("baseline build failed (x)"), /The document itself does not build: x/); assert.match(why("page count differs: original 2, shared 1"), /1 page, yours has 2/); assert.equal(why("anything"), "anything");
});''')

    def test_what_there_is_to_say_is_said_before_the_copy_is_handed_over(self):
        self.run_js(r'''run(async () => {
  made = {ok: true, name: "report.mdz", size: 9, check: {ok: true, skipped: true, says: "no PDF text extractor available"}, not_kept: null};
  let m = make(); await m.ask(); await m.save(); assert.equal(m.view().phase, "made"); assert.deepEqual(delivered, []); assert.equal(m.view().says.length, 1); assert.match(m.view().says[0], /could not be checked/);
  m.close(); m.anyway(); assert.deepEqual(delivered, []); m = make(); await m.ask(); await m.save(); m.anyway(); m.anyway(); assert.deepEqual(delivered, ["report.mdz"]);
  made = {ok: true, name: "report.mdz", size: 9, check: {ok: true, skipped: false, says: ""}, not_kept: ".pdfmd/config.yaml: the choices for a shared copy were not remembered: it cannot be read as YAML: x (line 3). The file is as it was"};
  m = make(); await m.ask(); await m.save(); assert.equal(m.view().phase, "made"); assert.match(m.view().says[0], /not remembered.*x \(line 3\)/s); assert.doesNotMatch(m.view().says[0], /could not be checked/);
  made = {ok: false, name: "report.mdz", size: 9, check: {ok: false, skipped: false, says: "x"}, not_kept: made.not_kept}; m = make(); await m.ask(); await m.save(); assert.equal(m.view().phase, "failed"); assert.equal(m.view().says.length, 1);
});''')

    def test_the_files_beside_the_document_and_code(self):
        self.run_js(r'''run(async () => {
  const beside = row("./", "folder", "in", {files: ["./history", "a.txt", "report.md"], left_out: ["a.txt"], always: ["report.md"]});
  answers = [plan({rows: [beside], code: ["a.lua", "b.lua"]})]; const m = make(), {describe} = window.AppShare; await m.ask();
  assert.equal(describe(beside).label, "Files beside the document"); assert.equal(describe(beside).nothing, false); assert.match(describe(beside).note, /1 of 3 files left out/);
  assert.deepEqual(plain(m.view().code), ["a.lua", "b.lua"]); m.chooseFile(beside, "report.md", false); assert.equal(sent.length, 1, "the document itself cannot be left out");
  api.sharePlan = () => new Promise(() => {}); m.choose(beside, "out"); assert.equal(m.hasFile(beside, "report.md"), true); assert.equal(m.hasFile(beside, "./history"), false);
  assert.equal(describe({...beside, files: ["report.md"], left_out: []}).nothing, false);
  assert.equal(describe(row("a/", "folder", "in", {files: []})).label, "Folder a");
});''')

    def test_what_the_check_left_out_and_what_the_copy_makes(self):
        self.run_js(r'''run(async () => {
  const {why, describe} = window.AppShare, left = "; code that is not known to have run for the document was not part of the check: old/x.lua";
  made = {ok: true, name: "report.mdz", size: 9, check: {ok: true, skipped: false, says: "isolated build matches: 1 page" + left}};
  let m = make(); await m.ask(); await m.save(); assert.equal(m.view().phase, "made"); assert.match(m.view().says[0], /is not known to have run for your document: old\/x\.lua\.$/); assert.deepEqual(delivered, []);
  assert.equal(why("the copy lacks what the document has: Could not fetch resource a.png" + left), "Something is missing in it that your document has: Could not fetch resource a.png");
  assert.match(why("page count differs: original 2, shared 1" + left), /^Its PDF has 1 page, yours has 2\.$/);
  assert.equal(why("its PDF does not say the same as yours: after “is”, yours has “[1]”, the copy “(A)”" + left), "Its PDF does not say the same as yours: after “is”, yours has “[1]”, the copy “(A)”.");
  assert.equal(describe(row("backups", "backups", "out", {files: [".backups/a.md", ".backups/b.md"], left_out: [".backups/b.md"]})).note, "1 of 2 files in all the same");
  assert.match(describe(row("parts", "parts", "as-is", {options: ["as-is", "joined"], files: ["a.md", "b.md"], left_out: ["a.md"]})).note, /1 of 2 parts left out/);
});''')

    def test_a_copy_of_your_own_starts_from_everything(self):
        self.run_js(r'''run(async () => {
  const m = window.AppShare.start({api, whole: true, file: "report.md", draw() {}, saveTexts: async () => "", deliver: r => delivered.push(r.name), ended() {}});
  await m.ask(); assert.deepEqual(sent, [["plan", {file: "report.md", with: [], without: [], whole: true}]]); assert.equal(m.view().whole, true);
  made = {ok: true, name: "report.mdz", size: 9, check: null, code: null}; await m.choose(of(m, "history"), "out"); m.setKeep(true); await m.save();
  assert.deepEqual(sent.at(-1), ["share", {file: "report.md", with: [], without: ["history"], whole: true}], "no word of remembering"); assert.deepEqual(delivered, ["report.mdz"]);
});''')

    def test_stop_and_close(self):
        self.run_js(r'''run(async () => {
  let end; api.share = () => new Promise(r => { end = r; });
  let m = make(); await m.ask(); let saving = m.save(); await tick(); assert.equal(m.view().phase, "running"); m.stop(); assert.equal(m.view().phase, "stopping"); assert.equal(stops, 1);
  end({ok: false, stopped: true, error: {message: "The build was stopped."}}); await saving; assert.equal(m.view().phase, "choose"); assert.match(m.view().note, /Stopped/); assert.equal(m.view().ready, true); assert.equal(ended, 1);
  saving = m.save(); await tick(); m.close(); assert.equal(stops, 2, "closing the dialog stops the job"); end(made); await saving; assert.deepEqual(delivered, []); assert.equal(ended, 2);
});''')

    def test_what_keeps_a_copy_from_being_made_is_said(self):
        self.run_js(r'''run(async () => {
  const m = make(); await m.ask(); left = "a.md could not be saved"; await m.save(); assert.match(m.view().note, /a\.md could not be saved/); assert.equal(sent.length, 1); assert.equal(ended, 0);
  left = ""; made = {ok: false, name: null, error: {message: "No space left on device"}}; await m.save(); assert.match(m.view().note, /No space left/); assert.equal(m.view().phase, "choose"); assert.deepEqual(delivered, []);
});''')

    def test_the_words_of_the_rows(self):
        self.run_js(r'''const {describe, size} = window.AppShare;
  const one = plan().rows; assert.equal(describe(one[2]).note, "LPPL 1.3c"); assert.match(describe({...one[2], licence: ""}).note, /no licence/); assert.equal(describe(one[3]).nothing, true);
  assert.match(describe({...one[1], left_out: ["images/a.png"]}).note, /1 of 2 files left out/); assert.match(describe({...one[1], choice: "out", left_out: ["images/a.png"]}).note, /1 of 2 files in all the same/); assert.equal(describe({...one[1], choice: "out", left_out: one[1].files}).note, "");
  assert.equal(describe(row("parts/", "folder", "in", {files: ["parts/a.md"], left_out: []})).label, "Folder parts"); assert.match(describe(row("outside:refs.bib", "outside", "in")).label, /^refs\.bib, from outside/);
  assert.deepEqual([0, 1, 999, 1500, 48200, 999600, 2.5e9].map(size), ["", "1 byte", "999 bytes", "1.5 KB", "48 KB", "1.0 MB", "2.5 GB"]);''')

    def test_the_page_hands_the_copy_over(self):
        self.run_js(r'''run(async () => {
  const model = {}, d = document.querySelector("#dialog"); let open = false, mayBuild = true, posted = [], building = [], options, clicked = [];
  Object.defineProperty(d, "open", {get: () => open}); d.showModal = () => { open = true; }; d.close = () => { open = false; }; d.removeEventListener = () => {}; d.querySelector = () => null;
  context.AppShare = {size: window.AppShare.size, start: o => { options = o; return {ask() { model.asked = true; }, close() {}}; }, dialog: () => () => {}};
  Object.assign(context.api, {share: async () => { building.push(S.building); return {}; }, sharedUrl: async () => "/api/share", project: async () => S.project});
  S.settings = {}; S.exports = []; S.heads = {}; S.project = {name: "report", tree: [{name: "report.md", kind: "markdown"}], main: "report.md"}; S.tabs = ["report.md"]; S.cur = "report.md"; S.files["report.md"] = {text: "a", saved: "a"};
  S.editor = {getText: () => "a", size: () => 1, lineCount: () => 1, selectedSize: () => 0, selection: () => ({from: 0, to: 0})};
  S.mdz = {mayBuild: async () => mayBuild, refresh() {}, dirty: () => false, file: () => "report.mdz", refuse: () => false};
  mayBuild = false; await COMMANDS["file.share"](); await new Promise(r => setImmediate(r)); assert.equal(options, undefined, "the question about code comes first");
  mayBuild = true; COMMANDS["file.share"](); for (let i = 0; i < 20 && !model.asked; i++) await new Promise(r => setImmediate(r)); assert.equal(options.file, "report.md"); assert.equal(open, true);
  await options.api.share({}); assert.deepEqual(building, [true], "a window knows that something runs"); options.ended(); assert.equal(S.building, false);
  const make = document.createElement; document.createElement = tag => Object.assign(make(tag), {tag, remove() {}, click() { clicked.push([this.href, this.download]); }});
  options.deliver({name: "report.mdz", size: 9}); await new Promise(r => setImmediate(r)); assert.deepEqual(clicked, [["/api/share", "report.mdz"]]); assert.equal(open, false);
  window.NATIVE = {post: m => posted.push(m)}; options.deliver({name: "report.mdz", size: 9}); await new Promise(r => setImmediate(r));
  assert.deepEqual(plain(posted), [{type: "shared", name: "report.mdz"}]); assert.equal(clicked.length, 1, "the window fetches it itself"); window.NATIVE = null;
  const said = []; context.toast = m => said.push(m); options = undefined; await COMMANDS["file.pack"](); await new Promise(r => setImmediate(r)); assert.equal(options, undefined, "an .mdz is one already");
  S.mdz = null; COMMANDS["file.pack"](); for (let i = 0; i < 20 && !options; i++) await new Promise(r => setImmediate(r)); assert.equal(options.whole, true); options.deliver({name: "report.mdz", size: 9});
  options = undefined; S.project.unsaved = true; await COMMANDS["file.share"](); assert.equal(options, undefined);
});''')


if __name__ == "__main__":
    unittest.main()
