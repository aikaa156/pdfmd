// The dialog owns one revision. Replacing it invalidates all outstanding renders.
"use strict";
window.readerPrint = function ({ el, viewer, store, download, current, t, close }) {
  const [title, paperLabel, layout, normal, pages, all, here, marked, numbers, mine,
    cancel, save, sheet, rangeLabel, loading, failure, system, dismiss] = ["Print", "Paper", "Layout", "Normal", "Pages", "All", "This one", "With marks", "Numbers…", "My marks", "Cancel", "Save PDF", "Sheet", "Page numbers", "Preparing…", "Cannot prepare this PDF.", "System print…", "Close"].map(word => t(word));
  const panel = el("dialog", "readerPrint"), preview = el("div", "sheetPreview"), settings = el("div", "sheetSettings");
  panel.setAttribute("aria-label", title);
  const button = (text, action) => {
    const b = el("button", "", text); b.onclick = action; return b;
  };
  const exit = () => panel.close();
  const heading = el("header", "", title), cross = button("×", exit);
  cross.setAttribute("aria-label", dismiss); heading.append(cross);
  const paper = el("select", ""), label = el("label", "", paperLabel);
  for (const size of ["A4", "Letter"]) paper.add(new Option(size, size));
  paper.value = store.get("reader.paper", "A4") === "Letter" ? "Letter" : "A4";
  label.append(paper);
  const modes = el("div", "sheetModes"), range = el("input", "sheetRange");
  range.setAttribute("aria-label", rangeLabel); range.placeholder = "1-3, 5"; range.hidden = true;
  let mode = all;
  for (const text of [all, here, marked, numbers]) {
    const b = button(text, () => {
      mode = text;
      for (const option of modes.children) option.setAttribute("aria-pressed", String(option === b));
      range.hidden = mode !== numbers;
      if (!range.hidden) range.focus();
      update();
    });
    b.setAttribute("aria-pressed", String(mode === text)); modes.append(b);
  }
  const marks = el("input", ""), toggle = el("label", "sheetToggle", mine);
  marks.type = "checkbox"; marks.checked = true; toggle.append(marks);
  const message = el("div", "sheetError"); message.setAttribute("role", "alert");
  const footer = el("footer", ""), output = button(save, () => { download(snapshot); exit(); });
  const print = button(system, () => {
    const frame = el("iframe", ""), url = URL.createObjectURL(snapshot);
    frame.hidden = true;
    frame.onload = () => frame.contentWindow.print();
    frame.src = url; panel.append(frame);
    panel.addEventListener("close", () => URL.revokeObjectURL(url), {once:true});
  });
  output.className = "sheetSave"; footer.append(button(cancel, exit), output);
  settings.append(heading, label, el("div", "", layout), el("div", "sheetNormal", normal),
    el("div", "", pages), modes, range, toggle, message, print, footer);
  panel.append(preview, settings); document.body.append(panel);
  let version = 0, timer, task, snapshot, observer;
  function clear() {
    ++version; clearTimeout(timer); observer?.disconnect(); task?.destroy(); task = snapshot = null;
    preview.replaceChildren(); output.disabled = print.disabled = true;
  }
  async function render(id) {
    const selection = mode === all ? "all" : mode === here ? String(current) : mode === marked ? "marked" :
      /^[0-9,\s-]+$/.test(range.value) ? range.value : "";
    try {
      const blob = await viewer.sheets({ paper: paper.value, marks: marks.checked, pages: selection });
      const data = await blob.arrayBuffer();
      if (id !== version) return;
      task = window.pdfjs.getDocument({ data, isEvalSupported:false, useWasm:false });
      const pdf = await task.promise;
      if (id !== version) return;
      preview.replaceChildren();
      observer = new IntersectionObserver(entries => {
        for (const entry of entries) {
          const cell = entry.target;
          cell.render?.cancel(); cell.render = null; cell.querySelector("canvas")?.remove();
          cell.visible = entry.isIntersecting;
          if (cell.visible) draw(cell).catch(error => fail(id, error));
        }
      }, {root:preview, rootMargin:"200px"});
      async function draw(cell) {
        const page = await pdf.getPage(Number(cell.dataset.page));
        if (id !== version || !cell.visible) return;
        const base = page.getViewport({scale:1});
        const viewport = page.getViewport({scale:520 / Math.max(base.width, base.height)});
        const canvas = el("canvas", "");
        canvas.width = Math.ceil(viewport.width); canvas.height = Math.ceil(viewport.height);
        const job = cell.render = page.render({ canvas, viewport, intent:"print" });
        try {
          await job.promise;
          if (id !== version || cell.render !== job) return;
          cell.prepend(canvas);
          snapshot = blob; output.disabled = print.disabled = false;
        } finally { page.cleanup(); }
      }
      for (let n = 1; n <= pdf.numPages; n++) {
        const cell = el("figure", "", sheet + " " + n);
        cell.dataset.page = n; preview.append(cell); observer.observe(cell);
      }
    } catch (error) { fail(id, error); }
  }
  function fail(id, error) {
    if (id !== version || error.name === "RenderingCancelledException") return;
    clear(); message.textContent = error.code === "pages" ?
      t(error.message.startsWith("Choose pages") ? "Choose pages from 1 to {count}." : error.message, viewer.pages.length) :
      error.code === "conflict" ? t("The file changed. Reopen it to continue.") : failure;
  }
  function update() {
    clear(); message.textContent = ""; preview.textContent = loading; preview.scrollTop = 0;
    timer = setTimeout(render, mode === numbers ? 180 : 0, version);
  }
  range.oninput = marks.onchange = update;
  paper.onchange = () => { store.set("reader.paper", paper.value); update(); };
  panel.onkeydown = e => {
    e.stopPropagation();
    if (e.key === "Enter" && !e.target.closest("button,select")) output.click();
    if ((e.ctrlKey || e.metaKey) && ["s","p"].includes(e.key.toLowerCase())) e.preventDefault();
  };
  panel.onclose = () => { clear(); panel.remove(); close(); };
  panel.showModal(); update();
};
