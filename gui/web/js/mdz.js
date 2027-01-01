// An opened .mdz (pdfmd --serve FILE.mdz): the line over the window, and when the archive is written. It draws nothing itself: app.js shows `bar()`.
//   start({ state (project().mdz), api, ask(title, body, [[word, label]]), toast(text), draw(), allowed("editing" | "code" | "first"), saveTexts() (true: every
//   open text is in the folder), files(list, means) (the body of the question about code and LaTeX) })
// Two permissions, asked for apart: to edit, and to use the code and the LaTeX that came in the file (one question for both). The server keeps both; this only asks. A text that is saved by itself
// goes into the working folder; the .mdz is written by Save and by closing alone.
window.AppMdz = { start(o) {
  "use strict";
  let now = o.state, note = null, without = false, saving = null, written = 0, orders = 0, looked = !now.recovered, outsideSeen = false;
  const KEEP = [["keep", "Keep Them"], ["remove", "Leave Them Out"], ["regular", "Make Text Files of Them"]];
  const ANSWERS = [["without", "Leave It Out"], ["once", "Allow While Open"], ["always", "Always Allow for This File"]];
  const held = () => now.code.state === "held", dirty = () => now.changed === "text" || now.gone && !now.protected;
  function take(state) { now = state; if (!now.outside) outsideSeen = false; o.draw(); }
  // What changes the archive's state at the server. A question that was under way meanwhile may bring the state from before, also after this answer.
  async function order(call) { orders++; try { return await call; } finally { orders++; } }
  const sorry = e => (e.status ? e.message.replace(/\.$/, "") : `${now.file} was not saved: pdfmd's server does not answer`);

  // what a yes lets in: pdfmd_mdz/trust.py says the same at the terminal
  function means(files) {
    const latex = files.some(f => f.kind === "latex"), code = files.some(f => f.kind !== "latex");
    return [code && "Code can do whatever you can do on this computer.", latex && "LaTeX can read any of your files and put it into the result. Until you allow it, the document shows where it was left out."].filter(Boolean).join(" ");
  }
  const what = files => files.every(f => f.kind === "latex") ? "LaTeX" : files.some(f => f.kind === "latex") ? "Code and LaTeX" : "Code";
  // names of files for a sentence, those of a kit that came along counted together
  function inShort(paths) {
    const kits = new Map(), plain = paths.filter(p => { const kit = /^pdfmd\/kits\/([^/]+)\//.exec(p)?.[1]; if (kit) kits.set(kit, (kits.get(kit) || 0) + 1); return !kit; });
    const all = [...plain, ...[...kits].map(([kit, n]) => `${n} ${n === 1 ? "file" : "files"} of the kit ${kit}`)].join(", ") + ".";
    return kits.size ? all + " Without it tables and other parts may look different." : all;
  }
  function bar() {
    const file = now.file, seen = run => () => { run(); o.draw(); };
    if (note?.failed) return { kind: "failed", says: note.failed + ".", buttons: [["Try Again", save]] };
    if (note?.copy) return { kind: "copy", says: `Another program had changed ${note.of}, so it was left alone. Your version is beside it as ${note.copy}, and this window goes on with that one.`, buttons: [["Got It", seen(() => { note = null; })]] };
    if (now.protected) return { kind: "protected", says: (now.why === "not-saved-here" ? `${file} was not saved in pdfmd on this computer` : `${file} came from the internet`) + ", so it is open to read only.", buttons: [["Enable Editing", edit]] };
    if (now.gone) return { kind: "gone", says: `${file} is not on the disk any more: it was moved, renamed or deleted.`, buttons: [["Write It Again", save]] };
    if (!looked && dirty()) return { kind: "recovered", says: `Your changes from last time are here. They are not in ${file} yet.`, buttons: [["Save Now", save], ["Got It", seen(() => { looked = true; })]] };
    if (now.outside && !outsideSeen) return { kind: "outside", says: `Another program changed ${file} since you opened it. Save puts your version beside it, as a second file.`, buttons: [["Got It", seen(() => { outsideSeen = true; })]] };
    if (held()) return { kind: "code", says: `${what(now.code.files)} that came in ${file} is left out: ${inShort([...new Set(now.code.files.map(f => f.path))])}`, buttons: [["Decide…", decide]] };
    return null;
  }
  async function edit() {
    try { take(await order(o.api.allowMdz({ editing: true }))); o.allowed("editing"); } catch (e) { o.toast(e.message); }
  }
  async function decide() {
    const shown = now.code.shown, said = await o.ask(`Allow the ${what(now.code.files).replace(/^C/, "c")} that came in ${now.file}?`, o.files(now.code.files, means(now.code.files)), ANSWERS);
    if (said === "without") without = true;
    else if (said) try { take(await order(o.api.allowMdz({ code: said, shown }))); o.allowed("code"); } catch (e) {
      o.toast(e.message);
      if (e.code !== "code_changed") return "";
      await refresh(); return now.code.shown !== shown && held() ? decide() : "";
    }
    return said;
  }
  // true (and said so): nothing may be changed
  function refuse() { if (now.protected) o.toast(`${now.file} is open to read only: choose Enable Editing first`); return now.protected; }

  function save() {
    if (refuse()) return Promise.resolve(false);
    return saving = saving || write().finally(() => { saving = null; });          // a second press while it is written means the same save
  }
  async function write() {
    if (!await o.saveTexts()) return false;
    await refresh();
    if (!now.changed && !now.gone && !note?.failed) { o.toast(now.outside ? "There is nothing to save" : "Saved " + now.file); return true; }
    for (let links, main; ;) {
      const turn = written;
      try {
        const r = await order(o.api.saveMdz(links, main));
        note = r.conflict ? { copy: r.saved, of: r.conflict } : null; looked = true;
        take(turn === written ? r : { ...r, changed: "text" });
        if (main) o.allowed("first");
        const again = r.repacked || [], few = again.slice(0, 3).join(", ") + (again.length > 3 ? ` and ${again.length - 3} more` : "");
        if (!r.conflict) o.toast("Saved " + r.saved + (again.length ? `, and repaired how it packed ${few}: not every program could have opened it` : ""));
        return true;
      } catch (e) {
        if (e.code === "first" && !main) { if (main = await which(e)) continue; return false; }
        if (e.code !== "links" || links) { note = { failed: sorry(e) }; o.draw(); return false; }
        links = await o.ask(`${now.file} holds links to other files`, `Not every program follows them, and some refuse such a file: ${e.answer.links.join(", ")}. A text file made of a link holds only the path it leads to.`, KEEP);
        if (!links) return false;
      }
    }
  }
  // No file would be the first: none was named, or the one that was is gone. The person says which, and that goes into the file.
  async function which(e) {
    const pick = document.createElement("select"); pick.replaceChildren(...e.answer.candidates.map(f => Object.assign(document.createElement("option"), { value: f, textContent: f })));
    pick.setAttribute("aria-label", "The file that opens first");
    return await o.ask("Which file opens first?", [e.message.replace(/\.$/, "") + ". Other programs need to know it too. ", pick], [["save", "Save"]]) ? pick.value : "";
  }
  // What the server says of the archive now. An answer that was under way while a text was written says nothing about that text, nor one from before a save.
  async function refresh() {
    const turn = written, before = orders; let state;
    try { state = await o.api.mdz(); } catch { return; }
    if (turn === written && before === orders && JSON.stringify(state) !== JSON.stringify(now)) take(state);
  }
  return {
    bar, save, refresh, refuse, dirty, decide,
    file: () => now.file, readOnly: () => now.protected,
    mayBuild: async () => !refuse() && (!held() || without || !!await decide()),
    touched() { written++; if (now.changed !== "text") take({ ...now, changed: "text" }); },
    close: discard => o.api.closeMdz(discard),
  };
} };
