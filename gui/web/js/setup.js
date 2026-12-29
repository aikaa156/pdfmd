// THE FIRST WINDOW: the programs that pdfmd can use, what of them is on this computer, and the downloads. `start` is what happens, without the DOM; `dialog` draws it.
// The rows, their order, sizes and first ticks come from the server's list (GET /api/programs, lib/pdfmd_install/programs.json), the words from words/en.json: none
// stands here. What was ticked is kept here until Download is pressed; from then on the server's queue says what is true, and it goes on when the window is closed.
//   start({ api, words, draw(), pick(kind, program) -> a path or null, status(text or ""), every (ms between two looks at the queue) })
(function (root) {
  "use strict";
  const HERE = ["found", "own", "yours"], RUNS = ["waiting", "fetching", "unpacking", "starting"], MB = 1e6, GB = 1e9;
  const fill = (text, more = {}) => text.replace(/\{\{(\w+)\}\}/g, (all, key) => more[key] ?? all);
  const mb = bytes => Math.max(1, Math.round(bytes / MB)).toLocaleString("en"), done = bytes => Math.floor(bytes / MB).toLocaleString("en");
  const gb = bytes => bytes >= 9.95 * GB ? Math.round(bytes / GB).toLocaleString("en") : (bytes / GB).toFixed(1);
  // a long path loses its middle, never its end
  function short(path, most = 44) {
    if (path.length <= most) return path;
    const cut = path.includes("\\") ? "\\" : "/", parts = path.split(cut), head = parts.slice(0, 2).join(cut); let tail = parts.pop();
    while (parts.length > 2 && (head + cut + "…" + cut + parts.at(-1) + cut + tail).length <= most) tail = parts.pop() + cut + tail;
    return head + cut + "…" + cut + tail;
  }
  const drive = path => /^[A-Za-z]:/.test(path) ? path.slice(0, 2) : short(path, 24);

  function start(o) {
    const w = o.words.first, say = (key, more) => fill(w[key], { app: o.words.app, ...more });
    let list = null, found = null, queue = new Map(), error = "", asked = false, polling = null, gone = false;
    const ticks = new Map(), shown = new Map();                  // what a person has ticked or unticked; the program they showed that is not the right one
    const draw = () => { if (!gone) o.draw(); };
    const rows = () => (list?.programs || []).filter(p => p.start !== "no" && (p.fetchable || here(p.id) || queue.has(p.id)));
    const of = id => list?.programs.find(p => p.id === id);
    const state = id => found?.[id]?.state || "missing", at = id => queue.get(id)?.state;
    const here = id => at(id) === "done" || HERE.includes(state(id));
    const runs = id => RUNS.includes(at(id)), running = () => [...queue.values()].some(q => RUNS.includes(q.state));
    const offline = () => queue.size > 0 && [...queue.values()].every(q => q.state === "failed" && q.reason === "offline");
    const failed = id => at(id) === "failed" && !offline();
    const wanted = p => ticks.get(p.id) ?? (p.start === "ticked");
    const free = () => list?.folder?.free ?? null, room = bytes => bytes < GB ? say("driveFreeMb", { mb: done(bytes) }) : say("driveFree", { gb: gb(bytes) });
    const fits = p => free() === null || !p.size?.disk || p.size.disk <= free();
    const lacks = p => (p.needs || []).find(id => of(id) && !here(id) && !runs(id) && !chosen(of(id)));
    const open = p => !!found && p.fetchable && !here(p.id) && !runs(p.id) && !failed(p.id) && fits(p) && !lacks(p);     // it has a box
    function chosen(p) { return open(p) && wanted(p); }
    const selected = () => rows().filter(chosen), sum = (all, key) => all.reduce((n, p) => n + (p.size?.[key] || 0), 0);

    async function look() {
      error = ""; found = null; draw();
      try { list = await o.api.programs(); take(list.queue); draw(); found = (await o.api.programsFound()).found; } catch (e) { error = e.message; }
      if (running()) poll();
      draw();
    }
    function take(entries) { queue = new Map((entries || []).map(q => [q.id, q])); tell(); }
    function tell() {
      const now = [...queue.values()].find(q => RUNS.includes(q.state) && q.state !== "waiting");
      o.status?.(now ? say("status", { program: of(now.id)?.name || now.id, done: done(now.done || 0), mb: mb(now.total || of(now.id)?.size?.download || 0) }) : "");
    }
    // one look after the other, as long as something runs; it goes on without the window, for the line below the text
    function poll() {
      return polling ||= (async () => {
        while (running()) {
          await new Promise(next => setTimeout(next, o.every));
          // a server that does not answer once may answer the next time; one that refuses will not
          try { take((await o.api.programsQueue()).queue); error = ""; } catch (e) { error = e.message; if (e.status) break; }
          draw();
        }
        polling = null;
      })();
    }
    async function get(ids) {
      if (!ids.length || asked) return;
      asked = true; error = ""; draw();
      try { take((await o.api.getPrograms(ids)).queue); } catch (e) { error = e.message; }
      asked = false; draw(); if (running()) return poll();
    }
    async function tick(id, on) {
      ticks.set(id, on); draw();
      if (on && running() && chosen(of(id))) await get([id]);      // during the downloads a tick adds the program
    }
    async function stop(id) {
      try { take((await o.api.stopProgram(id)).queue); ticks.set(id, false); } catch (e) { error = e.message; }
      draw();
    }
    async function have(id) {
      const p = of(id), path = await o.pick("program", p); if (!path) return;
      try {
        const r = await o.api.placeProgram(id, path);
        if (r.state === "yours") { shown.delete(id); found = { ...found, [id]: { state: "yours", version: r.version, path: r.file || path } }; } else shown.set(id, { ...r, file: r.file || path });
      } catch (e) { error = e.message; }
      draw();
    }
    async function folder(path) {
      const to = path || await o.pick("folder"); if (!to) return;
      try {
        list = { ...list, folder: await o.api.programsFolder(to) }; error = ""; draw();
        found = (await o.api.programsFound()).found;                  // what is in that folder already needs no download
      } catch (e) { error = e.message; }
      draw();
    }

    function row(p) {
      const f = found?.[p.id] || {}, q = queue.get(p.id), s = shown.get(p.id), need = found && !here(p.id) && !runs(p.id) && lacks(p);
      const out = { id: p.id, name: p.name, says: o.words.programs[p.id] || "", tone: "", box: null, end: "size", right: say("size", { mb: mb(p.size?.download || 0) }), off: false };
      const words = (key, tone, more) => { out.says = say(key, more); out.tone = tone; };
      if (runs(p.id)) {
        if (q.state === "waiting") return { ...out, end: "text", right: w.waiting };
        const total = q.total || p.size?.download || 0, got = q.state === "fetching" ? q.done || 0 : total;
        return { ...out, end: "progress", part: total ? got / total : 0, right: say("progress", { done: done(got), mb: mb(total) }) };
      }
      if (at(p.id) === "done") return { ...out, end: "tick", right: w.installed };
      if (f.state === "yours") { words("yoursAt", "", { path: short(f.path || "", 56) }); return { ...out, end: "tick", right: say("yours", { version: f.version }) }; }
      if (f.state === "own") return { ...out, end: "tick", right: w.installed };
      if (f.state === "found") return { ...out, end: "tick", right: f.version ? say(f.from === "homebrew" ? "foundBrew" : "found", { version: f.version }) : w.foundPlain };
      if (!found) return { ...out, end: "text", right: error ? "" : w.looking };
      if (failed(p.id)) {
        const system = o.words.systems[list.system] || "", sizes = { done: done(q.done || 0), mb: mb(q.total || p.size?.download || 0), disk: mb(q.need || p.size?.disk || 0), free: done(q.free ?? free() ?? 0), drive: drive(list.folder?.path || ""), system };
        if (q.reason === "blocked") { words(p.id === "typst" && list.system === "windows" ? "blockedTypst" : "blocked", "warn", sizes); return { ...out, end: "why", right: w.why }; }
        words({ damaged: "damaged", "broke-off": "brokeOff", broken: "noStart", "no-room": "noRoom", "no-checksum": "noChecksum", occupied: "occupied", offline: "offlineOne" }[q.reason] || "offlineOne", q.reason === "no-room" ? "warn" : "bad", sizes);
        return { ...out, end: "again", right: w.tryAgain };
      }
      if (need) return { ...out, end: "text", right: say("needs", { program: of(need).name }), off: true };
      if (!p.fetchable) return { ...out, end: "text", right: "" };
      if (!fits(p)) { words("noRoom", "warn", { disk: mb(p.size.disk), free: done(free()), drive: drive(list.folder.path) }); return out; }
      out.box = wanted(p);
      if (s) words(s.state === "old" ? "yoursOld" : "notIt", "warn", { version: s.version, file: (s.file || "").split(/[\\/]/).pop(), program: p.name });
      else if (f.state === "old") words("tooOld", "warn", { version: f.version });
      else if (f.state === "gone") words("movedAway", "warn", { program: p.name, path: short(f.path || "", 36) });
      else if (!out.box && o.words.programs[p.id + "Without"]) { out.says = o.words.programs[p.id + "Without"]; out.tone = "warn"; }
      return out;
    }
    function view() {
      const all = rows(), picked = selected(), busy = running(), pandoc = here("pandoc"), both = pandoc && here("typst"), some = [...queue.values()].some(q => q.state === "done"), bad = [...queue.keys()].some(failed);
      const now = { rows: all.map(p => ({ ...row(p), goal: p.goal })), folder: null, title: say("title"), lead: say("lead"), says: "", tone: "", error, asked, buttons: [], main: null };
      if (list?.folder) now.folder = { path: list.folder.path, short: short(list.folder.short || list.folder.path), free: free() === null ? "" : room(free()), bad: list.folder.writable === false ? say("cannotWrite") : "" };
      if (error) { now.says = error; now.tone = "bad"; }
      if (!list || !found) { if (error) { now.buttons = [pandoc ? "write" : "without"]; now.main = "lookAgain"; } else now.says = w.lookingAll; return now; }
      const leave = pandoc || busy ? "write" : "without", stand = text => { if (!error) now.says = text; };
      if (busy) {
        const its = [...queue.values()].filter(q => q.state !== "failed" && q.state !== "stopped"), size = q => q.total || of(q.id)?.size?.download || 0;
        now.title = say("titleReady"); now.lead = say("leadFetching"); now.main = "write";
        stand(say("progress", { done: done(its.reduce((n, q) => n + (q.state === "waiting" ? 0 : q.state === "fetching" ? q.done || 0 : size(q)), 0)), mb: mb(its.reduce((n, q) => n + size(q), 0)) }));
        return now;
      }
      if (offline()) { stand(w.offline); now.tone = "warn"; now.buttons = [leave]; if (picked.length) now.main = "tryAgain"; else now.main = null; return now; }
      if (some && pandoc) { now.title = say("titleReady"); now.lead = say(bad ? "leadPart" : both ? "leadDone" : "leadDoneSome"); }
      else if (both) { now.title = say("titleReady"); if (!picked.length) now.lead = say("leadFound"); }
      const disk = sum(picked, "disk"), full = picked.length && free() !== null && disk > free(), tight = all.some(p => found && !here(p.id) && p.fetchable && !fits(p) && !lacks(p));
      if (now.folder?.bad && picked.length) { stand(now.folder.bad); now.tone = "warn"; now.buttons = [leave]; now.main = "lookAgain"; return now; }
      if (full) { stand(say("noRoomAll", { disk: mb(disk), free: done(free()), drive: drive(list.folder.path) })); now.tone = "warn"; now.buttons = [leave]; now.main = "lookAgain"; return now; }
      if (picked.length) { stand(say("toDownload", { mb: mb(sum(picked, "download")) })); now.buttons = [leave]; now.main = "download"; return now; }
      if (tight) { now.buttons = [leave]; now.main = "lookAgain"; return now; }
      if (some && pandoc && !bad) { now.buttons = ["openFolder", "openPdf"]; now.main = "write"; return now; }
      if (!some) stand(w.nothing);
      if (pandoc) now.main = "write"; else now.buttons = ["without"];
      return now;
    }
    return {
      look, tick, stop, have, folder, view, say, words: o.words, picks: !!o.pick, framed: !!o.framed,
      download: () => get(selected().map(p => p.id)), again: id => get([id]),
      places: () => (list?.drives || []).map(d => ({ path: d.path, label: drive(d.path), free: room(d.free), here: !!d.here })),
      mayShow: () => rows().filter(p => p.path && !runs(p.id)).map(p => ({ id: p.id, name: p.name })),
      why: id => { const system = o.words.systems[list.system], edge = list.system === "windows" && here("pandoc"); return { title: say("whyTitle", { system, program: of(id).name }), text: [edge && w.whyStill && say("whyStill"), w.whyText, w.whyAsk].filter(Boolean), ok: edge ? w.whyOk : w.whyClose }; },
      close() { gone = true; }, reopen() { gone = false; return look(); },
    };
  }

  // Draws the model into the dialog and gives the function that draws it again. The focus stays where it was, and so does an open menu.
  function dialog(d, model, el, leave) {
    const box = el("div", { className: "setup" }), w = model.words.first; let pop = null, drawn = "", moved = false;
    d.classList.add("setupDialog"); d.replaceChildren(box); d.setAttribute("aria-labelledby", "setupTitle");
    const button = (key, label, run, more = {}) => { const b = el("button", { type: "button", className: "btn", textContent: label, onclick: run, ...more }); b.dataset.key = key; return b; };
    const icon = name => el("i", { className: "i i-" + name });
    const shut = () => { pop?.remove(); pop = null; };
    const act = { download: () => model.download(), tryAgain: () => model.download(), lookAgain: () => model.look(), write: () => leave("write"), without: () => leave("without"), openFolder: () => leave("folder"), openPdf: () => leave("pdf") };

    // a small list or note over the window; Esc and a click elsewhere close it and not the window
    function over(anchor, name, ...kids) {
      const again = pop?.dataset.name === name; shut(); if (again) return;
      pop = el("div", { className: "popover setupPop" + (name.startsWith("why") ? " setupWhy" : "") }, ...kids); pop.dataset.name = name; box.append(pop);
      const a = anchor.getBoundingClientRect(), r = box.getBoundingClientRect(), h = pop.offsetHeight;
      pop.style.left = Math.max(14, Math.min(a.right, r.right - 21) - r.left - pop.offsetWidth) + "px";
      pop.style.top = (a.bottom + 4 + h > r.bottom - 8 ? Math.max(8, a.top - r.top - h - 4) : a.bottom - r.top + 4) + "px";
      (pop.querySelector(".primary") || pop.querySelector("button"))?.focus();
    }
    const choice = (label, note, run, on = false) => el("button", { type: "button", className: "mi", onclick: () => { shut(); run(); } }, el("span", { className: "setupMark" }, on ? icon("check") : ""), el("span", {}, label), el("span", { className: "setupNote" }, note || ""));
    const which = e => { const list = el("div", {}, model.mayShow().map(p => choice(p.name, "", () => model.have(p.id)))); list.setAttribute("role", "menu"); over(e.currentTarget, "have", el("div", { className: "setupHead" }, w.haveWhich), list); };
    const where = e => over(e.currentTarget, "folder", ...model.places().map(p => choice(p.label, p.free, () => model.folder(p.path), p.here)), ...(model.places().length && model.picks ? [el("hr")] : []), ...(model.picks ? [choice(w.otherFolder, "", () => model.folder())] : []));
    function why(e, id) {
      const now = model.why(id);
      over(e.currentTarget, "why " + id, el("h3", {}, now.title), ...now.text.map((t, i) => el("p", { className: i ? "dim" : "" }, t)), el("div", { className: "buttons" }, ...(model.picks ? [button("whyHave", w.have, () => { shut(); model.have(id); })] : []), button("whyOk", now.ok, shut, { className: "btn primary" })));
    }
    d.onkeydown = e => {
      if (!pop) return;
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); const back = pop.dataset.name.split(" ")[0]; shut(); box.querySelector(`[data-key="${back}"]`)?.focus(); return; }
      const all = [...pop.querySelectorAll("button")], by = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (!by) return;
      e.preventDefault(); all[(all.indexOf(document.activeElement) + by + all.length) % all.length]?.focus();
    };
    d.onclick = e => { if (pop && !pop.contains(e.target) && !e.target.closest("[data-pops]")) shut(); };

    function line(r) {
      const id = "setup-" + r.id, name = el(r.box === null ? "span" : "label", { className: "setupName" }, r.name), says = el("span", { className: "setupSays " + r.tone, id: id + "-says" }, r.says), left = el("span", { className: "setupBox" }), right = el("span", { className: "setupRight" });
      if (r.box !== null) { const c = el("input", { type: "checkbox", id, checked: r.box, onchange: () => model.tick(r.id, c.checked) }); c.dataset.key = id; c.setAttribute("aria-describedby", id + "-says"); name.htmlFor = id; left.append(c); }
      if (r.end === "progress") {
        const bar = el("span", { className: "setupBar" }, el("i")); bar.setAttribute("role", "progressbar"); bar.setAttribute("aria-label", r.name);
        right.append(bar, el("span", { className: "setupDone" }), button("stop " + r.id, w.stop, () => model.stop(r.id), { className: "setupStop", title: model.say("stopWhat", { program: r.name }) })); right.classList.add("runs"); progress(right, r);
      } else if (r.end === "tick") right.append(icon("check"), " " + r.right);
      else if (r.end === "again") right.append(button("again " + r.id, r.right, () => model.again(r.id)));
      else if (r.end === "why") { const b = button("why", r.right, e => why(e, r.id)); b.dataset.pops = "1"; right.append(b); }
      else right.append(r.right);
      const out = el("div", { className: "setupRow" + (r.goal === "base" && r.id === "pandoc" ? " first" : "") + (r.off ? " off" : "") }, left, name, says, right);
      out.dataset.id = r.id; return out;
    }
    function progress(right, r) {
      const bar = right.querySelector(".setupBar"), part = Math.min(100, Math.round(r.part * 100));
      bar.firstChild.style.width = part + "%"; bar.setAttribute("aria-valuenow", String(part)); right.querySelector(".setupDone").textContent = r.right;
    }
    function draw() {
      // Between two looks at the queue mostly the numbers change: they are written into what stands there. A button that is made anew between
      // the press and the release of the mouse would miss the click.
      const now = model.view(), numbers = new Map(now.rows.filter(r => r.end === "progress").map(r => [r.id, r]));
      const like = JSON.stringify({ ...now, says: numbers.size ? "" : now.says, rows: now.rows.map(r => r.end === "progress" ? { ...r, part: 0, right: "" } : r) });
      if (like === drawn && numbers.size) {
        for (const line of box.querySelectorAll(".setupRow")) { const r = numbers.get(line.dataset.id); if (r) progress(line.querySelector(".setupRight"), r); }
        box.querySelector(".setupSum").textContent = now.says; return;
      }
      drawn = like;
      const inside = pop?.contains(document.activeElement) ? document.activeElement : null, had = box.contains(document.activeElement) ? document.activeElement.dataset.key : null, top = box.querySelector(".setupRows")?.scrollTop || 0, open = pop; let goal = null;
      const lines = now.rows.flatMap(r => { const head = r.goal !== goal && w[r.goal] ? [el("h3", {}, w[r.goal])] : []; goal = r.goal; return [...head, line(r)]; });
      const act2 = key => button(key, w[key], act[key], { disabled: now.asked }), says = el("span", { className: "setupSum " + now.tone }, now.says); says.setAttribute("role", "status");
      const have = button("have", w.have, which), change = button("folder", w.change, where); have.dataset.pops = change.dataset.pops = "1";
      const sheet = el("div", { className: "setupSheet", tabIndex: -1 },
        el("header", {}, el("img", { src: "logo.png", alt: "", width: 60, height: 60 }), el("h2", { id: "setupTitle" }, now.title), el("p", {}, now.lead)),
        el("div", { className: "setupRows" }, lines),
        ...(model.picks ? [el("div", { className: "setupLine" }, el("span"), el("span", { className: "setupSays" }, w.haveLine), have)] : []),
        el("div", { className: "setupLine" }, icon("folder"), el("span", { className: "setupSays", title: now.folder?.path || "" }, w.goesTo + " ", el("b", {}, now.folder?.short || "…"), now.folder?.free ? ", " + now.folder.free : ""), ...(model.picks || model.places().length > 1 ? [change] : [])),
        el("footer", {}, says, ...now.buttons.map(act2), ...(now.main ? [Object.assign(act2(now.main), { className: "btn setupMain" })] : [])));
      box.replaceChildren(sheet);
      if (!model.framed) {                                             // a native window has a title bar of its own
        const cross = button("close", "", () => leave("close"), { className: "setupClose", title: w.close }); cross.append(icon("close")); cross.setAttribute("aria-label", w.close);
        sheet.before(el("div", { className: "setupTop" }, el("span", {}, model.words.app), cross));
      }
      box.querySelector(".setupRows").scrollTop = top; have.disabled = !model.mayShow().length; change.disabled = !now.folder;
      if (open) { box.append(open); inside?.focus(); }
      else if (!moved) focus();
      else ([...box.querySelectorAll("[data-key]")].find(e => e.dataset.key === had && !e.disabled) || box.querySelector(".setupMain") || box.querySelector("footer .btn"))?.focus();
    }
    // Until a person moves it the focus stands on the button that is meant; while there is none, on the sheet, and never on the cross.
    function focus() { (box.querySelector(".setupMain:not(:disabled)") || box.querySelector(".setupSheet"))?.focus({ preventScroll: true }); }
    d.addEventListener("pointerdown", () => { moved = true; }); d.addEventListener("keydown", () => { moved = true; });
    return Object.assign(draw, { focus });
  }

  // The page as nothing but this window (?setup=1): the native shell shows it in a small window of its own the first time, fills it, and is told how it was left.
  // A page cannot learn where a file on the disk is: without a shell that can pick one (__colophonHost.pick) the two buttons that need it are not there.
  async function open(api, d, el) {
    const host = root.NATIVE, picks = host && root.__colophonHost?.pick; let answer = null, draw = () => {};
    root.appPicked = path => { const give = answer; answer = null; give?.(path || null); };
    const pick = (kind, program) => new Promise(give => { answer?.(null); answer = give; host.post({ type: "pick", kind, name: program?.name || "" }); });
    const [words, settings] = await Promise.all([api.words(), api.settings()]);
    const model = start({ api, words, every: +settings.downloadLookMs || 500, draw: () => draw(), pick: picks ? pick : null, framed: !!(host && root.__colophonHost?.frame) });
    const leave = how => { if (host) host.post({ type: "setup", left: how }); else location.search = ""; };
    document.body.classList.add("setup-only"); document.title = words.first.title.replace("{{app}}", words.app);
    draw = dialog(d, model, el, leave); d.oncancel = e => { e.preventDefault(); leave("close"); };
    const looks = model.look(); draw(); d.showModal(); draw.focus(); await looks; return model;
  }
  root.AppSetup = { start, dialog, short, open };
})(typeof window === "undefined" ? globalThis : window);
