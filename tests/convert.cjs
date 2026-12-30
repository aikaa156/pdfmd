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
