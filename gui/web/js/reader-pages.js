// Page actions prepare a new PDF in Convert. The reader keeps its original.
function readerPages({ previews, words, path, api, el, status, busy }) {
  const w = words.trays, thumbs = [...previews.children];
  const menu = el("div", "readerPageMenu");
  menu.popover = "auto";
  menu.setAttribute("role", "menu");
  document.body.append(menu);
  let source;
  function ready() {
    if (busy() || document.querySelector(".readerArrange")) return false;
    if (!window.appDirty()) return true;
    status.textContent = w.finish;
    return false;
  }
  async function arrange(action, index, extra) {
    if (!ready()) return;
    const dialog = el("dialog", "readerArrange"), back = el("button", "", w.return);
    const wrap = el("div", "convertTab ptActive");
    const table = AppConvert.readerTable({ api, words, refresh: async () => {} });
    wrap.append(table);
    dialog.setAttribute("aria-label", w.open);
    dialog.append(back, wrap);
    back.onclick = dialog.oncancel = e => {
      e.preventDefault();
      dialog.close();
      table.dispose();
      dialog.remove();
      thumbs[index].focus();
    };
    dialog.onkeydown = e => {
      e.stopPropagation();
      if ((e.ctrlKey || e.metaKey) && ["s", "p"].includes(AppKeys.letter(e))) e.preventDefault();
    };
    document.body.append(dialog);
    dialog.showModal();
    await table.arrange(path, action, index, extra);
  }
  function show(e, index) {
    e.preventDefault();
    if (!ready()) return;
    source = thumbs[index];
    source.focus();
    menu.replaceChildren();
    for (const action of ["right", "left", "out", "only", "insert", "open"]) {
      if (action === "out" && thumbs.length === 1) continue;
      if (action === "insert") menu.append(el("hr", ""));
      const item = el("button", "", w[action]);
      item.setAttribute("role", "menuitem");
      item.onclick = () => {
        menu.hidePopover();
        if (action !== "insert") return arrange(action === "out" ? "remove" : action, index);
        const pick = el("input", "");
        pick.type = "file"; pick.accept = ".pdf,application/pdf";
        pick.onchange = () => { if (pick.files.length) arrange(action, index, pick.files[0]); };
        pick.click();
      };
      menu.append(item);
    }
    menu.showPopover();
    const rect = source.getBoundingClientRect();
    menu.style.left = Math.max(0, Math.min(e.clientX || rect.right, innerWidth - menu.offsetWidth)) + "px";
    menu.style.top = Math.max(0, Math.min(e.clientY || rect.top, innerHeight - menu.offsetHeight)) + "px";
    menu.firstChild.focus();
  }
  menu.onkeydown = e => {
    const items = [...menu.querySelectorAll("button")], i = items.indexOf(e.target);
    if (e.key === "Tab" || e.key === "Escape") {
      e.preventDefault(); menu.hidePopover(); source.focus();
    } else if (["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) {
      e.preventDefault();
      const next = e.key === "Home" ? 0 : e.key === "End" ? -1 : i + (e.key === "ArrowDown" ? 1 : -1);
      items[(next + items.length) % items.length].focus();
    }
  };
  const type = "application/x-colophon-reader-page";
  thumbs.forEach((b, i) => {
    b.setAttribute("aria-haspopup", "menu");
    b.oncontextmenu = e => show(e, i);
    b.onkeydown = e => {
      if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) show(e, i);
      if (!e.altKey || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
      e.preventDefault();
      const dest = i + (e.key === "ArrowUp" ? -1 : 1);
      if (thumbs[dest]) arrange("move", i, dest > i ? dest + 1 : dest);
    };
    b.draggable = true;
    b.ondragstart = e => e.dataTransfer.setData(type, String(i));
    const after = e => e.clientY > b.getBoundingClientRect().top + b.offsetHeight / 2;
    b.ondragover = e => {
      if (!e.dataTransfer.types.includes(type)) return;
      e.preventDefault();
      b.dataset.drop = after(e) ? "after" : "before";
    };
    b.ondragleave = () => delete b.dataset.drop;
    b.ondrop = e => {
      delete b.dataset.drop;
      const raw = e.dataTransfer.getData(type);
      if (!raw || !thumbs[Number(raw)]) return;
      e.preventDefault();
      arrange("move", Number(raw), i + Number(after(e)));
    };
  });
}
