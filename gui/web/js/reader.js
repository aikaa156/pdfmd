// Direct file launch. No project, tab restoration or build commands.
window.openReader = async function (path) {
  "use strict";
  const api = window.api, store = api.store;
  const icons = {
    "save": "M3.5 3.5h13L21 8v12.5H3.5zM7 3.5V10h9V3.5M7.5 20.5V14h9v6.5",
    "saveas": "M9 20H3V3h13l4 4v3M7 3v7h8V3M11 21.5l1-3.8 7-7a1.2 1.2 0 0 1 1.8 0l1 1a1.2 1.2 0 0 1 0 1.8l-7 7z",
    "print": "M6 8V3h12v5M6 17H3V9a1 1 0 0 1 1-1h16a1 1 0 0 1 1 1v8h-3M6 14h12v7H6zM17 11h1",
    "expand": "M3 10V3h7M14 3h7v7M21 14v7h-7M10 21H3v-7",
    "find": "M17 10A7 7 0 1 0 3 10a7 7 0 1 0 14 0zM15 15l6 6",
    "contents": "M4 5h16v14H4z M10 5v14 M6.5 8h1 M6.5 11h1 M6.5 14h1",
    "redo": "M16 4l5 5-5 5M21 9H10a5.5 5.5 0 0 0 0 11h4",
    "gear": "M9.8 3.7 10.4 2h3.2l.6 1.7 2 .9 1.8-.8 2.2 2.3-.8 1.8.9 1.9 1.7.6v3.2l-1.7.6-.9 2 .8 1.8-2.2 2.2-1.8-.8-2 .9-.6 1.7h-3.2l-.6-1.7-2-.9-1.8.8L3.8 18l.8-1.8-.9-2-1.7-.6v-3.2l1.7-.6.9-2-.8-1.8L6 3.8l1.8.8zM15.5 12a3.5 3.5 0 1 0-7 0 3.5 3.5 0 1 0 7 0",
    "fit": "M3 5h18v14H3z M6 12h12M8.8 9.3 6 12l2.8 2.7M15.2 9.3 18 12l-2.8 2.7",
    "down": "M5.5 9 12 15.5 18.5 9",
    "rot": "M17.5 6A8.25 8.25 0 1 0 20 14M18 2v5h-5M8.5 9h6.5v8H8.5z",
    "layout": "M2 4.5h8.5v15H2zM13.5 4.5H22v15h-8.5z",
    "close": "M5.5 5.5 18.5 18.5M18.5 5.5 5.5 18.5",
    "one": "M6 3h12v18H6z",
    "page": "M5 2h10l4 4v16H5zM14 2v5h5"
};
  const el = (tag, cls, text = "") => Object.assign(document.createElement(tag), { className: cls, textContent: text });
  const button = (label, name, run) => {
    const b = el("button", "readerButton");
    b.title = label; b.setAttribute("aria-label", label);
    b.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="' + icons[name] + '"/></svg>';
    b.onclick = run; return b;
  };
  const body = document.body, side = el("div", "readerSide"), status = el("span", "readerStatus");
  body.className = "reader"; body.replaceChildren();
  const title = el("div", "readerTitle", path), surface = el("div", "readerSurface");
  if (!window.NATIVE) body.append(title);
  const send = (command, extra = {}) => window.NATIVE?.post({type: "command", command, ...extra});
  const tabs = el("div", "readerTabs"), preferences = el("div", "readerLayout");
  preferences.hidden = true;
  const useTabs = el("input", ""); useTabs.type = "checkbox"; useTabs.id = "readerTabs";
  useTabs.onchange = () => send("preference", { tabs: useTabs.checked });
  const check = el("label", "", "Open PDFs in tabs"); check.append(useTabs);
  if (window.__colophonHost) { body.append(tabs); preferences.append(check); }
  let tabState;
  window.readerTabs = state => {
    tabState = state; useTabs.checked = state.preferTabs;
    tabs.replaceChildren();
    state.tabs.forEach((item, index) => {
      const tab = el("button", "readerTab", item.name + (item.dirty ? " *" : ""));
      tab.setAttribute("aria-pressed", String(index === state.active));
      tab.onclick = () => send("switch", {index}); tab.title = item.name;
      tabs.append(tab);
    });
    const add = el("button", "readerButton", "+"); add.title = "Open PDF in a new tab";
    add.onclick = () => send("add"); tabs.append(add);
    if (state.tabs.length > 1) tabs.append(button("Move tab to a new window", "expand", () => send("detach")));
    tabs.append(button("Close current tab", "close", () => send("closeWindow")));
  };
  document.addEventListener("keydown", e => {
    if (!tabState || !e.ctrlKey) return;
    if (e.key === "Tab") {
      e.preventDefault(); const n = tabState.tabs.length;
      send("switch", {index:(tabState.active + (e.shiftKey ? n-1 : 1)) % n});
    }
    if (e.key.toLowerCase() === "w") { e.preventDefault(); send("closeWindow"); }
  });
  body.append(surface); document.title = path + " — Colophon";
  const defaults = { pdfPenColors: "#1769da", pdfHighlightColors: "#ffdc38", pdfPenWidth: 2,
    pdfTextColors: "#212832", pdfTextOpacity: 100, pdfTextFont: "Arial", pdfTextSize: 14, pdfHighlightWidth: 12, pdfEraserSize: 16, pdfPenOpacity: 100, pdfHighlightOpacity: 40,
    autosaveDelayMs: 0, autosaveRetryMs: 0 };
  const setting = k => store.get("reader." + k, defaults[k]);
  const put = (k, value) => store.set("reader." + k, value);
  const url = await api.rawUrl(path);
  const download = blob => {
    const a = el("a", ""), local = blob instanceof Blob ? URL.createObjectURL(blob) : null;
    a.href = local || url; a.download = path.replace(/\.pdf$/i, "-copy.pdf"); a.click();
    if (local) setTimeout(() => URL.revokeObjectURL(local), 60000);
  };
  const colour = tool => setting(tool === "pen" ? "pdfPenColors" : "pdfHighlightColors");
  const viewer = AppPdf.open({ path, api, store, setting, colour, reader: true, download, editText, changed: report,
    toast: text => status.textContent = text, reopen: () => location.reload(), plain: () => location.assign(url),
    bytes: async () => {
      const r = await fetch(url, { cache: "no-store" });
      if (!r.ok) throw new Error("Cannot read this PDF (" + r.status + ")");
      return new Uint8Array(await r.arrayBuffer());
    }
  });
  const box = viewer.box, bar = box.querySelector(".pdfBar"), bodyArea = box.querySelector(".pdfBody");
  const undo = bar.querySelector('button[title="Undo the last mark"]');
  const redo = button("Redo", "redo", viewer.redo), save = button("Save", "save", viewer.save);
  const showSide = button("Contents", "contents", () => {
    side.hidden = !side.hidden; showSide.setAttribute("aria-pressed", String(!side.hidden));
  });
  side.hidden = true; bodyArea.before(side); const pages = el("div", "readerPages");
  side.before(pages); pages.append(side, bodyArea);
  bar.prepend(showSide); undo.after(redo);
  const params = el("div", "readerParams");
  bar.querySelector(".swatches").remove();
  box.append(params); params.hidden = true;
  const tools = bar.querySelector(".seg");
  const arrow = button("Tool options", "down", () => { params.hidden = !params.hidden; });
  arrow.hidden = true; tools.after(arrow);
  document.addEventListener("pointerdown", e => {
    if (!params.contains(e.target) && !tools.contains(e.target) && !arrow.contains(e.target)) params.hidden = true;
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") { params.hidden = true; if (viewer.tool === "select") arrow.hidden = true; }
  });
  const zoom = bar.querySelector(".zooms");
  zoom.append(zoom.querySelector(".pageNo"));
  const menu = el("div", "readerLayout");
  menu.hidden = true; box.append(menu);
  function choice(label, key, options) {
    const select = el("select", ""), line = el("label", "", label);
    select.setAttribute("aria-label", label);
    for (const [value, name] of options) select.add(new Option(name, value));
    select.value = store.get("reader." + key, options[0][0]);
    select.onchange = () => { put(key, select.value); arrange(); };
    line.append(select); menu.append(line); return select;
  }
  const flow = choice("Scrolling", "flow", [["vertical","Vertical"],["horizontal","Horizontal"],["paged","Page by page"]]);
  const spread = choice("Pages per view", "spread", [["1","One"],["2","Two"],["cover","Two with cover"]]);
  const fit = choice("Page fitting", "fit", [["auto","Automatic"],["width","Fit width"],["page","Whole page"],["actual","Actual size"]]);
  function arrange(rotate = 0, restore = false) {
    viewer.layout({ flow: flow.value, columns: spread.value === "1" ? 1 : 2,
      cover: spread.value === "cover", fit: fit.value, rotate, restore });
  }
  const layout = button("Page layout", "layout", () => { menu.hidden = !menu.hidden; });
  const rotate = button("Rotate clockwise", "rot", e => arrange(e.shiftKey ? -90 : 90));
  zoom.append(rotate, layout);
  document.addEventListener("pointerdown", e => {
    if (!menu.contains(e.target) && !layout.contains(e.target)) menu.hidden = true;
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") menu.hidden = true;
    if (e.target.closest("input,textarea,select") || e.ctrlKey || e.metaKey) return;
    if (["PageDown","PageUp"].includes(e.key) || (flow.value !== "vertical" && ["ArrowRight","ArrowLeft"].includes(e.key))) {
      e.preventDefault(); viewer.advance(["PageDown","ArrowRight"].includes(e.key) ? 1 : -1);
    }
  });
  const end = el("div", "readerActions");
  let printUrl;
  const print = () => viewer.copy(blob => {
    if (printUrl) URL.revokeObjectURL(printUrl);
    printUrl = blob ? URL.createObjectURL(blob) : null;
    document.querySelector("#readerPrint")?.remove();
    const frame = el("iframe", ""); frame.id = "readerPrint"; frame.hidden = true;
    frame.onload = () => frame.contentWindow.print();
    frame.src = printUrl || url + "&v=" + Date.now(); body.append(frame);
  });
  const full = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
  end.append(status, button("Find", "find", () => viewer.find()), button("Print", "print", print),
    save, button("Save a copy", "saveas", viewer.copy),
    button("Full screen", "expand", full));
  const auto = el("label", "", "Automatically save marks"), autosave = el("input", "");
  autosave.type = "checkbox"; autosave.checked = setting("autosaveDelayMs") > 0;
  autosave.onchange = () => put("autosaveDelayMs", autosave.checked ? 1500 : 0);
  auto.append(autosave); preferences.append(auto);
  const settings = button("Reader settings", "gear", () => { preferences.hidden = !preferences.hidden; });
  document.addEventListener("pointerdown", e => {
    if (!preferences.contains(e.target) && !settings.contains(e.target)) preferences.hidden = true;
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") preferences.hidden = true; });
  end.append(settings); preferences.classList.add("readerSettings");
  box.append(preferences); bar.append(end); surface.append(box);
  function report() {
    const dirty = viewer.dirty();
    save.disabled = !dirty; redo.disabled = !viewer.canRedo();
    status.textContent = dirty ? "Unsaved" : "";
    window.NATIVE?.post({ type: "state", project: "", main: null, cur: path, tabs: 1, dirty, building: false, checked: [] });
  }
  window.appDirty = viewer.dirty;
  window.appSettle = async () => viewer.dirty();
  window.appSave = window.appSaveAll = async () => ({ saved: await viewer.save(), dirty: viewer.dirty() });
  window.addEventListener("beforeunload", e => { if (!window.NATIVE && viewer.dirty()) e.preventDefault(); });
  const commands = { "edit.findNext": () => viewer.next(1), "edit.findPrevious": () => viewer.next(-1),
    "edit.find": () => viewer.find(), "file.save": viewer.save, "file.print": print, "edit.undo": viewer.undo, "edit.redo": viewer.redo };
  window.appCommand = id => { if (!commands[id]) return false; commands[id](); return true; };
  document.addEventListener("keydown", e => {
    if (e.key === "F11") { e.preventDefault(); full(); return; }
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const key = e.key.toLowerCase();
    if (e.target.closest("input, textarea") && ["z", "y"].includes(key)) return;
    const run = { f: commands["edit.find"], s: e.shiftKey ? viewer.copy : viewer.save, p: print, z: e.shiftKey ? viewer.redo : viewer.undo,
      y: viewer.redo, g: viewer.askPage, "0": () => viewer.zoom(0), "+": () => viewer.zoom(1),
      "=": () => viewer.zoom(1), "-": () => viewer.zoom(-1) }[key];
    if (run) { e.preventDefault(); run(); }
  });
  function editText(page, at, old, apply) {
    const dialog = el("dialog", "textEditor"), input = el("textarea", ""), row = el("div", "readerActions");
    input.setAttribute("aria-label", "Annotation text"); input.maxLength = 4000;
    const font = setting("pdfTextFont"), size = setting("pdfTextSize");
    const color = setting("pdfTextColors"), opacity = setting("pdfTextOpacity") / 100;
    input.style.font = size + 'pt "' + font + '"'; input.style.color = color; input.value = old?.text || "";
    const cancel = el("button", "btn", "Cancel"), ok = el("button", "btn primary", "Apply text");
    cancel.onclick = () => dialog.close();
    const error = el("span", "");
    ok.onclick = () => {
      const text = input.value;
      if (!text.trim()) return;
      const lines = text.split("\n"), canvas = el("canvas", ""), ctx = canvas.getContext("2d");
      const face = size * 4 + 'px "' + font + '"', line = Math.ceil(size * 5.4);
      ctx.font = face;
      const w = Math.ceil(Math.max(...lines.map(l => ctx.measureText(l).width))) + 12, h = lines.length * line + 8;
      if (w > 8192 || h > 8192 || w * h > 16000000) { error.textContent = "Use a smaller box or add line breaks."; return; }
      canvas.width = w; canvas.height = h; ctx.font = face; ctx.fillStyle = color;
      lines.forEach((l, i) => ctx.fillText(l, 5, 4 + size * 4 + i * line));
      const pixels = ctx.getImageData(0, 0, w, h).data, stride = Math.ceil(w / 8);
      const bits = new Uint8Array(stride * h).fill(255);
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++)
        if (pixels[4 * (y * w + x) + 3] >= 100) bits[y * stride + (x >> 3)] &= ~(128 >> (x % 8));
      let binary = "";
      for (let i = 0; i < bits.length; i += 32768) binary += String.fromCharCode(...bits.subarray(i, i + 32768));
      const x = old?.quads[0][0] ?? at[0], y = old?.quads[0][3] ?? at[1];
      apply({ page, kind: "text", quads: [[x, y-h/4, x+w/4, y]], color, opacity, size, font, text,
        pixels: [w,h], image: canvas.toDataURL(), mask: btoa(binary) });
      dialog.close();
    };
    row.append(error, cancel, ok); dialog.append(input, row); body.append(dialog);
    dialog.onclose = () => dialog.remove(); dialog.showModal(); input.focus();
  }
  function controls(tool) {
    params.replaceChildren();
    arrow.hidden = params.hidden = tool === "select";
    if (tool === "select") return;
    const kind = tool === "text" ? "Text" : tool === "pen" ? "Pen" : tool === "highlight" ? "Highlighter" : "Eraser";
    const prefix = "pdf" + (tool === "highlight" ? "Highlight" : kind);
    const head = el("div", "readerHeading", kind);
    head.append(button("Close options", "close", () => params.hidden = true)); params.append(head);
    const tint = () => { arrow.style.borderBottom = tool === "eraser" ? "" : "3px solid " + setting(prefix + "Colors"); };
    tint();
    function add(label, key, type, min, max) {
      const input = el("input", ""); input.type = type; input.title = kind + " " + label;
      input.setAttribute("aria-label", input.title);
      if (type === "range") { input.min = min; input.max = max; }
      input.value = setting(key); const val = el("span", "readerValue");
      const update = () => { val.textContent = input.value + (label === "opacity" ? "%" : " pt"); };
      input.oninput = () => { put(key, type === "color" ? input.value : +input.value); update(); tint(); };
      const row = el("label", "", label[0].toUpperCase() + label.slice(1));
      row.append(input); params.append(row);
      if (type !== "color") { update(); row.append(val); }
      else {
        for (const c of ["#ffd749", "#92e69b", "#2684ee", "#ff99ba", "#252731"]) {
          const swatch = el("button", "readerTint"); swatch.title = c; swatch.style.background = c;
          swatch.onclick = () => { input.value = c; input.oninput(); };
          row.insertBefore(swatch, input);
        }
      }
    }
    if (tool !== "eraser") { add("colour", prefix + "Colors", "color"); add("opacity", prefix + "Opacity", "range", 1, 100); }
    if (tool === "text") {
      const fonts = el("select", ""); fonts.setAttribute("aria-label", "Font family");
      for (const family of new Set([setting("pdfTextFont"), "Arial", "Georgia", "Times New Roman", "Verdana",
        "Courier New", "Segoe UI", "Noto Sans", "DejaVu Sans"])) fonts.add(new Option(family, family));
      fonts.onchange = () => put("pdfTextFont", fonts.value);
      const size = el("input", ""); size.type = "number"; size.min = 6; size.max = 144; size.value = setting("pdfTextSize");
      size.setAttribute("aria-label", "Font size");
      size.onchange = () => { size.value = Math.max(6, Math.min(144, Number(size.value))); put("pdfTextSize", +size.value); };
      const fontRow = el("label", "", "Font");
      fontRow.append(fonts, size);
      const other = el("input", "");
      other.type = "text"; other.maxLength = 128; other.placeholder = "Other installed font";
      other.setAttribute("aria-label", other.placeholder);
      other.onchange = () => {
        const name = other.value.trim().replace(/["\\]/g, "");
        if (name) {
          if (![...fonts.options].some(o => o.value === name)) fonts.add(new Option(name, name));
          fonts.value = name; fonts.onchange();
        }
        other.value = "";
      };
      params.append(fontRow, other); return;
    }
    add("width", prefix + (tool === "eraser" ? "Size" : "Width"), "range", 1, 60);
  }
  bar.querySelector('[title="Text box"]').textContent = "T";
  bar.querySelector(".seg").addEventListener("click", () => controls(viewer.tool));
  report(); window.NATIVE?.post({ type: "ready", live: true });
  await viewer.ready; arrange(0, true);
  const heading = el("div", "readerHeading");
  const outlineTree = el("div", ""), previews = el("div", "");
  const bookmarks = el("button", "", "Bookmarks"), thumbs = el("button", "", "Pages");
  function panel(showPages) {
    outlineTree.hidden = showPages; previews.hidden = !showPages;
    bookmarks.setAttribute("aria-pressed", String(!showPages));
    thumbs.setAttribute("aria-pressed", String(showPages));
  }
  heading.append(bookmarks, thumbs);
  bookmarks.onclick = () => panel(false); thumbs.onclick = () => panel(true);
  heading.append(button("Close contents", "close", () => showSide.click())); side.append(heading);
  function outline(items, parent) {
    for (const item of items) {
      const b = el("button", "bookmark", item.title); parent.append(b);
      b.onclick = () => { if (item.dest) viewer.go(item.dest); };
      if (item.items?.length) { const sub = el("div", "readerSub"); parent.append(sub); outline(item.items, sub); }
    }
  }
  const entries = await viewer.outline()?.catch(() => null);
  if (entries?.length) outline(entries, outlineTree);
  else outlineTree.append(el("p", "", "This PDF has no bookmarks."));
  panel(!entries?.length); side.append(outlineTree, previews);
  const visible = new IntersectionObserver(items => {
    for (const item of items) {
      const b = item.target, n = Number(b.dataset.index);
      if (item.isIntersecting) {
        if (!b.querySelector("canvas")) viewer.thumbnail(n, b);
      } else b.querySelector("canvas")?.remove();
    }
  }, { root: side, rootMargin: "220px" });
  viewer.pages.forEach((p, i) => {
    const b = el("button", "readerThumb", String(i + 1));
    b.dataset.index = i; b.onclick = () => viewer.go([i, { name: "Fit" }]);
    previews.append(b); visible.observe(b);
  });
};
