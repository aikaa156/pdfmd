// Direct file launch. No project, tab restoration or build commands.
window.openReader = async function (path) {
  "use strict";
  const api = window.api, store = api.store;
  // The reader's 16 px glyphs. Only the marker stripe and pen tip are tinted.
  const icons = {
    full: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M2.500 5.750V2.500h3.250M10.250 2.500h3.250v3.250M13.500 10.250v3.250h-3.250M5.750 13.500H2.500v-3.250"/></svg>',
    two: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="5.250" height="10" rx="1"/><rect x="8.750" y="3" width="5.250" height="10" rx="1"/></svg>',
    rotate: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M12.750 5.500A5.500 5.500 0 1 0 13.500 8M13 2.500v3.250H9.750"/></svg>',
    globe: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="8" r="5.750"/><path d="M2.250 8h11.500M8 2.250c4 3.500 4 8 0 11.500M8 2.250c-4 3.500-4 8 0 11.500"/></svg>',
    sidebar: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><rect x="1.75" y="2.75" width="12.5" height="10.5" rx="2"/><path d="M6 2.75v10.5"/></svg>',
    cursor: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M4 2.5l8.5 5-3.8 1L6.7 12z"/></svg>',
    highlighter: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M9.5 2.75l3.75 3.75-5.5 5.5H5v-2.75zM7.25 5l3.75 3.75"/><path d="M2.5 14.2h11" stroke="var(--highlight)" stroke-width="2.6"/></svg>',
    pen: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.25L2.5 13.5 5.75 13z" fill="var(--pen)" stroke="var(--pen)"/><path d="M10.75 2.5l2.75 2.75L5.75 13 2.5 13.5 3 10.25zM9 4.25L11.75 7"/></svg>',
    text: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M3.25 5V3h9.5v2M8 3v10M6.25 13h3.5"/></svg>',
    eraser: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M8.75 2.75l4.5 4.5-5.5 5.5H5.5l-2.75-2.75zM5.75 5.75l4.5 4.5M7.75 12.75h5.5"/></svg>',
    undo: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3L3 6l3 3M3 6h6.25a3.5 3.5 0 010 7H6"/></svg>',
    redo: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3l3 3-3 3M13 6H6.75a3.5 3.5 0 000 7H10"/></svg>',
    plus: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8h9M8 3.5v9"/></svg>',
    minus: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8h9"/></svg>',
    search: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><circle cx="7" cy="7" r="4.25"/><path d="M10.2 10.2L14 14"/></svg>',
    print: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 5.75v-3.5h7v3.5M4.5 11.25H3.25a1.5 1.5 0 01-1.5-1.5v-2.5a1.5 1.5 0 011.5-1.5h9.5a1.5 1.5 0 011.5 1.5v2.5a1.5 1.5 0 01-1.5 1.5H11.5M4.5 9.5h7v4.25h-7z"/></svg>',
    save: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M3.75 2.25h7.1l2.9 2.9v7.1a1.5 1.5 0 01-1.5 1.5h-8.5a1.5 1.5 0 01-1.5-1.5v-8.5a1.5 1.5 0 011.5-1.5zM5 2.25V5.5h5V2.25M4.75 13.75V9h6.5v4.75"/></svg>',
    down: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 6.5L8 10l3.5-3.5"/></svg>',
    more: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 8h.01M8 8h.01M12.5 8h.01" stroke-width="2"/></svg>',
    close: '<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/></svg>'
  };
  const languageState = readerLanguage(store);
  const { t, bind, locale } = languageState;
  const el = (tag, cls, text = "") => Object.assign(document.createElement(tag), { className: cls, textContent: text });
  const labelEl = (tag, cls, key) => {
    const node = el(tag, cls);
    node.append(document.createTextNode(""));
    bind(node.firstChild, key);
    return node;
  };
  const button = (label, name, run) => {
    const b = el("button", "readerButton");
    b.dataset.control = name; bind(b, label, "title"); bind(b, label, "aria-label");
    b.innerHTML = icons[name] || "";
    b.onclick = run; return b;
  };
  const body = document.body, side = el("div", "readerSide"), status = el("span", "readerStatus");
  body.className = "reader"; body.replaceChildren();
  const surface = el("div", "readerSurface");
  const send = (command, extra = {}) => window.NATIVE?.post({type: "command", command, ...extra});
  const tabs = el("div", "readerTabs"), preferences = el("div", "readerLayout");
  preferences.hidden = true;
  const useTabs = el("input", ""); useTabs.type = "checkbox"; useTabs.id = "readerTabs";
  useTabs.onchange = () => send("preference", { tabs: useTabs.checked });
  const check = labelEl("label", "", "Open PDFs in tabs"); check.append(useTabs);
  const native = !!window.__colophonHost;
  const detach = labelEl("button", "", "Move tab to a new window");
  detach.dataset.control = "detach"; bind(detach, "Move tab to a new window", "title");
  detach.onclick = () => { preferences.hidden = true; send("detach"); };
  if (native) {
    preferences.append(check);
    tabs.id = "topbar";
    window.appFrame = frame => tabs.style.paddingRight = frame.right + "px";
    window.appFrame(window.__colophonFrame || {right: 138});
    body.classList.add("framed");
    tabs.onmousedown = e => {
      if (e.button || e.target.closest("button")) return;
      e.preventDefault(); window.NATIVE.post({type:"bar", twice:e.detail === 2});
    };
  }
  body.append(tabs);
  let tabState, showRecent;
  window.readerTabs = state => {
    showRecent?.(state.recent || []);
    tabState = state; useTabs.checked = state.preferTabs;
    detach.hidden = state.tabs.length < 2;
    tabs.replaceChildren();
    state.tabs.forEach((item, index) => {
      const active = index === state.active;
      const wrap = el("div", "readerSlot" + (active ? " active" : ""));
      const tab = el("button", "readerTab", item.name.replace(/\.pdf$/i, ""));
      tab.setAttribute("aria-pressed", String(active));
      tab.onclick = () => send("switch", {index}); tab.title = item.name;
      wrap.append(tab);
      if (native && (active || item.dirty)) {
        const close = button("Close tab", "close", () => send("closeTab", {index}));
        close.classList.toggle("dirty", item.dirty);
        wrap.append(close);
      }
      tabs.append(wrap);
    });
    if (native) tabs.append(button("Open PDF in a new tab", "plus", () => send("add")));
    tabs.querySelector(".active")?.scrollIntoView({block:"nearest",inline:"nearest"});
  };
  window.readerTabs({tabs:path ? [{name:path}] : [], active:path ? 0 : -1, preferTabs:true});
  document.addEventListener("keydown", e => {
    if (!tabState || !e.ctrlKey) return;
    if (e.key === "Tab" && tabState.tabs.length) {
      e.preventDefault(); const n = tabState.tabs.length;
      send("switch", {index:(tabState.active + (e.shiftKey ? n-1 : 1)) % n});
    }
    if (AppKeys.letter(e) === "w") { e.preventDefault(); send(tabState.tabs.length === 1 ? "lastTab" : "closeWindow"); }
  });
  body.append(surface); document.title = path + " — Colophon";
  const labels = {
    language: "Language", rotate: "Rotate the page", auto: "Save marks at once",
    drop: "Drop a PDF here", pick: "Open…", recent: "Opened lately",
    look: "Look", light: "Light", dark: "Dark", system: "As the system", zoom: "Zoom", fit: "Fit the width",
    locked: "This PDF needs a password", hint: "Whoever made the file has set it. Colophon doesn't keep it.",
    password: "Password", open: "Open", wrong: "That isn't the password. Check capital letters and the keyboard language.",
    broken: "This PDF can't be opened", empty: "The file is empty.",
    html: "This is a web page, not a PDF. Some sites give one when you have to sign in before you download.",
    short: "The end of the file is missing, so it probably wasn't downloaded completely. Download it again, or ask for a new copy.",
    damaged: "The file is damaged. Ask for a new copy.", unchanged: "The file itself wasn't changed.",
    retry: "Try Again", reveal: "Show in Folder"
  };
  function menuIcon(name) {
    const icon = el("span", "menuIcon"); icon.innerHTML = icons[name]; return icon;
  }
  const appearance = el("fieldset", "readerLook"), options = el("div", "");
  appearance.append(labelEl("legend", "", labels.look), options);
  const system = matchMedia("(prefers-color-scheme: dark)");
  let look = store.get("reader.look", "system");
  const applyLook = () => body.classList.toggle("readerDark", look === "dark" || (look === "system" && system.matches));
  for (const key of ["light", "dark", "system"]) {
    const option = labelEl("label", "", labels[key]), radio = el("input", "");
    radio.type = "radio"; radio.name = "look"; radio.checked = key === look;
    radio.onchange = () => { look = key; store.set("reader.look", look); applyLook(); };
    option.append(radio); options.append(option);
  }
  system.addEventListener("change", applyLook); applyLook();
  const language = el("select", ""), languageRow = labelEl("label", "readerLanguage", labels.language);
  languageRow.prepend(menuIcon("globe")); languageRow.append(language);
  bind(language, labels.language, "aria-label");
  language.add(new Option(labels.system, "system"));
  bind(language.options[0].firstChild, labels.system);
  for (const [code, name] of Object.entries(languageState.languages)) language.add(new Option(name, code));
  language.value = languageState.choice;
  language.onchange = () => languageState.change(language.value);
  if (!path) {
    document.title = "Colophon";
    const box = el("div", "pdfBox"), bar = el("div", "pdfBar"), end = el("div", "readerActions");
    const settings = button("Reader settings", "more", () => { preferences.hidden = !preferences.hidden; });
    detach.hidden = true; preferences.classList.add("readerSettings"); preferences.append(appearance, languageRow);
    end.append(settings); bar.append(end);
    const panel = el("section", "readerEmpty"), drop = el("div", "readerDrop noticeActions");
    const icon = el("div", "");
    icon.innerHTML = '<svg viewBox="0 0 28 28" width="28" height="28" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M7 3h9l5 5v17H7z M16 3v6h5"/></svg>';
    const open = labelEl("button", "primary", labels.pick); open.onclick = () => send("add");
    const title = labelEl("h2", "", labels.drop); title.setAttribute("role", "status");
    drop.append(icon, title, open);
    const recent = el("div", "readerRecent");
    showRecent = files => {
      recent.replaceChildren();
      if (!files.length) return;
      recent.append(labelEl("h3", "", labels.recent));
      files.forEach((file, index) => {
        const row = el("button", "");
        row.innerHTML = '<svg width="12" height="14" viewBox="0 0 12 14" stroke="currentColor" fill="none" stroke-linejoin="round" aria-hidden="true"><path d="M3 1h6v11L6 10l-3 2z"/></svg>';
        row.append(el("span", "", file.name), el("small", "", file.folder));
        row.onclick = () => send("recent", {index}); recent.append(row);
      });
    };
    panel.append(drop, recent); box.append(bar, preferences, panel); surface.append(box);
    document.addEventListener("dragover", e => e.preventDefault());
    document.addEventListener("pointerdown", e => {
      if (!preferences.contains(e.target) && !settings.contains(e.target)) preferences.hidden = true;
    });
    document.addEventListener("keydown", e => { if (e.key === "Escape") preferences.hidden = true; });
    window.appDirty = () => false;
    open.focus(); window.NATIVE?.post({ type: "ready", live: true }); return;
  }
  const defaults = { pdfPenColors: "#d92d20", pdfHighlightColors: "#ffd60a", pdfPenWidth: 2.6,
    pdfTextColors: "#1668dc", pdfTextOpacity: 100, pdfTextFont: "DejaVu Sans", pdfTextSize: 14, pdfHighlightWidth: 12, pdfEraserSize: 16, pdfPenOpacity: 100, pdfHighlightOpacity: 50,
    autosaveDelayMs: 0, autosaveRetryMs: 0 };
  const setting = k => {
    const value = store.get("reader." + k, defaults[k]);
    return k === "pdfTextSize" ? Math.max(10, Math.min(36, Math.round(value) || 14)) : value;
  };
  const notes = readerNotes(setting, report, text => status.textContent = t(text), t);
  const put = (k, value) => { store.set("reader." + k, value); notes.change(k, value); };
  const url = await api.rawUrl(path);
  const download = blob => {
    const a = el("a", ""), local = blob instanceof Blob ? URL.createObjectURL(blob) : null;
    a.href = local || url; a.download = path.replace(/\.pdf$/i, "-copy.pdf"); a.click();
    if (local) setTimeout(() => URL.revokeObjectURL(local), 60000);
  };
  const colour = tool => setting(tool === "pen" ? "pdfPenColors" : "pdfHighlightColors");
  async function viewerBytes() {
    const response = await fetch(url, {cache:"no-store"});
    if (!response.ok) throw new Error("Cannot read this PDF (" + response.status + ")");
    return response.arrayBuffer();
  }
  let transfer = null, printing = false;
  const notice = el("section", "readerNotice");
  const field = el("input", "");
  field.type = "password"; field.spellcheck = false; field.autocomplete = "off";
  bind(field, labels.password, "placeholder"); bind(field, labels.password, "aria-label");
  function message(title, detail, glyph) {
    box.classList.add("waiting");
    for (const node of bar.querySelectorAll("button:not([data-control=more])")) node.inert = true;
    bodyArea.append(notice);
    const icon = el("div", "");
    icon.innerHTML = '<svg width="28" height="28" viewBox="0 0 28 28" stroke="currentColor" fill="none" stroke-width="2" stroke-linejoin="round">' + glyph + '</svg>';
    const copy = el("div", "");
    copy.setAttribute("role", "status");
    copy.append(labelEl("h2", "", title), labelEl("div", "", detail));
    notice.replaceChildren(icon, copy);
  }
  let protectedFile = false;
  function password(resume, wrong) {
    protectedFile = true;
    message(labels.locked, labels.hint, '<rect x="6" y="12" width="16" height="12" rx="3"/><path d="M9 12V8a5 5 0 0110 0v4"/>');
    const row = el("div", "noticeActions"), submit = labelEl("button", "primary", labels.open);
    row.append(field, submit); notice.append(row);
    field.setAttribute("aria-invalid", String(wrong));
    if (wrong) {
      const error = labelEl("div", "wrong", labels.wrong); error.setAttribute("role", "status"); notice.append(error);
    }
    submit.onclick = () => {
      if (submit.disabled) return;
      submit.disabled = true; resume(field.value);
    };
    field.onkeydown = e => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); submit.click(); } };
    field.focus(); field.select();
  }
  function failure(reason) {
    message(labels.broken, () => t(labels[reason]) + " " + t(labels.unchanged), '<path d="M14 3L26 24H2Z M14 10v7m0 2v2"/>');
    const row = el("div", "noticeActions"), retry = labelEl("button", "", labels.retry);
    retry.onclick = () => location.reload(); row.append(retry);
    if (native) {
      const reveal = labelEl("button", "", labels.reveal);
      reveal.onclick = () => send("reveal"); row.append(reveal);
    }
    notice.classList.add("broken"); notice.append(row);
    retry.focus();
  }
  let reading = 0;
  const ticks = el("div", "readerTicks");
  function matches(hits, at) {
    ticks.replaceChildren();
    // A single tick per matching page keeps long results cheap.
    for (const index of new Set(hits.map(hit => hit.page))) {
      const tick = el("i", hits[at]?.page === index ? "now" : "");
      tick.style.top = (index + .5) * 100 / viewer.pages.length + "%";
      ticks.append(tick);
    }
  }
  function pageChanged(index) {
    reading = index;
    const active = side.querySelector(".readerThumb[aria-current]");
    if (active?.dataset.index === String(index)) return;
    active?.removeAttribute("aria-current");
    const thumb = side.querySelector('.readerThumb[data-index="' + index + '"]');
    thumb?.setAttribute("aria-current", "page");
    if (thumb && thumb.offsetWidth) thumb.scrollIntoView({block:"nearest"});
  }
  const shortPage = matchMedia("(width < 760px)");
  const viewer = AppPdf.open({ t, shortPage, pageChanged, matches, password, failure, path, api, store, setting, colour, reader: true, busy: () => !!transfer || !!printing, toolChanged: controls, download, editText: notes.edit, notes, changed: report,
    toast: text => status.textContent = text, reopen: () => location.reload(), plain: () => location.assign(url),
    bytes: async () => new Uint8Array(await viewerBytes())
  });
  shortPage.addEventListener("change", viewer.refreshPage);
  const box = viewer.box, bar = box.querySelector(".pdfBar"), bodyArea = box.querySelector(".pdfBody");
  bodyArea.append(ticks);
  const undo = bar.querySelector('button[title="Undo the last mark"]');
  const redo = button("Redo", "redo", viewer.redo), save = button("Save", "save", viewer.save);
  const showSide = button("Contents", "sidebar", () => {
    side.hidden = !side.hidden; showSide.setAttribute("aria-pressed", String(!side.hidden));
  });
  side.hidden = true; bodyArea.before(side); const pages = el("div", "readerPages");
  side.before(pages); pages.append(side, bodyArea);
  bar.prepend(showSide); undo.after(redo);
  const params = el("div", "readerParams");
  bar.querySelector(".swatches").remove();
  box.append(params); params.hidden = true;
  const tools = bar.querySelector(".seg");
  const quick = el("div", "readerQuick");
  redo.after(quick);
  const arrow = button("Tool options", "down", () => { params.hidden = !params.hidden; });
  arrow.dataset.control = "options"; arrow.hidden = true; tools.after(arrow);
  document.addEventListener("pointerdown", e => {
    if (!params.contains(e.target) && !quick.contains(e.target) && !arrow.contains(e.target)) params.hidden = true;
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || e.target.closest(".textEditor")) return;
    if (!params.hidden) { params.hidden = true; return; }
    if (preferences.hidden && menu.hidden && saveMenu.hidden) { viewer.setTool("select"); controls("select"); }
  });
  const zoom = bar.querySelector(".zooms");
  zoom.append(zoom.querySelector(".pageNo"));
  const menu = el("div", "readerLayout");
  menu.hidden = true; box.append(menu);
  function choice(label, key, options) {
    const select = el("select", ""), line = labelEl("label", "", label);
    bind(select, label, "aria-label");
    for (const [value, name] of options) {
      const option = new Option(name, value); bind(option.firstChild, name); select.add(option);
    }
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
  const layout = labelEl("button", "", "Page layout");
  layout.onclick = () => { preferences.hidden = true; menu.hidden = !menu.hidden; };
  const rotate = el("button", "", "Rotate clockwise");
  rotate.onclick = e => { preferences.hidden = true; arrange(e.shiftKey ? -90 : 90); };
  layout.prepend(menuIcon("two"));
  bind(rotate, "Rotate clockwise", "aria-label"); bind(rotate.firstChild, labels.rotate);
  rotate.prepend(menuIcon("rotate"));
  preferences.append(layout, rotate);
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
  // The PDF as it is, with its marks, in the system's own print dialog.
  const printOriginal = () => viewer.copy(blob => {
    if (printUrl) URL.revokeObjectURL(printUrl);
    printUrl = blob ? URL.createObjectURL(blob) : null;
    document.querySelector("#readerPrint")?.remove();
    const frame = el("iframe", ""); frame.id = "readerPrint"; frame.hidden = true;
    frame.onload = () => frame.contentWindow.print();
    frame.src = printUrl || url + "&v=" + Date.now(); body.append(frame);
  });
  function print() {
    if (printing || transfer || !viewer.pages.length || !notes.finish()) return;
    printing = true;
    readerPrint({ el, viewer, store, download, current: reading + 1, t, original: printOriginal,
      close() { printing = false; viewer.resumeAutosave(); } });
  }
  const full = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
  const saveMenu = el("div", "readerLayout readerSave");
  const saveArrow = button("Save menu", "down", () => { saveMenu.hidden = !saveMenu.hidden; });
  saveArrow.dataset.control = "save-menu";
  function saveRow(label, chord, action) {
    const row = el("button", "");
    bind(row, label, "aria-label");
    const icon = el("span", "");
    if (action === "save") icon.innerHTML = icons.save;
    row.append(icon, labelEl("span", "", label), el("kbd", "", chord));
    row.dataset.action = action;
    saveMenu.append(row); return row;
  }
  const saveCurrent = saveRow("Save", "Ctrl+S", "save");
  const saveCopy = saveRow(native ? "Save As…" : "Save a copy", "Ctrl+Shift+S", "save-as");
  function saveAs() {
    saveMenu.hidden = true;
    if (transfer || !notes.finish()) return;
    if (native) send("saveAs");
    else viewer.copy();
  }
  if (native) {
    // During export the host reads bounded chunks and cannot supply a filesystem path to the page.
    window.readerPrepare = () => {
      if (transfer) return false;
      const active = transfer = {position:0, bytes:null};
      body.inert = true;
      viewer.copy(async blob => {
        const data = new Uint8Array(blob ? await blob.arrayBuffer() : await viewerBytes());
        active.bytes = data; return true;
      }).then(ok => { if (!ok) active.failed = true; }).catch(() => { active.failed = true; });
      return true;
    };
    window.readerRead = () => {
      if (!transfer || transfer.failed) return false;
      const {position, bytes} = transfer;
      if (!bytes) return null;
      const end = Math.min(bytes.length, position + 384*1024);
      let part = "";
      for (let i=position; i<end; i+=16384)
        part += String.fromCharCode(...bytes.subarray(i, Math.min(i+16384, end)));
      transfer.position = end;
      return btoa(part);
    };
    window.readerResume = () => { transfer = null; body.inert = false; viewer.resumeAutosave(); };
    document.addEventListener("keydown", e => {
      if (transfer) { e.preventDefault(); e.stopImmediatePropagation(); }
    }, true);
  }
  saveCurrent.onclick = () => { saveMenu.hidden = true; viewer.save(); };
  saveCopy.onclick = saveAs;
  language.onchange = () => {
    languageState.change(language.value);
    viewer.refreshLanguage();
    controls(viewer.tool);
  };
  saveMenu.hidden = true; box.append(saveMenu);
  document.addEventListener("pointerdown", e => {
    if (!saveMenu.contains(e.target) && !saveArrow.contains(e.target)) saveMenu.hidden = true;
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") saveMenu.hidden = true; });
  const expand = labelEl("button", "", "Full screen");
  expand.onclick = () => { preferences.hidden = true; full(); };
  bind(expand, "Full screen", "aria-label");
  expand.prepend(menuIcon("full")); expand.append(el("kbd", "", "F11"));
  preferences.append(expand);
  if (native) preferences.append(detach);
  end.append(button("Find", "search", () => viewer.find()), button("Print", "print", print), save, saveArrow);
  box.append(status);
  const auto = labelEl("label", "readerAuto", labels.auto), autosave = el("input", "");
  autosave.type = "checkbox"; autosave.checked = setting("autosaveDelayMs") > 0;
  autosave.onchange = () => put("autosaveDelayMs", autosave.checked ? 1500 : 0);
  auto.append(autosave); preferences.append(auto);
  if (native) preferences.append(check);
  preferences.append(appearance, languageRow);
  const menuZoom = labelEl("div", "menuZoom", labels.zoom), fitWidth = labelEl("button", "", labels.fit);
  const zoomButtons = [...zoom.querySelectorAll("button:not(.pageNo)")];
  fitWidth.onclick = () => menuZoom.querySelector(".zoom").click();
  menuZoom.prepend(menuIcon("search"));
  fitWidth.classList.add("fitWidth");
  preferences.prepend(menuZoom, fitWidth);
  const narrow = matchMedia("(width < 1000px)");
  function placeZoom() {
    fitWidth.hidden = menuZoom.hidden = !narrow.matches;
    if (narrow.matches) menuZoom.append(...zoomButtons);
    else zoom.prepend(...zoomButtons);
  }
  narrow.addEventListener("change", placeZoom);
  const settings = button("Reader settings", "more", () => { preferences.hidden = !preferences.hidden; });
  document.addEventListener("pointerdown", e => {
    if (!preferences.contains(e.target) && !settings.contains(e.target)) preferences.hidden = true;
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") preferences.hidden = true; });
  end.append(settings); preferences.classList.add("readerSettings");
  box.append(preferences); bar.append(end); surface.append(box);
  function report() {
    const dirty = viewer.dirty() || notes.dirty();
    saveCurrent.disabled = save.disabled = !dirty; redo.disabled = !viewer.canRedo();
    status.textContent = "";
    if (!native) tabs.querySelector(".readerSlot")?.classList.toggle("unsaved", dirty);
    window.NATIVE?.post({ type: "state", project: "", main: null, cur: path, tabs: 1, dirty, building: false, checked: [] });
  }
  window.appDirty = () => viewer.dirty() || notes.dirty();
  window.appSettle = async () => window.appDirty();
  window.appSave = window.appSaveAll = async () => ({ saved: await viewer.save(), dirty: window.appDirty() });
  window.addEventListener("beforeunload", e => { if (!window.NATIVE && window.appDirty()) e.preventDefault(); });
  const commands = { "edit.findNext": () => viewer.next(1), "edit.findPrevious": () => viewer.next(-1),
    "edit.find": () => viewer.find(), "file.save": viewer.save, "file.saveAs": saveAs, "file.print": print, "edit.undo": viewer.undo, "edit.redo": viewer.redo };
  window.appCommand = id => { if (printing || !viewer.pages.length || transfer || !commands[id]) return false; commands[id](); return true; };
  document.addEventListener("keydown", e => {
    if (e.key === "F11") { e.preventDefault(); full(); return; }
    if (!viewer.pages.length || !(e.ctrlKey || e.metaKey) || e.altKey) return;
    const key = AppKeys.letter(e);
    if (e.target.closest("input, textarea") && ["z", "y"].includes(key)) return;
    const run = { f: commands["edit.find"], s: e.shiftKey ? saveAs : viewer.save, p: print, z: e.shiftKey ? viewer.redo : viewer.undo,
      y: viewer.redo, g: viewer.askPage, "0": () => viewer.zoom(0), "+": () => viewer.zoom(1),
      "=": () => viewer.zoom(1), "-": () => viewer.zoom(-1) }[key];
    if (run) { e.preventDefault(); run(); }
  });
  function controls(tool) {
    params.replaceChildren();
    quick.replaceChildren(); params.hidden = true;
    arrow.hidden = tool === "select"; bar.dataset.tool = tool;
    tintTools();
    if (tool === "select") return;
    const kind = tool === "text" ? "Text" : tool === "pen" ? "Pen" : tool === "highlight" ? "Highlighter" : "Eraser";
    const prefix = "pdf" + (tool === "highlight" ? "Highlight" : kind);
    const head = labelEl("div", "readerHeading", kind);
    head.append(button("Close options", "close", () => params.hidden = true)); params.append(head);
    const tint = () => {
      tintTools();
      for (const dot of quick.querySelectorAll(".dot"))
        dot.setAttribute("aria-pressed", String(dot.title === setting(prefix + "Colors")));
      for (const b of quick.querySelectorAll(".wid"))
        b.setAttribute("aria-pressed", String(+b.value === setting("pdfPenWidth")));
    };
    function colourDots() {
      quick.querySelectorAll(".dot").forEach(dot => dot.remove());
      if (!quick.firstChild) quick.append(el("span", "readerSep"));
      const colours = tool === "highlight" ? ["#ffd60a","#7ee08a","#7cc4ff","#ff9ccb"]
        : ["#1d1d1f","#d92d20","#1668dc","#1b8a3a"];
      const custom = setting(prefix + "Custom");
      const current = setting(prefix + "Colors");
      if (!colours.includes(current)) colours.push(current);
      else if (custom && !colours.includes(custom)) colours.push(custom);
      let after = quick.firstChild;
      for (const colour of colours) {
        const dot = el("button", "dot");
        dot.title = colour; dot.setAttribute("aria-label", t(kind) + " " + colour);
        const chip = el("i", ""); chip.style.background = colour; dot.append(chip);
        dot.onclick = () => {
          if (setting(prefix + "Colors") === colour) { params.hidden = !params.hidden; return; }
          put(prefix + "Colors", colour); controls(tool);
        };
        after.after(dot); after = dot;
      }
    }
    if (tool !== "eraser") colourDots();
    if (tool === "pen") {
      quick.append(el("span", "readerSep"));
      for (const width of [1.4, 2.6, 4.4]) {
        const b = el("button", "wid"); b.title = t("Pen") + " " + width + " pt"; b.value = width;
        b.innerHTML = '<svg width="20" height="12" viewBox="0 0 20 12"><path d="M2 8c4-7 6 5 9 0s4-5 7-2" fill="none" stroke="currentColor" stroke-width="' + width + '" stroke-linecap="round"/></svg>';
        b.onclick = () => { put("pdfPenWidth", width); controls(tool); };
        quick.append(b);
      }
    }
    tint();
    function add(label, key, type, min, max) {
      const input = el("input", ""); input.type = type; input.title = locale() === "en" ? kind + " " + label :
        t(kind) + " — " + t(label[0].toUpperCase() + label.slice(1));
      input.setAttribute("aria-label", input.title);
      if (type === "range") { if (key === "pdfPenWidth") input.step = .1; input.min = min; input.max = max; }
      input.value = setting(key); const val = el("span", "readerValue");
      const update = () => { val.textContent = input.value + (label === "opacity" ? "%" : " pt"); };
      input.oninput = () => { put(key, type === "color" ? input.value : +input.value); update();
        if (type === "color") {
          put(prefix + "Custom", input.value);
          colourDots();
        }
        tint();
      };
      const row = el("label", "", t(label[0].toUpperCase() + label.slice(1)));
      row.append(input); params.append(row);
      if (type !== "color") { update(); row.append(val); }
      else {
        for (const c of [...quick.querySelectorAll(".dot")].map(dot => dot.title)) {
          const swatch = el("button", "readerTint"); swatch.title = c; swatch.style.background = c;
          swatch.onclick = () => { input.value = c; input.oninput(); };
          row.insertBefore(swatch, input);
        }
      }
    }
    if (tool !== "eraser") { add("colour", prefix + "Colors", "color"); add("opacity", prefix + "Opacity", "range", 1, 100); }
    if (tool === "text") {
      const fonts = el("select", ""); fonts.setAttribute("aria-label", t("Font family"));
      for (const family of new Set([setting("pdfTextFont"), "Arial", "Georgia", "Times New Roman", "Verdana",
        "Courier New", "Segoe UI", "Noto Sans", "DejaVu Sans"])) fonts.add(new Option(family, family));
      fonts.onchange = () => put("pdfTextFont", fonts.value);
      const size = el("select", "noteSize");
      for (let n = 10; n <= 36; n++) size.add(new Option(n,n));
      size.value = setting("pdfTextSize");
      size.setAttribute("aria-label", t("Font size"));
      size.onchange = () => { size.value = Math.max(10, Math.min(36, Number(size.value))); put("pdfTextSize", +size.value); compactSize.value = size.value; };
      const fontRow = labelEl("label", "", "Font");
      fontRow.append(fonts); quick.append(size);
      const other = el("input", "");
      other.type = "text"; other.maxLength = 128; other.placeholder = t("Other installed font");
      other.setAttribute("aria-label", other.placeholder);
      other.onchange = () => {
        const name = other.value.trim().replace(/["\\]/g, "");
        if (name) {
          if (![...fonts.options].some(o => o.value === name)) fonts.add(new Option(name, name));
          fonts.value = name; fonts.onchange();
        }
        other.value = "";
      };
      params.append(fontRow, other);
      const compactSize = size.cloneNode(true); compactSize.value = size.value;
      compactSize.setAttribute("aria-label", t("Compact font size"));
      compactSize.onchange = () => { size.value = compactSize.value; size.onchange(); compactSize.value = size.value; };
      params.append(compactSize); return;
    }
    add("width", prefix + (tool === "eraser" ? "Size" : "Width"), "range", 1, 60);
  }
  function fitToolbar() {
    bar.classList.remove("tight", "compact");
    const crowded = () => {
      const middle = zoom.getBoundingClientRect();
      const left = quick.offsetWidth ? quick : redo;
      return left.getBoundingClientRect().right + 6 > middle.left ||
        middle.right + 6 > end.getBoundingClientRect().left;
    };
    if (bar.clientWidth <= 1080 || crowded()) bar.classList.add("tight");
    if (bar.clientWidth <= 1000 || crowded()) bar.classList.add("compact");
  }
  const measure = new ResizeObserver(fitToolbar);
  measure.observe(bar);
  measure.observe(zoom.querySelector(".pageNo"));
  new MutationObserver(fitToolbar).observe(quick, {childList:true});
  function tintTools() {
    tools.style.setProperty("--highlight", setting("pdfHighlightColors"));
    tools.style.setProperty("--pen", setting("pdfPenColors"));
  }
  const toolButtons = [...tools.children];
  tools.insertBefore(toolButtons[4], toolButtons[3]);
  [...tools.children].forEach((b, n) => {
    b.innerHTML = icons[["cursor","highlighter","pen","text","eraser"][n]];
    b.dataset.control = ["cursor","highlight","pen","text","eraser"][n];
    if (n) bind(b, "Right-click for tool options", "aria-description");
    b.oncontextmenu = e => {
      e.preventDefault(); if (b.disabled || !n) return;
      if (!b.classList.contains("on")) b.click();
      params.hidden = false;
    };
  });
  undo.innerHTML = icons.undo; undo.title = "Undo the last mark";
  zoom.querySelector('[title="Smaller"]').innerHTML = icons.minus;
  zoom.querySelector('[title="Larger"]').innerHTML = icons.plus;
  zoom.querySelector('[title="Smaller"]').dataset.control = "minus";
  zoom.querySelector('[title="Larger"]').dataset.control = "plus";
  for (const node of box.querySelectorAll(".seg button, .zooms [title], .pdfFind [title], .pdfFind input")) {
    for (const attr of ["title","aria-label","placeholder"])
      if (node.hasAttribute(attr)) bind(node, node.getAttribute(attr), attr);
  }
  bind(undo, undo.title, "title"); bind(undo, "Undo the last mark", "aria-label");
  placeZoom();
  tools.addEventListener("click", () => controls(viewer.tool));
  controls("select");
  window.appCloseMenus = () => { params.hidden = preferences.hidden = menu.hidden = saveMenu.hidden = true; };
  window.readerVisible = viewer.readerVisible;
  report(); window.NATIVE?.post({ type: "ready", live: true });
  await viewer.ready;
  field.value = ""; field.onkeydown = null;
  if (!viewer.pages.length && notice.classList.contains("broken")) return;
  notice.remove(); box.classList.remove("waiting");
  for (const node of bar.querySelectorAll("button[inert]")) node.inert = false;
  if (!viewer.pages.length) return;
  send("opened");
  arrange(0, true);
  const heading = el("div", "readerHeading");
  const outlineTree = el("div", ""), previews = el("div", "");
  const bookmarks = labelEl("button", "", "Bookmarks"), thumbs = labelEl("button", "", "Pages");
  function panel(showPages) {
    outlineTree.hidden = showPages; previews.hidden = !showPages;
    bookmarks.setAttribute("aria-pressed", String(!showPages));
    thumbs.setAttribute("aria-pressed", String(showPages));
  }
  heading.append(thumbs, bookmarks);
  bookmarks.onclick = () => panel(false); thumbs.onclick = () => panel(true);
  heading.append(button("Close contents", "close", () => showSide.click())); side.append(heading);
  function outline(items, parent) {
    for (const item of items) {
      const b = el("button", "bookmark", item.title); parent.append(b);
      b.onclick = () => { if (item.dest) viewer.go(item.dest); };
      if (item.items?.length) { const sub = el("div", "readerSub"); parent.append(sub); outline(item.items, sub); }
    }
  }
  const [entries, pageLabels] = await Promise.all([
    viewer.outline()?.catch(() => null), viewer.pageLabels()?.catch(() => null)
  ]);
  if (entries?.length) outline(entries, outlineTree);
  else bookmarks.hidden = true;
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
    const b = el("button", "readerThumb", pageLabels?.[i] || String(i + 1));
    b.dataset.index = i; b.onclick = () => viewer.go([i, { name: "Fit" }]);
    previews.append(b); visible.observe(b);
  });
  pageChanged(reading);
  if (!protectedFile) {
    const words = (await api.words()).convert;
    readerPages({ previews, words, path, api, el, status, busy: () => transfer || printing });
  }
};
