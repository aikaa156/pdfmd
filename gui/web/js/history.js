// THE HISTORY VIEW: the versions of the open text at the side, the chosen one in the sheet with its changes marked, and the way back to it. It lies over the window until it is left
// (Back, Esc). What differs is historydiff.js's; the versions are the server's (GET /api/history); the text in the window is only changed by `apply`, as one step of Undo, and nothing is saved here.
//   AppHistory.start({box, api, words(), path(), now(), locked(), apply(edits), undo(was), headings(text), menu(anchor, items), copy(text), toast(text), left(), note(state)})
//     now(): the text in the window; apply([{from, to, insert}]); undo(was): takes the last `apply` out again, the text before it was `was`; copy(text): a new file beside the text; left(): the view was closed;
//     note({when, path, was, after}): the line over the text after a whole version was restored
//   -> {open(), close(), isOpen(), key(event), undo(), edited()}
(function () {
  "use strict";
  const LONG = 20;          // more versions than this: only the days of the newest ones are open, and the list can be narrowed
  const SLOW_MS = 300;      // reading the list says so after this time
  const SAID_MS = 6000;     // how long the line about one change that came back stays
  const DAY_MS = 864e5;

  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); kids.flat().forEach(k => e.append(k)); return e; };
  const icon = name => el("i", { className: "i i-" + name, ariaHidden: "true" });
  const button = (text, run, kind = "") => { const b = el("button", { type: "button", className: "btn " + kind, textContent: text }); b.addEventListener("click", run); return b; };

  function start(app) {
    const { box, api } = app, D = AppHistoryDiff;
    const W = (key, values = {}) => Object.entries(values).reduce((s, [k, v]) => s.replaceAll("{{" + k + "}}", () => v), app.words()[key]);
    // versions: the list, newest first; at: the chosen one ("now" or an id); against: "now", "before" or an id; pick: the next click in the list chooses `against`; n: the change in front
    // asked, turn: the answer that is waited for, of the list and of a comparison; an older one is thrown away
    let S = null, asked = 0, turn = 0, timer = 0, saidTimer = 0;

    // ---------- times ----------
    const date = v => new Date(v.when), time = v => date(v).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    const midnight = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const daysAgo = v => Math.round((midnight(new Date()) - midnight(date(v))) / DAY_MS);
    const locale = () => document.documentElement.lang || undefined;
    function dayOf(v) {                     // the heading a version stands under: its key and its words
      const ago = daysAgo(v), d = date(v);
      if (ago <= 0) return ["today", W("today")]; if (ago === 1) return ["yesterday", W("yesterday")];
      if (ago < 7) return ["day" + ago, d.toLocaleDateString(locale(), { weekday: "long" })]; if (ago < 14) return ["week", W("lastWeek")];
      const year = d.getFullYear() === new Date().getFullYear() ? undefined : "numeric"; return [d.getFullYear() + "-" + d.getMonth(), d.toLocaleDateString(locale(), { month: "long", year })];
    }
    function whenOf(v) {
      const ago = daysAgo(v); if (ago <= 0) return W("todayAt", { time: time(v) }); if (ago === 1) return W("yesterdayAt", { time: time(v) });
      const d = date(v), far = d.getFullYear() !== new Date().getFullYear();
      return W("dayAt", { day: d.toLocaleDateString(locale(), ago < 7 ? { weekday: "long" } : { day: "numeric", month: "long", year: far ? "numeric" : undefined }), time: time(v) });
    }
    const nameOf = v => v.title || (daysAgo(v) <= 0 ? time(v) : whenOf(v));

    // ---------- the versions and their texts ----------
    const find = id => S.versions.find(v => v.id === id), indexOf = id => S.versions.findIndex(v => v.id === id);
    const before = id => S.versions.slice(id === "now" ? 0 : indexOf(id) + 1).find(v => v.text !== false);
    async function textOf(id) {
      if (id === "now") return S.now;
      if (!S.texts.has(id)) S.texts.set(id, D.plain((await api.historyText(S.path, id)).text));
      return S.texts.get(id);
    }
    function change(c) {                    // the second line of a row
      if (!c) return ""; const part = c.heading;
      if (c.what === "first") return W("firstText"); if (c.what === "same") return W("noChange"); if (c.what === "title") return W("titleChanged");
      return part ? W(c.what, { part }) : W("textChanged");
    }

    // ---------- opening and leaving ----------
    async function open() {
      const path = app.path(); if (S || !path) return;
      S = { path, now: D.plain(app.now()), versions: [], texts: new Map(), at: "now", against: "before", n: 0, pick: false, only: "all", folds: {}, more: false, keeps: null, state: "reading", listOpen: false };
      const mine = ++asked; box.hidden = false; box.replaceChildren(); draw();
      timer = setTimeout(() => { if (S && asked === mine && S.state === "reading") { S.slow = true; draw(); } }, SLOW_MS);
      await load(mine);
    }
    async function load(mine, older = false) {
      const there = () => S && asked === mine;
      try {
        const r = await api.history(S.path, older ? S.versions[S.versions.length - 1].id : null); if (!there()) return;
        S.versions = older ? [...S.versions, ...r.versions] : r.versions; S.more = r.more; S.keeps = r.keeps; S.state = "ready";
        if (older) { draw(); front(S.n, false); return; }
        await sumUp(); if (!there()) return;
        let at = null;                      // it opens on the newest version that differs from the text now, so that there is something to see at once
        for (const v of S.versions) { if (v.text === false) continue; const text = await textOf(v.id).catch(() => null); if (!there()) return; at = at || v; if (text !== null && text !== S.now) { at = v; break; } if (v.change && v.change.what === "first") break; }
        if (at) { S.at = at.id; S.against = "now"; } else { S.at = "now"; S.against = "before"; }
      } catch (e) { if (!there()) return; if (older) { S.more = true; draw(); front(S.n, false); app.toast(e.message); return; } S.state = "failed"; S.problem = e.message; }
      await show(true);
    }
    async function sumUp() {                // what the text now has that its newest version has not: the second line of its row
      const mine = S, v = before("now"), now = S.now, text = v ? await textOf(v.id).catch(() => null) : null; if (S === mine && S.now === now) S.first = text === null ? null : D.summary(text, now, app.headings);
    }
    function close() {
      if (!S) return; S.naming?.(); S = null; asked++; turn++; clearTimeout(timer); clearTimeout(saidTimer); box.hidden = true; box.replaceChildren(); app.left();
    }

    // ---------- comparing ----------
    const other = () => (S.against === "now" ? "now" : S.against === "before" ? before(S.at)?.id : S.against);
    async function show(focus = false) {
      const mine = ++turn; S.n = 0; S.diff = null; S.gone = null; S.text = null; S.stop = null;
      const v = S.at === "now" ? null : find(S.at);
      if (v && v.text === false) S.gone = v; else {
        try {
          const text = await textOf(S.at), id = other(), base = id ? await textOf(id) : text; if (!S || turn !== mine) return;
          S.text = text; S.base = base; S.diff = D.changes(base, text);
        } catch (e) { if (!S || turn !== mine) return; S.gone = v || {}; S.problem = e.status === 410 || e.status === 404 ? "" : e.message; }
      }
      draw(); if (focus) row(S.at)?.focus({ preventScroll: true }); front(0, false); inSight();
    }
    const toNow = () => S.at !== "now" && S.against === "now";
    function choose(id) {
      if (S.busy) return; S.asking = false;
      if (S.pick) { S.pick = false; if (id !== S.at) S.against = id; return show(); }
      if (id === "now") S.against = "before"; else if (S.at === "now" || S.against === id) S.against = "now";
      S.at = id; S.listOpen = false; clearTimeout(saidTimer); S.said = null; return show(true);
    }
    const row = id => [...box.querySelectorAll(".hvRow")].find(r => r.dataset.id === id);
    function front(n, scroll = true) {      // the change in front: its bar is blue and Restore Only This stands beside it
      const all = S.diff ? S.diff.changes.length : 0; if (!all) return; S.n = (n + all) % all;
      const mark = String(S.n + 1); let first = null;
      for (const line of box.querySelectorAll(".hvLine[data-change]")) { const on = line.dataset.change === mark; line.classList.toggle("on", on); if (on && !first && line.dataset.words) first = line; }
      const count = box.querySelector(".hvCount"); if (count) count.textContent = W(narrow() ? "changeShort" : "changeOf", { n: mark, all });
      const one = box.querySelector(".hvOne"); if (one && first) { if (!narrow()) one.style.top = first.offsetTop - 3 + "px"; }
      if (scroll && first) { const calm = matchMedia("(prefers-reduced-motion: reduce)").matches, sheet = box.querySelector(".hvText"); sheet.scrollTo({ top: first.offsetTop - sheet.clientHeight / 3, behavior: calm ? "auto" : "smooth" }); }
    }
    function inSight() {                    // another version was chosen: its first change is on the screen, without a way there
      const first = box.querySelector(".hvLine.on[data-words]"), sheet = box.querySelector(".hvText"); sheet.scrollTop = !first || first.offsetTop + first.offsetHeight < sheet.clientHeight ? 0 : first.offsetTop - sheet.clientHeight / 3;
    }
    const narrow = () => matchMedia("(max-width: 700px)").matches;

    // ---------- bringing back ----------
    // Nothing is put in unless the text in front is still the one that was compared, of the same file: another program may have changed it, or another file came in front.
    const same = () => app.path() === S.path && D.plain(app.now()) === S.now;
    async function anew() { if (app.path() !== S.path) { close(); return; } S.now = D.plain(app.now()); await sumUp(); if (S) await show(true); app.toast(W("changedMeanwhile")); }
    // Puts edits of S.now into the text and says whether the text is then what it should be. A byte order mark or other line ends in the editor, which the comparison leaves out, move the
    // places: then the whole text is put in.
    function put(edits) {
      const raw = app.now(), want = [...edits].reverse().reduce((t, e) => t.slice(0, e.from) + e.insert + t.slice(e.to), S.now);
      app.apply(raw === S.now ? edits : [{ from: 0, to: raw.length, insert: want }]); return D.plain(app.now()) === want;
    }
    const ready = () => S && !S.busy && toNow() && !app.locked() && S.diff?.changes.length;
    async function restorePart() {
      if (!ready()) return; if (!same()) return anew();
      const mine = S, c = S.diff.changes[S.n], part = D.part(S.base, S.text, c, app.headings), comes = D.comes(S.base, S.text, c, app.headings), at = S.n, was = app.now(), edit = D.back(S.now, S.text, c);
      S.diff = null;                        // its places are those of the text before: a second click finds nothing until the new comparison is there
      if (!put([edit])) return anew();
      const after = app.now(); S.now = D.plain(after); await sumUp(); if (S !== mine) return;
      await show(true); if (S !== mine) return;
      if (S.diff?.changes.length) front(Math.min(at, S.diff.changes.length - 1), false);
      S.said = { text: part ? W(comes ? "partBack" : "partOut", { part }) : W("placeBack"), was, after }; strip();
      clearTimeout(saidTimer); saidTimer = setTimeout(() => { if (S) { S.said = null; strip(); front(S.n, false); } }, SAID_MS);
    }
    async function undo() {
      if (!S?.said || S.busy) return; const { was, after } = S.said; clearTimeout(saidTimer); S.said = null;
      if (app.path() !== S.path || app.now() !== after) return anew();
      S.diff = null; app.undo(was); S.now = D.plain(app.now()); await sumUp(); if (S) await show(true);
    }
    async function restoreAll(anyway = false) {
      if (!ready()) return; if (!same()) return anew();
      const mine = S, now = S.now, when = whenOf(find(S.at)), edits = S.diff.changes.map(c => D.back(now, S.text, c));      // what was pressed is what comes back, whatever happens meanwhile
      S.busy = true; draw(); front(S.n, false);
      try { if (!anyway) await api.keepVersion(S.path, now); }             // the text now is a version of its own first
      catch (e) { if (S !== mine) return; S.busy = false; S.stop = e.message; draw(); front(S.n, false); return; }
      if (S !== mine) return; S.busy = false; if (!same()) return anew();
      const was = app.now(); if (!put(edits)) return anew();
      const path = S.path, after = app.now(); close(); app.note({ when, path, was, after });
    }
    async function keepOne() {
      if (!same()) return anew(); const mine = S; try { await api.keepVersion(S.path, S.now); } catch (e) { app.toast(e.message); return; }
      if (S === mine) await load(++asked);
    }
    async function startGit() {              // after the question in the strip: a repository in the project's folder, and the text as its first version
      if (!same()) return anew(); const mine = S; S.asking = false; S.busy = true; strip();
      try { await api.useGit(S.path); app.toast(W("gitStarted")); } catch (e) { app.toast(e.message); }
      if (S !== mine) return; S.busy = false; await load(++asked);
    }
    function naming(v) {
      const mine = S, path = S.path, r = row(v.id), title = r.querySelector(".t"), input = el("input", { type: "text", value: v.title || "", placeholder: W("nameHint"), ariaLabel: W("nameHint") }); let done = false;
      const end = async keep => {
        if (done) return; done = true; mine.naming = null; const name = input.value.trim();
        if (keep && name !== (v.title || "")) { try { Object.assign(v, (await api.nameVersion(path, v.id, name)).version); } catch (e) { app.toast(e.message); } }
        if (S === mine) { draw(); front(S.n, false); row(v.id)?.focus(); }
      };
      S.naming = () => end(true);
      input.addEventListener("keydown", e => { e.stopPropagation(); if (e.isComposing) return; if (e.key === "Enter") end(true); else if (e.key === "Escape") { e.preventDefault(); end(false); } });
      input.addEventListener("blur", () => end(true)); input.addEventListener("click", e => e.stopPropagation());
      title.replaceChildren(input); input.focus(); input.select();
    }
    const rowMenu = (v, anchor) => app.menu(anchor, [{ label: W("name"), run: () => naming(v) }, ...(v.text === false ? [] : [{ label: W("copy"), run: async () => { const mine = S; try { const text = await textOf(v.id); if (S !== mine) return; close(); await app.copy(text); } catch (e) { app.toast(e.message); } } }])]);

    // ---------- drawing ----------
    function rows() {
      const list = el("div", { className: "hvList" }); list.setAttribute("role", "listbox"); list.setAttribute("aria-label", W("tip"));
      const add = (id, title, second, side) => {
        const r = el("div", { className: "hvRow" + (id === S.at ? " on" : id === other() && S.against !== "before" && id !== "now" ? " with" : ""), tabIndex: id === S.at ? 0 : -1 }, el("div", { className: "t" }, el("span", { className: "n" }, title), ...side), el("div", { className: "s", title: second }, second));
        r.dataset.id = id; r.setAttribute("role", "option"); r.setAttribute("aria-selected", String(id === S.at)); r.addEventListener("click", () => choose(id)); list.append(r); return r;
      };
      const day = (words, ...side) => list.append(el("div", { className: "hvDay" }, el("span", {}, words), ...side));
      const filter = S.versions.length > LONG && el("button", { type: "button", className: "hvOnly" }, W(S.only), icon("down"));
      if (filter) filter.addEventListener("click", () => app.menu(filter, ["all", "named", "built"].map(k => ({ label: W(k), check: S.only === k, run: () => { S.only = k; draw(); front(S.n, false); } }))));
      const newest = before("now"); day(W("today"), ...(filter ? [filter] : []));
      add("now", W("rowNow"), S.state === "reading" ? (S.slow ? W("reading") : "") : !newest ? W("firstText") : S.first?.what === "same" ? W("sameAs", { name: nameOf(newest) }) : change(S.first), []);
      const kept = S.versions.filter(v => S.only === "all" || (S.only === "named" ? v.title && v.source !== "commit" : v.build)), groups = [];
      for (const v of kept) { const [key, words] = dayOf(v); if (groups[groups.length - 1]?.key !== key) groups.push({ key, words, all: [] }); groups[groups.length - 1].all.push(v); }
      groups.forEach((g, n) => {
        const has = g.all.some(v => v.id === S.at), unfolded = S.folds[g.key] ?? (n === 0 || S.versions.length <= LONG && n < 2 || has);
        if (g.key !== "today") {
          const known = !S.more || n < groups.length - 1, count = known ? W("versions" + (g.all.length === 1 ? "One" : "Other"), { n: g.all.length }) : "";
          const fold = el("button", { type: "button", className: "hvFold" }, el("span", { className: "w" }, g.words), el("span", { className: "c" }, unfolded ? "" : count), icon(unfolded ? "down" : "right"));
          fold.setAttribute("aria-expanded", String(unfolded)); fold.addEventListener("click", () => { S.folds[g.key] = !unfolded; draw(); front(S.n, false); }); list.append(fold);
        }
        if (unfolded || g.key === "today") for (const v of g.all) {
          const side = [], failed = v.build && v.build.ok === false;
          if (v.source === "commit") side.push(el("span", { className: "m" }, icon("commit"), W("commit")));
          else if (v.build) side.push(el("span", { className: "m" + (failed ? " bad" : ""), title: failed ? W("failed") + (v.build.error ? ": " + v.build.error : "") : "" }, icon("ribbon"), W("pdf")));
          if (v.id === S.at) { const more = el("button", { type: "button", className: "hvMore", ariaLabel: W("menuOf", { name: nameOf(v) }) }, icon("more")); more.addEventListener("click", e => { e.stopPropagation(); rowMenu(v, more); }); side.push(more); }
          const second = v.build && failed && v.text === false ? W("failed") : change(v.change), r = add(v.id, v.title || time(v), v.title ? time(v) + (second ? ", " + second : "") : second, side);
          r.addEventListener("contextmenu", e => { e.preventDefault(); rowMenu(v, r); });
        }
      });
      if (S.more) list.append(button(W("older"), () => { S.more = false; load(++asked, true); }, "hvOlder"));
      return list;
    }
    function sheet() {
      const text = el("div", { className: "hvText", tabIndex: 0 });
      if (S.state === "failed") { text.append(el("div", { className: "hvSays" }, el("b", {}, W("notRead")), el("span", {}, S.problem), button(W("tryAgain"), () => { S.state = "reading"; load(++asked); }))); return text; }
      if (S.gone) { text.append(el("div", { className: "hvSays" }, el("b", {}, S.problem ? W("notRead") : W("gone")), el("span", {}, S.problem || W(S.gone.source === "build" ? "goneBuild" : "goneWhy")), ...(S.problem ? [button(W("tryAgain"), () => show())] : []))); return text; }
      const page = el("div", { className: "hvPage" }), rows = S.diff ? S.diff.rows : D.changes(S.now, S.now).rows, now = S.text ?? S.now;
      const heads = new Set(app.headings(now).map(h => h.line)), were = new Set(S.diff ? app.headings(S.base).map(h => h.line) : []), named = [];
      for (const r of rows) {
        const words = r.parts ? r.parts.map(([kind, t]) => (kind ? el(kind, {}, t) : t)) : r.kind && r.text ? [el(r.kind, {}, r.text)] : [r.text || "\u200b"];
        const line = el("div", { className: (r.b ? heads.has(r.b) : were.has(r.a)) ? "hvLine h" : "hvLine" }, ...words);
        if (r.change) { line.dataset.change = r.change; if (r.parts || r.text.trim()) line.dataset.words = "1"; }
        named.push(line);
      }
      page.append(...named); if (toNow() && S.diff?.changes.length && !app.locked() && !narrow()) page.append(button(W("restoreOne"), restorePart, "hvOne"));
      // the struck words are not in the version: they are left out of what is copied from it
      page.addEventListener("copy", e => {
        const sel = getSelection(); if (!sel.rangeCount) return; const part = sel.getRangeAt(0).cloneContents(); part.querySelectorAll("del, .btn").forEach(x => x.remove());
        const lines = [...part.querySelectorAll(".hvLine")]; e.preventDefault(); e.clipboardData.setData("text/plain", (lines.length ? lines.filter(l => l.textContent).map(l => l.textContent).join("\n") : part.textContent).replaceAll("\u200b", ""));
      });
      text.append(page); return text;
    }
    function strip() {
      const old = box.querySelector(".hvStrip"); if (!old) return; const all = S.diff ? S.diff.changes.length : 0, out = [], says = (t, kind = "") => { const s = el("span", { className: "hvSaid " + kind }, t); s.setAttribute("role", "status"); return s; };
      const gap = el("span", { className: "grow" });
      if (S.stop) out.push(says(W("notKeptNow", { why: S.stop }), "bad"), gap, button(W("cancel"), () => { S.stop = null; strip(); front(S.n, false); }), button(W("restoreAnyway"), () => { S.stop = null; restoreAll(true); }));
      else if (S.asking) out.push(says(W("askGit")), gap, button(W("cancel"), () => { S.asking = false; strip(); front(S.n, false); }), button(W("startGit"), startGit));
      else if (S.pick) out.push(says(W("pick")), gap, button(W("cancel"), () => { S.pick = false; strip(); front(S.n, false); }));
      else if (S.state === "ready" && !S.versions.length) out.push(says(W(S.keeps?.copies || S.keeps?.minutes || S.keeps?.beforeBuild ? "nothing" : "nothingOff")), gap, button(W("keepNow"), keepOne));
      else if (S.state === "ready" && !S.gone) {
        const against = el("button", { type: "button", className: "btn hvAgainst" }, S.against === "now" ? W("withNow") : S.against === "before" ? W("withBefore") : nameOf(find(S.against)), icon("down"));
        against.addEventListener("click", () => app.menu(against, [...(S.at === "now" ? [] : [{ label: W("withNow"), check: S.against === "now", run: () => { if (!S || S.busy) return; S.against = "now"; show(); } }]), ...(before(S.at) ? [{ label: W("withBefore"), check: S.against === "before", run: () => { if (!S || S.busy) return; S.against = "before"; show(); } }] : []),
          ...(S.versions.length > 1 ? ["-", { label: W("withOther"), run: () => { if (!S || S.busy) return; S.pick = true; S.listOpen = narrow(); draw(); } }] : [])]));
        const first = S.at !== "now" && !before(S.at) && S.against === "before";
        if (!first) out.push(el("span", { className: "dim hvWith" }, W("comparedWith")), against);
        if (all) out.push(el("span", { className: "hvKey" }, el("ins", {}, W(toNow() ? "comesBack" : "wasAdded")), el("del", {}, W(toNow() ? "goesAway" : "wasRemoved"))));
        out.push(gap);
        if (S.said) out.push(el("span", { className: "good" }, icon("check")), says(S.said.text), button(W("undo"), undo));
        else if (all) {
          if (narrow() && toNow() && !app.locked()) out.push(button(W("restoreOne"), restorePart));
          const go = (name, by, label) => { const b = el("button", { type: "button", className: "hvGo", ariaLabel: W(label), title: W(label) }, icon(name)); b.addEventListener("click", () => front(S.n + by)); return b; };
          out.push(el("span", { className: "dim hvCount" }), go("up", -1, "previousChange"), go("down", 1, "nextChange"));
        } else out.push(says(S.against === "now" ? W("same") : W("noChange"), "dim"));
      }
      old.replaceChildren(...out);
    }
    function foot() {
      const k = S.keeps, failed = k && k.failed; if (!k) return [];
      if (failed) return [icon("warn"), el("span", { className: "warn" }, W("notKept", { why: failed.message || failed.code })), button(W("tryAgain"), keepOne, "link")];
      const every = k.minutes > 0 ? "Time" : k.minutes < 0 ? "Save" : "", kept = every || k.beforeBuild ? W("kept" + (every + (k.beforeBuild ? "Build" : "")), { n: k.minutes }) : W("off");
      if (k.branch) return [kept, el("span", { title: W("inGitTip") }, W("inGit", { branch: k.branch }))];
      return k.offerGit && !app.locked() ? [kept, button(W("offerGit"), () => { if (S.busy) return; S.pick = false; S.stop = null; S.asking = true; strip(); }, "link")] : [kept];
    }
    function draw() {
      if (S.naming) return;                 // a name is being typed: all is drawn when that is done, and closing the view keeps it
      const at = box.querySelector(".hvText")?.scrollTop || 0, side = box.querySelector(".hvList")?.scrollTop || 0, v = S.at === "now" ? null : find(S.at), name = S.path.split("/").pop();
      const back = el("button", { type: "button", className: "hvBack" }, icon("left"), el("span", {}, W("back"))); back.addEventListener("click", close);
      const tab = el("button", { type: "button", className: "tab on" }, icon("history"), el("span", { className: "name" }, v ? (narrow() ? nameOf(v) : W("tab", { file: name, when: whenOf(v) })) : name), el("span", { className: "hvTabMore" }, icon("down"))); tab.addEventListener("click", () => { if (narrow()) { S.listOpen = !S.listOpen; box.classList.toggle("list", S.listOpen); } });
      const all = button(W(narrow() ? "restoreShort" : "restore"), () => restoreAll(), "primary"); all.hidden = !v || app.locked(); all.disabled = !toNow() || !S.diff?.changes.length || !!S.gone || !!S.busy;
      box.classList.toggle("list", S.listOpen); box.classList.toggle("pick", S.pick);
      box.replaceChildren(el("header", { className: "hvBar" }, el("div", { className: "hvLeft" }, back), el("div", { className: "hvHead" }, tab, el("span", { className: "grow" }), all)), rows(), el("section", { className: "hvSheet" }, el("div", { className: "hvStrip" }), sheet()), el("footer", { className: "hvFoot" }, ...foot()));
      strip(); box.querySelector(".hvText").scrollTop = at; box.querySelector(".hvList").scrollTop = side;
    }

    // ---------- the keys: true = taken ----------
    function key(e) {
      if (!S || e.target.closest?.("input")) return false;
      if (e.key === "Escape") { if (S.asking) { S.asking = false; strip(); front(S.n, false); } else if (S.pick) { S.pick = false; draw(); front(S.n, false); } else if (S.listOpen) { S.listOpen = false; draw(); front(S.n, false); } else close(); return true; }
      const at = e.target.closest?.(".hvRow"); if (!at) return false;
      const list = [...box.querySelectorAll(".hvRow")], to = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (to) { const next = list[list.indexOf(at) + to]; if (next) { if (S.pick) next.focus(); else choose(next.dataset.id); next.scrollIntoView?.({ block: "nearest" }); } return true; }
      if (e.key === "Enter" || e.key === " ") { if (S.pick) choose(at.dataset.id); return true; }
      if (e.key === "F2" && at.dataset.id !== "now") { naming(find(at.dataset.id)); return true; }
      return false;
    }
    matchMedia("(max-width: 700px)").addEventListener("change", () => { if (S) { draw(); front(S.n, false); } });
    return { open, close, isOpen: () => !!S, key, undo, state: () => S };
  }
  window.AppHistory = { start };
})();
