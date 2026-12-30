// The dialog owns one revision. Replacing it invalidates all outstanding renders.
"use strict";
window.readerPrint = function ({ el, viewer, store, download, current, t, close, original }) {
  const icons = {
    normal: '<svg viewBox="0 0 57 40" width="57" height="40" aria-hidden="true"><g transform="translate(16 2)"><rect width="25" height="34" rx="1.2" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M5 4h15" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M5 8h15" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M5 12h9" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M5 16h15" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M5 20h15" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M5 24h9" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M5 28h15" stroke="currentColor" stroke-width=".9" opacity=".45"/></g></svg>',
    two: '<svg viewBox="0 0 57 40" width="57" height="40" aria-hidden="true"><rect x="7" y="5" width="43" height="29" rx="1.5" fill="#fff" stroke="currentColor" stroke-width="1.1"/><g transform="translate(11 9)"><rect width="15" height="21" rx="1.2" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M3 4h9" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M3 8h9" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M3 12h5.3999999999999995" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M3 16h9" stroke="currentColor" stroke-width=".9" opacity=".45"/></g><g transform="translate(31 9)"><rect width="15" height="21" rx="1.2" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M3 4h9" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M3 8h9" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M3 12h5.3999999999999995" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M3 16h9" stroke="currentColor" stroke-width=".9" opacity=".45"/></g></svg>',
    four: '<svg viewBox="0 0 57 40" width="57" height="40" aria-hidden="true"><rect x="15" y="1" width="27" height="37" rx="1.5" fill="#fff" stroke="currentColor" stroke-width="1.1"/><g transform="translate(17.7 3.6)"><rect width="9.5" height="13.5" rx="1.2" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M1.9000000000000001 4h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M1.9000000000000001 8h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/></g><g transform="translate(30 3.6)"><rect width="9.5" height="13.5" rx="1.2" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M1.9000000000000001 4h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M1.9000000000000001 8h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/></g><g transform="translate(17.7 20.8)"><rect width="9.5" height="13.5" rx="1.2" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M1.9000000000000001 4h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M1.9000000000000001 8h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/></g><g transform="translate(30 20.8)"><rect width="9.5" height="13.5" rx="1.2" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M1.9000000000000001 4h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/><path d="M1.9000000000000001 8h5.7" stroke="currentColor" stroke-width=".9" opacity=".45"/></g></svg>',
    booklet: '<svg viewBox="0 0 57 40" width="57" height="40" aria-hidden="true"><path d="M28.5 8C22 3.5 14 3.500 7 5v27c7-1.500 15-1.500 21.500 3 6.500-4.500 14.500-4.500 21.500-3V5c-7-1.500-15-1.500-21.500 3zM28.500 8v27" fill="#fff" stroke="currentColor" stroke-width="1.1" stroke-linejoin="round"/><path d="M11.500 12c4-.6 8-.3 12 1.200M11.500 17c4-.6 8-.3 12 1.200M11.500 22c4-.6 8-.3 12 1.200M33.500 13.200c4-1.500 8-1.800 12-1.200M33.500 18.200c4-1.500 8-1.800 12-1.200M33.500 23.200c4-1.500 8-1.800 12-1.200" fill="none" stroke="currentColor" stroke-width=".9" opacity=".45"/></svg>',
    cut: '<svg viewBox="0 0 57 40" width="57" height="40" aria-hidden="true"><rect x="15" y="1" width="27" height="37" rx="1.5" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M15 13.300h27M15 25.600h27" stroke="currentColor" stroke-width="1" stroke-dasharray="2.200 1.800"/><path d="M19 5h12M19 8.5h18" stroke="currentColor" stroke-width=".9" opacity=".5"/><path d="M19 17.3h12M19 20.8h18" stroke="currentColor" stroke-width=".9" opacity=".5"/><path d="M19 29.6h12M19 33.1h18" stroke="currentColor" stroke-width=".9" opacity=".5"/><g fill="none" stroke="currentColor" stroke-width="1.100"><circle cx="46.500" cy="11" r="1.900"/><circle cx="46.500" cy="15.800" r="1.900"/><path d="M44.900 12l-5.400 3M44.900 14.800l-5.400-3"/></g></svg>',
    poster: '<svg viewBox="0 0 57 40" width="57" height="40" aria-hidden="true"><rect x="9" y="1" width="39" height="37" rx="1.5" fill="#fff" stroke="currentColor" stroke-width="1.1"/><path d="M28.500 1v37M9 19.500h39" stroke="currentColor" stroke-width="1" stroke-dasharray="2.200 1.800"/><path d="M15 29l5-13.500h2.500L27.500 29M17 24.500h8.500" fill="none" stroke="currentColor" stroke-width="2" opacity=".55"/><path d="M34 12h9M34 26h9" stroke="currentColor" stroke-width="1.600" opacity=".45"/></svg>'
  };
  const [title, paperLabel, pages, all, here, marked, numbers, mine, cancel, save, sheet, rangeLabel, loading, failure, system, dismiss] =
    ["Print", "Paper", "Pages", "All", "This one", "With marks", "Numbers…", "My marks", "Cancel", "Save PDF",
      "Sheet", "Page numbers", "Preparing…", "Cannot prepare this PDF.", "System print…", "Close"].map(word => t(word));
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
  let layout = "normal";
  const layouts = el("div", "sheetLayouts"), repeat = el("select", ""), repeatLabel = el("label", "", t("Copies per sheet"));
  repeatLabel.hidden = true; repeatLabel.append(repeat);
  for (const n of [2,3,4]) repeat.add(new Option(n,n));
  repeat.onchange = update;
  for (const [key, name] of Object.entries({normal:"Normal", two:"2 per sheet", four:"4 per sheet",
    booklet:"Booklet", cut:"Cut up", poster:"Poster"})) {
    const b = button(t(name), () => {
      layout = key; device?.layout(key);
      for (const option of layouts.children) option.setAttribute("aria-pressed", String(option === b));
      repeatLabel.hidden = key !== "cut";
      update();
    });
    const icon = el("span", "");
    icon.innerHTML = icons[key];
    b.prepend(icon); b.setAttribute("aria-pressed", String(key === layout)); layouts.append(b);
  }
  const total = el("span", "sheetTotal");
  function sheetCount(n) {
    const form = new Intl.PluralRules(document.documentElement.lang).select(n);
    const key = form === "one" ? "sheet" : form === "few" ? "sheets (few)" : "sheets";
    return n + " " + t(key);
  }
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
  let unready = false;        // the server cannot lay this PDF out (a password, a broken end): the system prints it as it is
  const print = button(system, () => {
    if (unready) { exit(); original(); return; }
    const frame = el("iframe", ""), url = URL.createObjectURL(snapshot);
    frame.hidden = true;
    frame.onload = () => frame.contentWindow.print();
    frame.src = url; panel.append(frame);
    panel.addEventListener("close", () => URL.revokeObjectURL(url), {once:true});
  });
  output.className = "sheetSave"; footer.append(total, button(cancel, exit), output);
  settings.append(heading, label, el("div", "", t("Layout")), layouts, repeatLabel,
    el("div", "", pages), modes, range, toggle, message, print, footer);
  panel.append(preview, settings); document.body.append(panel);
  let version = 0, timer, task, snapshot, observer;
  let documentPDF;
  const device = window.__colophonHost?.readerPrinting ? window.readerPrinter({
    panel, settings, preview, el, button, t, store, paper, label, marks, toggle, footer, output,
    total, message, exit, update, current: () => ({pdf:documentPDF}), sheetCount
  }) : null;
  if (device) print.hidden = true;
  function clear() {
    ++version; clearTimeout(timer); observer?.disconnect(); task?.destroy(); task = snapshot = null;
    preview.replaceChildren(); total.textContent = ""; output.disabled = print.disabled = true; documentPDF = null; device?.refresh();
  }
  async function render(id) {
    const selection = mode === all ? "all" : mode === here ? String(current) : mode === marked ? "marked" :
      /^[0-9,\s-]+$/.test(range.value) ? range.value : "";
    try {
      const blob = await viewer.sheets({ layout, repeat:Number(repeat.value), paper: paper.value, marks: marks.checked, pages: selection });
      const data = await blob.arrayBuffer();
      if (id !== version) return;
      task = window.pdfjs.getDocument(window.AppPdf.source(data));
      const pdf = await task.promise;
      if (id !== version) return;
      preview.replaceChildren();
      documentPDF = pdf;
      const booklet = layout === "booklet";
      preview.classList.toggle("wide", booklet || layout === "two" || (layout === "cut" && repeat.value === "2"));
      preview.classList.toggle("booklet", booklet);
      total.textContent = sheetCount(booklet ? pdf.numPages / 2 : pdf.numPages);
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
          snapshot = blob; output.disabled = print.disabled = false; device?.refresh();
        } finally { page.cleanup(); }
      }
      for (let n = 1; n <= pdf.numPages; n++) {
        const caption = booklet || device?.duplex ? Math.ceil(n/2) + ", " + t(n % 2 ? "front" : "back") : n;
        const cell = el("figure", "", sheet + " " + caption);
        cell.dataset.page = n; preview.append(cell); observer.observe(cell);
      }
    } catch (error) { fail(id, error); }
  }
  function fail(id, error) {
    if (id !== version || error.name === "RenderingCancelledException") return;
    clear();
    unready = !["pages", "conflict", "print"].includes(error.code) || error.status === 422;
    if (unready) print.hidden = print.disabled = false;
    message.textContent = unready ? failure + " " + t("The system can print it as it is.") : error.code === "pages" ?
      t(error.message.startsWith("Choose pages") ? "Choose pages from 1 to {count}." : error.message, viewer.pages.length) :
      error.code === "conflict" ? t("The file changed. Reopen it to continue.") : failure;
  }
  function update() {
    clear(); unready = false; print.hidden = !!device; message.textContent = ""; preview.textContent = loading; preview.scrollTop = 0;
    timer = setTimeout(render, mode === numbers ? 180 : 0, version);
  }
  range.oninput = marks.onchange = update;
  paper.onchange = () => { store.set("reader.paper", paper.value); update(); };
  panel.onkeydown = e => {
    e.stopPropagation();
    if (e.key === "Enter" && !device?.busy && !e.target.closest("button,select"))
      (device && !device.start.hidden ? device.start : output).click();
    if ((e.ctrlKey || e.metaKey) && ["s","p"].includes(e.key.toLowerCase())) e.preventDefault();
  };
  panel.onclose = () => { clear(); panel.remove(); close(); };
  panel.showModal(); update();
};
