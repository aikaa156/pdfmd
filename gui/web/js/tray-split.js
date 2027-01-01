// A new preview replaces the previous one. Leaving Tools keeps just one Undo.
async function trayChapters(pdf) {
  const titles = new Map();
  for (const item of await pdf.getOutline() || []) {
    try {
      const dest = typeof item.dest === "string" ? await pdf.getDestination(item.dest) : item.dest;
      if (!dest || !item.title) continue;
      const index = Number.isInteger(dest[0]) ? dest[0] : await pdf.getPageIndex(dest[0]);
      if (!titles.has(index)) titles.set(index, item.title);
    } catch { /* A broken bookmark is not a split point. */ }
  }
  return titles;
}

function splitOptions({ model, docs, tools, words, draw, button, el, save, message }) {
  const chapter = p => !p.blank && docs.get(p.file).chapters.get(p.index);
  const choices = el("div", "ptTools ptOptions");
  const close = button("", words.tools, finish);
  const chapters = button("", words.chapters, () => preview("chapters", chapter, chapters));
  const each = button("", words.each, () => preview("every", 1, each));
  const interval = el("input", ""), ranges = el("input", "");
  for (const [item, icon] of [[chapters, "☷"], [each, "↳"], [close, "‹"]]) {
    const mark = el("i", "", icon);
    mark.setAttribute("aria-hidden", "true");
    item.prepend(mark);
  }
  interval.type = "number"; interval.min = 1;
  ranges.placeholder = "1-3, 4, 5-8";
  choices.append(close, chapters, each, el("label", "", words.interval, interval), el("label", "", words.ranges, ranges));
  interval.oninput = () => preview("every", interval.valueAsNumber, interval);
  ranges.oninput = () => preview("ranges", ranges.value, ranges);
  let selection, changed = false;
  function preview(mode, value, source) {
    if (changed) model.undo();
    changed = false;
    model.clear();
    for (const id of selection) model.selected.add(id);
    const count = model.trays.length;
    for (const field of [interval, ranges]) {
      if (field !== source) field.value = "";
      field.removeAttribute("aria-invalid");
    }
    for (const b of [each, chapters]) b.setAttribute("aria-pressed", String(b === source));
    save.disabled = false;
    try {
      model.split(mode, value);
      changed = model.trays.length !== count;
      draw();
    } catch (e) {
      if (!(e instanceof RangeError)) throw e;
      source.setAttribute("aria-invalid", "true");
      draw();
      save.disabled = true;
      message(words.invalid);
    }
  }
  function finish() {
    if (!choices.isConnected) return;
    choices.replaceWith(tools);
    save.disabled = false;
    changed = false;
    tools.querySelector(".ptSplit").focus();
  }
  choices.onkeydown = e => { if (e.key === "Escape") { e.stopPropagation(); finish(); } };
  function open() {
    selection = [...model.selected];
    chapters.hidden = !model.affected().some(row => row.some((p, i) => i && chapter(p)));
    for (const field of [interval, ranges]) { field.value = ""; field.removeAttribute("aria-invalid"); }
    for (const b of [each, chapters]) b.removeAttribute("aria-pressed");
    tools.replaceWith(choices);
    close.focus();
  }
  return { open, finish };
}
