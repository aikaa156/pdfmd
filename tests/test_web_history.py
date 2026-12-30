"""The comparison of the History view (gui/web/js/historydiff.js): what differs, and the way back of each change."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

WEB = Path(__file__).resolve().parents[1] / "gui" / "web"
NODE = shutil.which("node")

HEAD = r"""
const assert = require("assert"), web = process.argv[1];
globalThis.window = globalThis;
const load = f => { const m = require(web + "/js/" + f); return m; };
load("merge.js"); load("outline.js"); load("historydiff.js");
const D = globalThis.AppHistoryDiff, heads = globalThis.AppOutline.headings;
const put = (text, e) => text.slice(0, e.from) + e.insert + text.slice(e.to);
"""


@unittest.skipUnless(NODE, "needs node")
class Comparison(unittest.TestCase):
    def node(self, script: str) -> None:
        done = subprocess.run([NODE, "-e", HEAD + script, str(WEB)], env={**os.environ}, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])

    def test_equal_texts_have_no_change(self):
        self.node(r"""
for (const t of ["", "a", "a\n", "# A\n\nb\n"]) assert.equal(D.changes(t, t).changes.length, 0);
assert.equal(D.plain("\ufeffa\r\nb\r\n"), "a\nb\n");
""")

    def test_one_change_goes_back_and_the_others_stay(self):
        self.node(r"""
const old = "# A\n\none two three\n\n# B\n\nlast\n", now = "# A\n\none 2 three\n\n# B\n\nlast\n\n# C\n\nnew\n";
const d = D.changes(now, old); assert.equal(d.changes.length, 2);
assert.equal(put(now, D.back(now, old, d.changes[0])), now.replace("one 2", "one two"));
assert.equal(put(now, D.back(now, old, d.changes[1])), now.replace("\n# C\n\nnew\n", ""));
assert.equal(D.part(now, old, d.changes[0], heads), "A");
""")

    def test_whether_a_part_comes_or_goes(self):
        self.node(r"""
const one = "# A\n\nx\n", two = one + "\n# B\n\ny\n", swapped = one + "\nz\n";
const says = (now, old) => { const c = D.changes(now, old).changes[0]; return [D.part(now, old, c, heads), D.comes(now, old, c, heads)]; };
assert.deepEqual(says(one, two), ["B", true]);
assert.deepEqual(says(two, one), ["B", false]);
assert.deepEqual(says(two, swapped), ["B", false]);         // a line comes in the place of the part that goes
""")

    def test_all_changes_one_by_one_give_the_version_exactly(self):
        self.node(r"""
let seed = 7; const rnd = n => (seed = (seed * 1103515245 + 12345) % 2147483648) % n;
const pool = ["", "", "# A", "## B", "one two three", "one 2 three", "x", "- a", "\u00e9t\u00e9 \ud83d\ude00", "| 1 | 2 |"];
const make = () => Array.from({length: rnd(9)}, () => pool[rnd(pool.length)]).join("\n") + (rnd(2) ? "\n" : "");
for (let i = 0; i < 4000; i++) {
  const now = make(), old = make(); let text = now;
  for (let n = 0; text !== old; n++) { assert(n < 40, JSON.stringify([now, old])); const c = D.changes(text, old).changes; assert(c.length, JSON.stringify([now, old, text])); text = put(text, D.back(text, old, c[rnd(c.length)])); }
  const all = D.changes(now, old).changes.map(c => D.back(now, old, c));           // and all of them at once, as Restore This Version does
  assert.equal([...all].reverse().reduce(put, now), old, JSON.stringify([now, old]));
}
""")

    def test_what_changed_is_named(self):
        self.node(r"""
const a = "# A\n\none\n", b = a + "\n# B\n\ntwo\n";
assert.deepEqual(D.summary(a, b, heads), {what: "added", heading: "B"});
assert.deepEqual(D.summary(b, a, heads), {what: "deleted", heading: "B"});
assert.equal(D.summary(a, a, heads).what, "same");
assert.deepEqual(D.summary(a, a.replace("one", "1"), heads), {what: "changed", heading: "A"});
""")


if __name__ == "__main__":
    unittest.main()
