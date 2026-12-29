// WHAT DIFFERS BETWEEN TWO VERSIONS of a text, for the History view. Pure functions, no page; the lines are compared by merge.js.
//   changes(a, b)      a: what a version is compared with, b: the version. {rows, changes}
//     rows             [{kind, text | parts, change, a, b}], what is drawn, in order. kind "" (in both), "ins" (only in b), "del" (only in a), "mix" (one line with its words marked:
//                      parts [[kind, text]]); change: the number of its change from 1, 0 = none; a, b: the number of the line in either text, from 1, 0 = not in it
//     changes          [{a: [from, to], b: [from, to]}]: the lines of a that the lines of b would replace, counted from 0, `to` is not in it
//   back(a, b, change) {from, to, insert}: puts one change of b into a. Every change put back, from the last to the first, makes a into b.
//   summary(a, b, headings)  what b changed in a, as the server says it: {what: same | title | added | deleted | changed, heading}
//   part(a, b, change, headings)  the heading that a change belongs to, "" where there is none
// Both texts have their lines ended by \n, as the editor gives them (`plain`).
(function (root) {
  "use strict";
  const PAIRS = 1e4;       // the largest place, lines of a times lines of b, that is searched for lines that are alike; a larger one is shown as gone and come. For speed only.
  const LIKE = 0.5;        // two lines count as one that was changed when this share of their words agrees
  const FEW = 3;           // fewer equal words than this between two changes are marked with them: phrases are read more easily than crumbs

  const plain = text => text.replace(/^\ufeff/, "").replace(/\r\n?/g, "\n");
  const heading = line => /^ {0,3}#{1,6}\s/.test(line);
  const wordsOf = text => text.toLowerCase().match(/[\p{L}\p{N}_]+/gu) || [];
  const tokens = text => text.match(/[\p{L}\p{N}\p{M}_]+|\s+|[^]/gu) || [];

  // The stretches as steps in the order of the texts: [equal, i, j, k, l], lines i..j of a and k..l of b.
  function steps(a, b) {
    const out = []; let i = 0, k = 0;
    for (const [x, y, n] of [...root.AppMerge.same(a, b), [a.length, b.length, 0]]) {
      if (x > i || y > k) out.push([false, i, x, k, y]);
      if (n) out.push([true, x, x + n, y, y + n]);
      i = x + n; k = y + n;
    }
    return out;
  }
  // The places where a and b differ. Empty lines alone never separate two of them, or paragraphs with nothing in common would stand side by side.
  function places(a, b) {
    const out = [];
    for (const [equal, i, j, k, l] of steps(a, b)) {
      const last = out[out.length - 1];
      if (equal) { out.push([a.slice(i, j).some(x => x.trim()) || j === a.length ? "equal" : "gap", i, j, k, l]); continue; }
      if (last && last[0] === "gap" && out.length > 1 && out[out.length - 2][0] === "diff") { out.pop(); const d = out[out.length - 1]; d[2] = j; d[4] = l; }
      else out.push(["diff", i, j, k, l]);
    }
    return out;
  }
  // 0 to 1: how much of the shorter line is in the longer one, in the same order. A heading is never like a paragraph.
  function alike(x, y) {
    if (!x.words.length || !y.words.length || x.head !== y.head) return 0;
    const same = root.AppMerge.same(x.words, y.words).reduce((n, s) => n + s[2], 0), all = x.words.length + y.words.length;
    return Math.max(2 * same / all, same > FEW ? same / Math.min(x.words.length, y.words.length) : 0);
  }
  function marked(x, y) {
    const a = tokens(x), b = tokens(y), all = steps(a, b), out = [];
    all.forEach(([equal, i, j, k, l], n) => {
      const gone = a.slice(i, j).join(""), come = b.slice(k, l).join(""), last = out[out.length - 1];
      if (equal && n && n < all.length - 1 && gone.trim().split(/\s+/).filter(Boolean).length < FEW) equal = false;
      if (last && !equal && !last[0]) { last[1] += gone; last[2] += come; } else out.push([equal, gone, come]);
    });
    const parts = [];
    for (const [equal, gone, come] of out) { if (equal) parts.push(["", come]); else { if (gone) parts.push(["del", gone]); if (come) parts.push(["ins", come]); } }
    return parts;
  }
  // A changed place as rows: the two lines most alike become one with its words marked; what is before and after them is treated the same way.
  function pair(A, B, i, j, k, l, put) {
    const work = [[i, j, k, l]];
    while (work.length) {
      const [i, j, k, l, mix] = work.pop();
      if (mix) { put({ kind: "mix", parts: marked(A[i], B[k]), a: i + 1, b: k + 1 }); continue; }
      let best = [0, 0, 0];
      if ((j - i) * (l - k) <= PAIRS) {
        const read = x => ({ words: wordsOf(x), head: heading(x) }), left = A.slice(i, j).map(read), right = B.slice(k, l).map(read);
        left.forEach((x, m) => right.forEach((y, n) => { const s = alike(x, y); if (s > best[0]) best = [s, i + m, k + n]; }));
      }
      if (best[0] < LIKE) {
        for (let m = i; m < j; m++) put({ kind: "del", text: A[m], a: m + 1, b: 0 });
        for (let n = k; n < l; n++) put({ kind: "ins", text: B[n], a: 0, b: n + 1 });
      } else work.push([best[1] + 1, j, best[2] + 1, l], [best[1], 0, best[2], 0, true], [i, best[1], k, best[2]]);      // the last one is done first
    }
  }
  function changes(a, b) {
    const A = a.split("\n"), B = b.split("\n"), rows = [], found = [];
    for (const [kind, i, j, k, l] of places(A, B)) {
      if (kind !== "diff") { for (let n = 0; n < j - i; n++) rows.push({ kind: "", text: A[i + n], change: 0, a: i + n + 1, b: k + n + 1 }); continue; }
      found.push({ a: [i, j], b: [k, l] });
      pair(A, B, i, j, k, l, row => rows.push({ ...row, change: found.length }));
    }
    return { rows, changes: found };
  }
  function back(a, b, change) {
    const A = a.split("\n"), put = b.split("\n").slice(...change.b), [i, j] = change.a;
    const start = n => { let at = 0; for (let m = 0; m < n; m++) at += A[m].length + 1; return at; };
    if (j < A.length) return { from: start(i), to: start(j), insert: put.map(x => x + "\n").join("") };
    if (!i) return { from: 0, to: a.length, insert: put.join("\n") };
    return { from: start(i) - 1, to: a.length, insert: put.map(x => "\n" + x).join("") };          // the last lines: the line end before them goes or comes with them
  }

  const above = (list, line) => { let title = ""; for (const h of list) { if (h.line > line) break; title = h.title; } return title; };
  function part(a, b, change, headings) {
    const inside = (list, [from, to]) => list.find(h => h.line > from && h.line <= to);
    const now = headings(b), before = headings(a), h = inside(now, change.b) || inside(before, change.a);
    return h ? h.title : change.b[1] > change.b[0] ? above(now, change.b[0] + 1) : above(before, change.a[0] + 1);
  }
  // Whether the part that `part` names comes with the change, or goes: a heading can go while other lines come in its place.
  function comes(a, b, change, headings) {
    const has = (text, [from, to]) => headings(text).some(h => h.line > from && h.line <= to);
    return has(b, change.b) || !has(a, change.a) && change.b[1] > change.b[0];
  }
  function summary(a, b, headings) {
    if (a === b) return { what: "same", heading: null };
    const before = headings(a), now = headings(b), count = list => { const n = new Map(); for (const h of list) n.set(h.title, (n.get(h.title) || 0) + 1); return n; };
    const had = count(before), has = count(now), come = now.find(h => (has.get(h.title) || 0) > (had.get(h.title) || 0)), gone = before.find(h => (had.get(h.title) || 0) > (has.get(h.title) || 0));
    if (come && !had.has(come.title)) return { what: "added", heading: come.title };
    if (gone && !has.has(gone.title)) return { what: "deleted", heading: gone.title };
    const all = changes(a, b).changes; if (!all.length) return { what: "same", heading: null };
    const size = c => Math.max(c.a[1] - c.a[0], c.b[1] - c.b[0]), most = all.reduce((x, y) => (size(y) > size(x) ? y : x));
    const title = part(a, b, most, headings); return { what: "changed", heading: title || null };
  }
  root.AppHistoryDiff = { plain, changes, back, part, comes, summary };
})(typeof window === "undefined" ? globalThis : window);
