// THE FIND BAR in the bottom row: what is looked for, what stands in its place, the ticks at the edge of the text, and the list of every match (opening
// upwards over the sheets). What a match is says find.js; the search runs in a worker, so an expression that never ends stops after a time instead of the
// page. It knows the editor by its contract (editor.js) and the page by `page`:
//   editor()  ticksHost?()  readable() (a text is shown)  locked?()  num(setting)  label(command)  words?() (the `find` section of words/en.json)
(function () {
  "use strict";
  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
  const icon = name => { const i = el("i", { className: "i i-" + name }); i.setAttribute("aria-hidden", "true"); return i; };

  // Each match's vertical position in the whole text, as a fraction in [0, 1], in one linear pass.
  function textFractions(text, places, totalLines) {
    const n = places.length / 2, total = Math.max(1, totalLines || 1), out = new Float64Array(n);
    let line = 1, at = 0;
    for (let i = 0; i < n; i++) {
      const p = places[2 * i];
      for (let nl; (nl = text.indexOf("\n", at)) >= 0 && nl < p; at = nl + 1) line++;
      out[i] = (line - 0.5) / total;
    }
    return out;
  }

  // At most one tick per pixel row so thousands of matches stay fast; the current match's row wins.
  function tickRows(fractions, currentIndex, height, tickHeight = 3) {
    const h = Math.floor(height || 0);
    if (h <= 0 || !fractions.length) return [];
    const span = Math.max(1, h - tickHeight), rows = new Map();
    for (let i = 0; i < fractions.length; i++) {
      const f = Math.min(1, Math.max(0, fractions[i])), row = Math.round(f * span);
      if (i === currentIndex) rows.set(row, true);
      else if (!rows.has(row)) rows.set(row, false);
    }
    return [...rows.entries()].map(([row, now]) => ({ row, now }));
  }

  function drawTicks(container, fractions, currentIndex) {
    if (!container) return;
    const rows = tickRows(fractions, currentIndex, container.clientHeight);
    container.replaceChildren(...rows.map(({ row, now }) => {
      const tick = el("i", now ? { className: "now" } : {});
      tick.style.top = row + "px";
      return tick;
    }));
  }

  function AppFindBar(box, page) {
    const word = (key, vars) => {
      const all = page.words?.() || {}, raw = all[key];
      let text = raw && typeof raw === "object" ? (vars && vars.count === 1 ? raw.one : raw.other) : raw;
      if (typeof text !== "string") return "";
      if (vars) text = text.replace(/\{\{(\w+)\}\}/g, (_, k) => (k in vars ? String(vars[k]) : ""));
      return text;
    };
    const field = (name, id) => { const f = el("textarea", { id, rows: 1, spellcheck: false, placeholder: name }); f.setAttribute("aria-label", name); f.autocapitalize = "off"; return f; };
    const sign = (text, name, id) => { const b = el("button", { type: "button", id, textContent: text, title: name, className: "sign" }); b.setAttribute("aria-label", name); b.setAttribute("aria-pressed", "false"); return b; };
    const press = (text, title, id, run, cls = "") => el("button", { type: "button", id, textContent: text, title, className: cls, onclick: run });
    const iconBtn = (name, label, title, id, run) => {
      const b = el("button", { type: "button", id, title, className: "icon", onclick: run }, icon(name));
      b.setAttribute("aria-label", label);
      return b;
    };

    const what = field(word("find"), "findText"), by = field(word("replaceWith"), "findBy"), says = el("span", { id: "findSays" });
    says.setAttribute("role", "status");
    const rules = {
      case: sign("Aa", word("case"), "findCase"),
      word: sign("W", word("word"), "findWord"),
      regex: sign(".*", word("regex"), "findRegex"),
    };
    const back = iconBtn("up", word("previous"), word("previous"), "findPrevious", () => go(-1));
    const on = iconBtn("down", word("next"), word("next"), "findNext", () => go(1));
    const more = press(word("replace"), word("replace"), "findMore", () => { showReplace(!replacing); (replacing ? by : what).focus(); });
    const listed = press(word("list"), word("listTip"), "findList", () => { listing = !listing; listed.setAttribute("aria-pressed", String(listing)); showList(); });
    const closeBtn = iconBtn("close", word("close"), word("closeTip"), "findClose", () => close());
    const one = press(word("replace"), word("replaceTip"), "findReplace", () => replaceOne(), "btn");
    const every = press(word("replaceAll"), word("replaceAllTip"), "findReplaceAll", () => replaceAll(), "btn");
    const framed = (...kids) => el("div", { className: "frame" }, ...kids);
    const second = el("div", { className: "row replaceRow", hidden: true }, framed(icon("pen"), by), el("div", { className: "actions" }, one, every));
    const list = el("div", { id: "findRows", hidden: true });
    list.setAttribute("role", "listbox"); list.setAttribute("aria-label", word("matches"));
    listed.setAttribute("aria-pressed", "false"); more.setAttribute("aria-expanded", "false"); more.setAttribute("aria-pressed", "false");
    box.append(
      el("div", { className: "row" }, framed(icon("search"), what, ...Object.values(rules)), says, el("div", { className: "keys" }, back, on, more, listed, closeBtn)),
      second,
      list
    );
    box.hidden = true; box.setAttribute("role", "search"); box.setAttribute("aria-label", word("find"));

    const ticksEl = el("div", { className: "findTicks" });
    ticksEl.setAttribute("aria-hidden", "true");
    let observedHost = null;
    const ticksResize = typeof ResizeObserver === "function" ? new ResizeObserver(() => { if (open_() && count()) paintTicks(current()); }) : null;

    let replacing = false, listing = false, places = [], fractionsFor = null, fractions = [], error = "", busy = false, from = 0, timer = 0, worker = null, home = "", turn = 0, waiting = null;
    const query = () => ({ text: what.value, regex: on_("regex"), case: on_("case"), word: on_("word") }), on_ = r => rules[r].getAttribute("aria-pressed") === "true";
    const count = () => places.length / 2, open_ = () => !box.hidden;

    // One question to the worker; a newer one, or one that takes too long, ends it. A browser that refuses the worker searches in the page.
    function stop() { if (waiting) { clearTimeout(waiting.clock); waiting = null; worker.terminate(); worker = null; } }
    function ask(message) {
      stop();
      const id = ++turn;
      const here = () => {
        const wrong = AppFind.compile(message.q).error;
        return wrong ? { error: wrong } : message.by !== undefined ? { changes: AppFind.changes(message.q, message.by, message.text) } : { places: AppFind.all(message.q, message.text).flatMap(([a, b]) => [a, b]) };
      };
      if (worker === null) { try { worker = new Worker(home = home || URL.createObjectURL(new Blob([AppFind.source], { type: "text/javascript" }))); } catch (e) { worker = undefined; } }
      if (worker === undefined) return Promise.resolve(here());
      return new Promise(done => {
        const seconds = page.num("findSeconds");
        waiting = { clock: seconds > 0 ? setTimeout(() => { stop(); done({ error: word("stopped", { s: seconds }) }); }, seconds * 1000) : 0 };
        worker.onmessage = e => { if (e.data.id !== id) return; clearTimeout(waiting && waiting.clock); waiting = null; done(e.data); };
        worker.onerror = e => { e.preventDefault(); stop(); worker = undefined; done(here()); };
        worker.postMessage({ id, ...message });
      }).then(answer => (id === turn ? answer : null));
    }

    function setPlaces(next) { places = next; fractionsFor = null; fractions = []; }
    // Looks again. `move`: on to the first match from where the search began (while the words are typed).
    async function look(move) {
      clearTimeout(timer);
      if (!open_()) return;
      if (!page.readable() || !what.value) { stop(); turn++; setPlaces([]); error = ""; busy = false; show(); return; }
      busy = true; show();
      const answer = await ask({ q: query(), text: page.editor().getText() });
      if (!answer) return;                                  // a newer question is on its way
      busy = false; error = answer.error || ""; setPlaces(answer.places || []);
      if (move && count()) { const i = first(from); select(i < count() ? i : 0); }
      show();
    }
    // the first match that begins at `at` or later
    function first(at) { let a = 0, b = count(); while (a < b) { const m = (a + b) >> 1; if (places[2 * m] < at) a = m + 1; else b = m; } return a; }
    // the match that is selected now, or -1
    function current() { const s = page.editor().selection(), i = first(s.from); return i < count() && places[2 * i] === s.from && places[2 * i + 1] === s.to ? i : -1; }
    function select(i) { page.editor().setSelection(places[2 * i], places[2 * i + 1], true); }

    function paintTicks(at) {
      const host = page.ticksHost?.();
      if (!host) return;
      if (!ticksEl.isConnected || ticksEl.parentNode !== host) {
        host.append(ticksEl);
        if (ticksResize && observedHost !== host) { ticksResize.disconnect(); ticksResize.observe(host); observedHost = host; }
      }
      if (!open_() || !count()) { ticksEl.replaceChildren(); return; }
      if (fractionsFor !== places) {
        const ed = page.editor();
        fractions = textFractions(ed.getText(), places, ed.lineCount());
        fractionsFor = places;
      }
      drawTicks(ticksEl, fractions, at);
    }

    function show() {
      const n = count(), at = n ? current() : -1, said = k => k.toLocaleString("en");
      what.setAttribute("aria-invalid", String(!!error));
      if (!busy) {
        says.textContent = error || (!what.value ? "" : !n ? word("findNone") : at >= 0 ? word("findOf", { at: said(at + 1), all: said(n) }) : word("findFound", { all: said(n) }));
        says.title = error;
      }      // while it looks, the last answer stays
      const has = n > 0;
      back.hidden = on.hidden = listed.hidden = !has;
      more.hidden = !has && !replacing && !!what.value;
      for (const b of [back, on, one, every]) b.disabled = !has;
      every.textContent = has ? word("replaceIn", { count: n, n: said(n) }) : word("replaceAll");
      page.editor().showFound(open_() ? places : []);
      paintTicks(at);
      showList(at);
    }
    function showList(at = -1) {
      list.hidden = !listing || !count();
      if (list.hidden) { list.textContent = ""; list.of = null; return; }
      if (list.of !== places) {
        const text = page.editor().getText(), most = Math.min(count(), page.num("findListMost")), starts = Array.from({ length: most }, (_, i) => places[2 * i]), lines = AppFind.lines(text, starts);
        list.of = places; list.textContent = "";
        list.append(...starts.map((a, i) => {
          const b = places[2 * i + 1], begins = a ? text.lastIndexOf("\n", a - 1) + 1 : 0, left = Math.max(begins, a - 20), end = text.indexOf("\n", a), right = Math.min(end < 0 ? text.length : end, Math.max(a, Math.min(b, a + 80)) + 80);
          const row = el("div", { className: "hit", onclick: () => { select(i); page.editor().focus(); show(); } }, el("span", { className: "no" }, String(lines[i])),
            el("span", { className: "said" }, (left > begins ? "\u2026" : "") + text.slice(left, a), el("mark", {}, text.slice(a, Math.min(b, right))), text.slice(Math.min(b, right), right)));
          row.setAttribute("role", "option"); return row;
        }));
        if (most < count()) list.append(el("div", { className: "dim rest" }, word("firstOf", { shown: most.toLocaleString("en"), all: count().toLocaleString("en") })));
      }
      [...list.children].forEach((row, i) => { if (row.classList.contains("hit")) row.setAttribute("aria-selected", String(i === at)); });
      if (at >= 0 && list.children[at]) list.children[at].scrollIntoView({ block: "nearest" });
    }

    function go(step) {
      if (!open_()) { open(); if (!what.value) return; }
      if (busy || !count()) { if (what.value) { from = page.editor().selection().from; look(true); } return; }
      const s = page.editor().selection(), at = current(), n = count();
      let i = at >= 0 ? at + step : step > 0 ? first(s.from) : first(s.from) - 1;
      select((i + n) % n); from = page.editor().selection().from; show();      // past the last match on from the first
    }
    async function replaceOne() {
      if (page.locked?.()) return;
      const at = busy ? -1 : current();
      if (at < 0) { go(1); return; }
      const ed = page.editor(), q = query(), a = places[2 * at], m = AppFind.all(q, ed.getText(), a, places[2 * at + 1], 1)[0];
      if (!m || m[0] !== a) { look(false); return; }
      const insert = AppFind.put(q, by.value, m[2]);
      ed.change([{ from: a, to: m[1], insert }]); from = a + insert.length + (m[1] === a ? 1 : 0);      // an empty match is not found at its own place again
      await look(true);
    }
    async function replaceAll() {
      if (page.locked?.()) return;
      const ed = page.editor(), text = ed.getText();
      busy = true;
      const answer = await ask({ q: query(), text, by: by.value });
      if (!answer) return;
      busy = false;
      if (answer.error) { error = answer.error; show(); return; }
      if (page.editor() !== ed || ed.getText() !== text) { look(false); return; }                       // typed meanwhile: these places are not true any more
      if (answer.changes.length) ed.change(answer.changes);
      await look(false);
      says.textContent = word("replaced", { n: answer.changes.length.toLocaleString("en") });
    }

    function showReplace(yes) { replacing = yes; second.hidden = !yes; more.setAttribute("aria-expanded", String(yes)); more.setAttribute("aria-pressed", String(yes)); }
    function grow(f) { f.rows = Math.min(f.value.split("\n").length, 6); }
    // The words of the last search stay in the field; an empty one takes the selection, when that is within a line.
    function open(replace) {
      if (!page.readable()) return;
      const ed = page.editor(), s = ed.selection(), chosen = ed.slice(s.from, s.to);
      const prevKey = page.label("edit.findPrevious"), nextKey = page.label("edit.findNext");
      back.title = word("previous") + (prevKey ? " (" + prevKey + ")" : "");
      on.title = word("next") + (nextKey ? " (" + nextKey + ")" : "");
      box.hidden = false; from = s.from;
      if (replace) showReplace(true);
      if (!what.value && chosen && !chosen.includes("\n")) what.value = chosen;
      what.focus(); what.select(); look(false);
    }
    function close() {
      if (!open_()) return;
      box.hidden = true; stop(); turn++; busy = false; clearTimeout(timer);
      page.editor().showFound([]); ticksEl.replaceChildren(); page.editor().focus();
    }
    function useSelection() {
      const s = page.editor().selection(), chosen = page.editor().slice(s.from, s.to);
      if (!chosen) return;
      what.value = chosen; grow(what);
      for (const r of ["regex", "word"]) rules[r].setAttribute("aria-pressed", "false");                 // the selected words themselves are meant
      if (open_()) look(false);
    }
    for (const r in rules) rules[r].onclick = () => { rules[r].setAttribute("aria-pressed", String(!on_(r))); look(true); };
    what.addEventListener("input", () => { grow(what); look(true); });
    by.addEventListener("input", () => grow(by));
    box.addEventListener("keydown", e => {
      if (e.isComposing) return;
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (e.key !== "Enter" || !(e.target === what || e.target === by) || e.ctrlKey || e.metaKey) return;
      e.preventDefault();
      if (e.altKey) { e.target.setRangeText("\n", e.target.selectionStart, e.target.selectionEnd, "end"); e.target.dispatchEvent(new Event("input")); }
      else if (e.target === by) replaceOne(); else go(e.shiftKey ? -1 : 1);
    });
    return {
      open, close, go, useSelection, isOpen: open_, busy: () => busy,
      // The text was edited: its matches move with it, and are looked for again after a pause.
      edited() { if (!open_()) return; clearTimeout(timer); timer = setTimeout(() => look(false), page.num("statusDelayMs")); },
      // Another file, or another editor, is shown.
      shown() { if (!open_()) return; setPlaces([]); if (!page.readable()) { box.hidden = true; ticksEl.replaceChildren(); return; } from = page.editor().selection().from; look(false); },
      selected() { if (open_() && !busy && count()) show(); },
    };
  }
  AppFindBar.textFractions = textFractions;
  AppFindBar.tickRows = tickRows;
  AppFindBar.drawTicks = drawTicks;
  window.AppFindBar = AppFindBar;
})();
