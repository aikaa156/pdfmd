// Run from the checkout with node tests/convert.cjs.
const assert = require("node:assert/strict");
const formats = require("../lib/pdfmd_serve/formats.json");
const { choices, row, make } = require("../gui/web/js/convert.js");
const all = choices(formats, "folder/report.md");
assert.deepEqual(choices(formats, "a.DOCX").map(f => f.id), ["pdf"]);
assert.deepEqual(choices(formats, "x.pdf"), []);
assert.ok(all.some(f => f.id === "html:self-contained"));
assert.ok(!all.some(f => f.id.startsWith("pdf:")));
const counts = { pdf: 10, epub: 2, jira: 4, txt: 1 };
assert.deepEqual(row(all, ["pdf", "md", "gone"], counts, 2), [["pdf", "md"], ["jira", "epub"]]);
assert.deepEqual(row(all, [], counts, 0), [[], []]);

(async () => {
  const calls = [];
  const result = await make("a.b/the.lake.md", all.find(f => f.id === "md"), async request => {
    assert.equal(request.replace, false);
    calls.push(request.output);
    return calls.length === 1 ? { code: "exists" } : { ok: true };
  });
  assert.deepEqual(calls, ["a.b/the.lake-2.md", "a.b/the.lake-3.md"]);
  assert.equal(result.path, calls[1]);
  assert.ok(result.renamed);
  const failed = await make("a.docx", all.find(f => f.id === "pdf"), async () => ({ code: "busy" }));
  assert.equal(failed.code, "busy");
  console.log("Convert choices, stars and safe names passed");
})();

(async () => {
  const { batch, targets } = require("../gui/web/js/convert.js");
  const files = ["a.md", "b.md", "c.md", "d.md"];
  assert.deepEqual(targets(files, new Set()), files);
  assert.deepEqual(targets(files, new Set(["d.md", "b.md"])), ["b.md", "d.md"]);
  const calls = [], events = [];
  let active = false, stop = false;
  const summary = await batch(files, {id:"txt", extension:"txt"}, async request => {
    assert.ok(!active);
    active = true;
    calls.push(request.file);
    await Promise.resolve();
    active = false;
    if (request.file === "b.md") throw Error("missing");
    if (request.file === "c.md") stop = true;
    return {ok:true};
  }, () => stop, (file, result) => events.push([file, result?.path || result?.message]));
  assert.deepEqual(calls, files.slice(0, 3));
  assert.deepEqual(events, [["a.md", undefined], ["a.md", "a.txt"], ["b.md", undefined], ["b.md", "missing"], ["c.md", undefined], ["c.md", "c.txt"]]);
  assert.deepEqual(summary, {made:2, failed:1, remaining:1});
  console.log("Convert sequence, failure recovery and Stop passed");
})();
