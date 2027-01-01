// SAVE FOR SHARING: what goes into a copy for other people, and the copy made and checked (POST /api/share, pdfmd's --share). `start` is what happens, without the DOM;
// `dialog` draws it. What a row says comes from the server's plan: a change asks for the plan again, one request at a time, and until its answer is there the row
// shows what was chosen, afterwards what is true.
// `whole`: a copy of one's own (Save as .mdz): everything is in until it is left out, nothing is remembered and nothing is built as a check.
//   start({ api, file, whole, draw(), saveTexts() (the words that say what could not be saved, else ""), deliver(answer), ended() })
(function (root) {
  "use strict";
  const LABELS = { pictures: "Pictures", history: "Build history", backups: "Backups", "newest-pdf": "Newest PDF", parts: "Parts of the text", comments: "Comments and hidden text" };
  const CHOICES = { all: "All", used: "Only those in use", none: "None", "as-is": "As they are", joined: "Joined into one text" };
  const HOLDS_FILES = ["pictures", "history", "backups", "newest-pdf", "parts"];
  const BESIDE = "./";                                           // the row of the files at the top of the folder, where the document is
  const many = (n, one, more = one + "s") => n.toLocaleString("en") + " " + (n === 1 ? one : more);

  function size(bytes) {
    if (!bytes) return ""; if (bytes === 1) return "1 byte";
    let n = bytes, i = 0; while (n >= 999.5 && i < 3) { n /= 1000; i++; }
    return (i && n < 9.95 ? n.toFixed(1) : Math.round(n).toString()) + " " + ["bytes", "KB", "MB", "GB"][i];
  }
  // pdfmd's words for a check that failed, in the window's
  function why(says) {
    const build = /^(isolated|baseline) build failed:? \(?\s*(.*?)\)?$/s.exec(says);
    if (build) return (build[1] === "baseline" ? "The document itself does not build: " : "") + build[2];
    const other = /^its PDF does not say the same as yours: (.*?)(?:; code that is not known .*)?$/s.exec(says);
    if (other) return `Its PDF does not say the same as yours: ${other[1]}.`;
    const lacks = /^the copy lacks what the document has: (.*?)(?:; code that is not known .*)?$/s.exec(says);
    if (lacks) return "Something is missing in it that your document has: " + lacks[1];
    const pages = /^page count differs: original (\d+), shared (\d+)/.exec(says);
    return pages ? `Its PDF has ${many(+pages[2], "page")}, yours has ${pages[1]}.` : says;
  }
  // what the person has to know of a copy before it is handed over
  function remarks(r) {
    const unseen = /code that is not known to have run for the document was not part of the check: (.*)$/s.exec(r.check?.says || "");
    const kept = r.not_kept && /not remembered: (.*?)(?:\. The file is as it was)?$/s.exec(r.not_kept);
    return [r.check?.skipped && "Whether the copy builds by itself could not be checked: that needs pypdf or pdftotext, and neither is installed.",
      unseen && `The check left out code that is not known to have run for your document: ${unseen[1]}.`,
      r.not_kept && "Your choices were not remembered. The project's settings (.pdfmd/config.yaml) stay as they were: " + (kept ? kept[1] : r.not_kept) + "."].filter(Boolean);
  }
  function describe(row) {
    const name = row.name.replace(/^(outside|package|kit):/, "");
    const label = row.name === BESIDE ? "Files beside the document" : row.kind === "folder" ? "Folder " + name.replace(/\/$/, "") : row.kind === "outside" ? name + ", from outside the folder" : row.kind === "package" ? "Your package " + name : row.kind === "kit" ? "The kit " + name : LABELS[row.kind] || name;
    let note = row.licence || "";
    if (row.kind === "newest-pdf") note = row.files[0] || "";
    if (row.kind === "kit") note = row.note || row.licence;
    if (row.kind === "package" && !note) note = "It names no licence";
    const single = ["folder", "history", "backups"].includes(row.kind);          // rows whose files can have a choice of their own
    if (single && row.choice === "in" && row.left_out?.length) note = `${row.left_out.length} of ${many(row.files.length, "file")} left out`;
    if (single && row.choice === "out" && row.left_out?.length < row.files.length) note = `${row.files.length - row.left_out.length} of ${many(row.files.length, "file")} in all the same`;
    if (row.kind === "parts" && row.left_out?.length) note = `${row.left_out.length} of ${many(row.files.length, "part")} left out`;
    if (row.kind === "pictures" && row.note) note = "As the text names them: a picture that a macro places is not found";
    const nothing = HOLDS_FILES.includes(row.kind) && !row.files.length;
    return { label, note: nothing ? "None here" : note, nothing };
  }

  function start(o) {
    let plan = null, phase = "choose", error = "", note = "", keep = false, asking = null, again = false, result = null, gone = false;
    const rows = new Map(), files = new Map();                  // what was chosen here: a row's choice; a file's own, true = in
    const isMode = row => !row.options.includes("in");
    function words() {
      const put = [], leave = [];
      for (const [name, { choice, mode }] of rows) if (mode) put.push(name + "=" + choice); else (choice === "in" ? put : leave).push(name);
      for (const [name, on] of files) (on ? put : leave).push(name);
      return { file: o.file, with: put, without: leave, ...(o.whole && { whole: true }) };
    }
    async function look() {
      do {
        again = false;
        try { const p = await o.api.sharePlan(words()); if (!again) { plan = p; error = ""; } } catch (e) { if (!again) error = e.message; }
      } while (again && !gone);
      asking = null; if (!gone) o.draw();
    }
    function ask() { if (asking) again = true; else asking = look(); note = ""; o.draw(); return asking; }

    const choiceOf = row => (asking && rows.get(row.name)?.choice) || row.choice;
    function hasFile(row, name) {
      if (row.always?.includes(name)) return true;
      if (asking && files.has(name)) return files.get(name);
      if (asking && rows.has(row.name)) return rows.get(row.name).choice === "in";
      return !row.left_out.includes(name);
    }
    function choose(row, choice) {
      if (phase !== "choose") return asking;
      rows.set(row.name, { choice, mode: isMode(row) });
      if (row.kind === "folder") for (const name of row.files) files.delete(name);          // the folder as a whole: what was said of its files before is over
      return ask();
    }
    function chooseFile(row, name, on) { if (phase !== "choose" || row.always?.includes(name)) return asking; files.set(name, on); return ask(); }

    async function save() {
      if (phase !== "choose" || asking || error || !plan) return;
      phase = "running"; note = ""; o.draw();
      const left = await o.saveTexts(); if (gone) return;
      if (left) { phase = "choose"; note = left + "."; o.draw(); return; }
      const r = await o.api.share(o.whole ? words() : { ...words(), keep });
      o.ended(); if (gone) return;
      if (r.ok && !remarks(r).length) { gone = true; o.deliver(r); return; }
      if (r.name) { phase = r.ok ? "made" : "failed"; result = r; } else { phase = "choose"; note = r.stopped ? "Stopped. No copy was made." : "No copy was made: " + (r.error?.message || "pdfmd did not say why"); }
      o.draw();
    }
    return {
      ask, choose, chooseFile, choiceOf, hasFile, save, isMode,
      stop() { if (phase !== "running") return; phase = "stopping"; o.draw(); return o.api.stopBuild(); },
      close() { if (gone) return; gone = true; if (phase === "running" || phase === "stopping") o.api.stopBuild(); },
      anyway() { if ((phase === "failed" || phase === "made") && !gone) { gone = true; o.deliver(result); } },
      setKeep(on) { keep = on; },
      view() {
        const missing = plan?.excluded_used || [];
        return { phase, plan, error, note, keep, whole: !!o.whole, says: result ? remarks(result) : [], code: o.whole ? [] : plan?.code || [], waiting: !!asking, ready: phase === "choose" && !!plan && !asking && !error, missing,
          warnings: (plan?.warnings || []).filter(w => !missing.some(f => w.startsWith(f + " is used by the build"))),
          why: result ? why(result.check?.says || result.error?.message || "") : "" };
      },
    };
  }

  // Draws the model into the dialog and gives the function that draws it again. The list keeps its place, its open folders and the focus.
  function dialog(d, model, el) {
    const opened = new Set(), box = el("div", { className: "share" }); d.replaceChildren(box);
    const button = (key, label, run, more = {}) => { const b = el("button", { type: "button", className: "btn", textContent: label, onclick: run, ...more }); b.dataset.key = key; return b; };
    const tick = (key, checked, run, label, disabled = false) => { const c = el("input", { type: "checkbox", checked, disabled, onchange: () => run(c.checked) }); c.dataset.key = key; return el("label", {}, c, el("span", {}, label)); };
    function line(row) {
      const { label, note, nothing } = describe(row), choice = model.choiceOf(row), many = ["folder", "package", "kit"].includes(row.kind) && row.files.length > 1, open = opened.has(row.name), fixed = !!row.always?.length && row.always.length === row.files.length;
      const more = many ? button("open " + row.name, "", () => { if (!opened.delete(row.name)) opened.add(row.name); draw(); }, { className: "shareMore", title: open ? "Hide its files" : "Show its files" }) : el("span");
      if (many) { more.append(el("span", { className: "i " + (open ? "i-down" : "i-right") })); more.setAttribute("aria-expanded", String(open)); more.setAttribute("aria-label", "The files of " + label); }
      let name, pick = el("span");
      if (model.isMode(row)) {
        name = el("span", { className: "shareName" }, label);
        pick = el("select", { disabled: nothing, onchange: () => model.choose(row, pick.value) }, row.options.map(v => el("option", { value: v, selected: v === choice }, CHOICES[v] || v)));
        pick.dataset.key = "row " + row.name; pick.setAttribute("aria-label", label);
      } else { name = tick("row " + row.name, fixed || choice === "in" && !nothing, on => model.choose(row, on ? "in" : "out"), label, nothing || fixed); name.className = "shareName"; }
      if (note) name.append(el("span", { className: "shareNote" }, note));
      const out = [el("div", { className: "shareRow" + (nothing ? " off" : "") }, more, name, pick, el("span", { className: "shareSize" }, size(row.size_bytes)))];
      if (many && open) out.push(el("div", { className: "shareFiles" }, row.files.map(f => {
        const plain = f.replace(/^\.\//, ""), short = row.kind === "folder" && row.name !== BESIDE ? plain.slice(plain.indexOf("/") + 1) : plain, always = !!row.always?.includes(f);
        return row.kind === "folder" ? tick("file " + f, model.hasFile(row, f), on => model.chooseFile(row, f, on), short + (row.made?.includes(f) ? " (a page of contents, made for the copy)" : always ? " (the document itself)" : ""), always) : el("div", {}, short);       // a package or kit goes in with all of its files or not at all
      })));
      return out;
    }
    const buttons = (...kids) => el("div", { className: "buttons" }, kids);
    function draw() {
      const now = model.view(), key = box.contains(document.activeElement) ? document.activeElement.dataset.key : null, top = box.querySelector(".shareRows")?.scrollTop || 0;
      const close = label => button("close", label, () => d.close()), title = now.whole ? "Save as .mdz" : "Save for Sharing";
      if (now.phase === "made") {
        box.replaceChildren(el("h2", {}, "The copy is made"), ...now.says.map(w => el("p", { role: "alert" }, w)),
          buttons(close("Cancel"), button("anyway", "Save Copy…", () => { model.anyway(); d.close(); }, { className: "btn primary" })));
      } else if (now.phase === "failed") {
        box.replaceChildren(el("h2", {}, "The copy does not build by itself"), el("p", { role: "alert" }, now.why), ...now.says.map(w => el("p", {}, w)), el("p", { className: "dim" }, "Whoever gets it can read the text, but may not get the same PDF. Something it needs may be left out, or be only on this computer."),
          buttons(button("anyway", "Save It Anyway", () => { model.anyway(); d.close(); }), Object.assign(close("Close"), { className: "btn primary" })));
      } else if (now.phase !== "choose") {
        const says = el("p", { className: "shareBusy" }, now.phase === "stopping" ? "Stopping…" : now.whole ? "Packing the folder…" : "Checking that the copy builds by itself…"); says.setAttribute("role", "status");
        box.replaceChildren(el("h2", {}, title), says, el("p", { className: "dim" }, now.whole ? "A folder that is only in the cloud is fetched first, so this can take a while." : "It is built once without your own settings and packages, so this takes as long as a build or two."),
          buttons(button("stop", "Stop", () => model.stop(), { disabled: now.phase === "stopping" })));
      } else {
        const list = el("div", { className: "shareRows" }, (now.plan?.rows || []).filter(r => !now.whole || !describe(r).nothing).flatMap(line)), said = el("div", { className: "shareSays" });
        if (now.missing.length) said.append(el("p", { className: "shareWarn" }, `The document uses ${now.missing.join(", ")}, which ${now.missing.length === 1 ? "is" : "are"} left out. The copy may not build without ${now.missing.length === 1 ? "it" : "them"}.`));
        for (const w of now.warnings) said.append(el("p", { className: "shareWarn" }, w));
        if (!now.whole && now.plan?.rows.some(r => ["package", "kit"].includes(r.kind) && r.choice === "in")) said.append(el("p", { className: "dim" }, "Whether you may pass your packages and kits on is for you to know."));
        if (now.code.length) said.append(el("p", { className: "dim" }, `It holds code (${now.code.slice(0, 3).join(", ")}${now.code.length > 3 ? ` and ${now.code.length - 3} more` : ""}). Whoever opens the copy is asked before it runs.`));
        if (now.error) { const e = el("p", { className: "shareBad" }, now.error, " ", button("again", "Try Again", () => model.ask())); e.setAttribute("role", "alert"); said.append(e); }
        if (now.note) { const e = el("p", { className: "shareBad" }, now.note); e.setAttribute("role", "alert"); said.append(e); }
        const sum = el("div", { className: "shareSum" }, el("span", {}, now.plan ? "Together, before packing" : now.error ? "" : "Looking at the project…"), el("b", {}, now.plan ? size(now.plan.total_bytes) : "")); sum.classList.toggle("dim", now.waiting);
        box.replaceChildren(el("h2", {}, title), el("p", { className: "dim" }, now.whole ? `${now.plan?.folder ? `The folder “${now.plan.folder}”` : "The whole project"} in one file. Your folder stays as it is. Take out what you do not need in it.` : (now.plan?.folder ? `A copy of the folder “${now.plan.folder}”` : "A copy of the whole project") + " in one file, for other people. Choose what goes in."), list, sum, said,
          ...(now.whole ? [] : [tick("keep", now.keep, on => model.setKeep(on), "Remember these choices for this project")]),
          buttons(close("Cancel"), button("go", "Save Copy…", () => model.save(), { className: "btn primary", disabled: !now.ready })));
        list.scrollTop = top;
      }
      const back = key && [...box.querySelectorAll("[data-key]")].find(e => e.dataset.key === key && !e.disabled) || (box.contains(document.activeElement) ? null : box.querySelector(".btn.primary:not(:disabled)") || box.querySelector(".buttons .btn"));
      back?.focus();
    }
    return draw;
  }
  root.AppShare = { start, dialog, size, why, describe };
})(typeof window === "undefined" ? globalThis : window);
