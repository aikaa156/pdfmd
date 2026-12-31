// A tray is one output. Editing rearranges references, never the input PDFs.
(function (root) {
  "use strict";
  function table() {
    const selected = new Set(), history = [], baseline = new Set();
    let anchor, sequence = 0;
    const key = row => row.map(p => p.id + ":" + p.turn).join(",");
    const pages = () => t.trays.flat();
    const chosen = p => selected.has(p.id);
    const clear = () => { selected.clear(); anchor = null; };
    function change(rows) {
      rows = rows.filter(row => row.length);
      if (rows.map(key).join("|") === t.trays.map(key).join("|")) return;
      history.push(t.trays);
      t.trays = rows;
      clear();
    }
    const t = {
      trays: [], selected, chosen, clear, pages,
      get canUndo() { return !!history.length; },
      add(file, count) {
        const row = Array.from({ length: count }, (_, index) => ({ id: ++sequence, file, index, turn: 0 }));
        baseline.add(key(row));
        t.trays = [...t.trays, row];
        // Adding a file must not make Undo remove it with the last edit.
        for (let i = 0; i < history.length; i++) history[i] = [...history[i], row];
      },
      select(page, event = {}) {
        const all = pages();
        if (event.shiftKey && anchor) {
          const a = all.indexOf(anchor), b = all.indexOf(page);
          selected.clear();
          for (const p of all.slice(Math.min(a, b), Math.max(a, b) + 1)) selected.add(p.id);
          return;
        }
        if (!event.ctrlKey && !event.metaKey) selected.clear();
        if (chosen(page)) selected.delete(page.id); else selected.add(page.id);
        anchor = page;
      },
      turn() { change(t.trays.map(row => row.map(p => chosen(p) ? { ...p, turn: (p.turn + 90) % 360 } : p))); },
      remove() { change(t.trays.map(row => row.filter(p => !chosen(p)))); },
      cut(i, at) {
        const rows = t.trays.slice(), row = rows[i];
        rows.splice(i, 1, row.slice(0, at), row.slice(at));
        change(rows);
      },
      join(i) {
        const rows = t.trays.slice();
        rows.splice(i, 2, [...rows[i], ...rows[i + 1]]);
        change(rows);
      },
      affected() { return t.trays.filter(row => !selected.size || row.some(chosen)); },
      merge() {
        const group = t.affected();
        if (group.length < 2) return;
        change(t.trays.map(row => row === group[0] ? group.flat() : group.includes(row) ? [] : row));
      },
      move(i, at) {
        const moving = pages().filter(chosen);
        change(t.trays.map((row, j) => {
          const rest = row.filter(p => !chosen(p));
          if (i === j) rest.splice(row.slice(0, at).filter(p => !chosen(p)).length, 0, ...moving);
          return rest;
        }));
      },
      extract() {
        const rows = t.trays.map(row => row.filter(p => !chosen(p)));
        rows.splice(t.trays.findIndex(row => row.some(chosen)) + 1, 0, pages().filter(chosen));
        change(rows);
      },
      undo() {
        if (!history.length) return false;
        t.trays = history.pop(); clear(); return true;
      },
      changed: row => !baseline.has(key(row)),
      changes: () => t.trays.filter(t.changed).map(row => row.map(p => [p.file, p.index, p.turn])),
      saved() {
        history.length = 0; clear(); baseline.clear();
        for (const row of t.trays) baseline.add(key(row));
      }
    };
    return t;
  }
  const api = { table };
  if (typeof module !== "undefined") module.exports = api;
  else root.AppTrays = api;
})(globalThis);
