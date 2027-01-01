// Only the picker supplies bytes. Never ask the server to read a path from Markdown.
window.AppOutsidePicture = (() => {
  const fill = (s, args) => s.replace(/\{\{(\w+)\}\}/g, (_, key) => args[key]);
  function local(src, path) {
    if (!src || /^(?:\/api\/|\/\/|https?:|data:|blob:)/i.test(src)) return null;
    let name;
    try { name = decodeURIComponent(src.replace(/^file:\/\/\/?/i, "/")); } catch { return null; }
    const parts = name.split(/[\\/]/), leaf = parts.pop();
    if (!/\.(png|gif|jpe?g|webp)$/i.test(leaf)) return null;
    let depth = path.split("/").length - 1;
    const outside = /^(?:[a-z]:[\\/]|\/)/i.test(name) || parts.some(p => {
      if (p && p !== ".") depth += p === ".." ? -1 : 1;
      return depth < 0;
    });
    return outside ? { name: leaf, folder: name.slice(0, -leaf.length - 1) || "/", src } : null;
  }

  function start(strip, { state, api, el, setting, added, undoTo }) {
    const words = state.words.outsidePicture;
    let completed, hidden;
    function icon(done) {
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", "0 0 16 16");
      svg.setAttribute("aria-hidden", "true");
      svg.innerHTML = '<path fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" d="' +
        (done ? "M2 8l4 4 8-9" : "M2 3h12v10H2z M2 11l4-4 5 6 M10 6h2") + '"/>';
      return svg;
    }
    function notice(label, action, run, close, done = false) {
      const button = el("button", { className: "btn", textContent: action, onclick: run });
      const dismiss = el("button", { className: "dismiss", textContent: "×", onclick: close });
      dismiss.setAttribute("aria-label", words.close);
      strip.replaceChildren(icon(done), el("div", {}, label, button), dismiss);
      strip.hidden = false;
      return button;
    }
    return function show(root, text, path) {
      strip.hidden = true;
      strip.replaceChildren();
      if (!root || state.mdz?.readOnly() || state.project.unsaved) return;
      const editor = state.editor, current = expected => state.cur === path && state.editor === editor &&
        editor.getText() === expected && !state.mdz?.readOnly();
      let first;
      for (const img of root.querySelectorAll("img[src]")) {
        const item = local(img.getAttribute("src"), path);
        if (!item) continue;
        img.replaceWith(el("span", { className: "outsideAlt" }, icon(false), img.alt || item.name));
        if (first || hidden === path + "\n" + item.src) continue;
        const start = text.indexOf("](" + item.src + ")");
        if (start < 0 || text.lastIndexOf("](" + item.src + ")") !== start) continue;
        first = { ...item, from: start + 2 };
      }
      const close = () => { strip.hidden = true; editor.focus(); };
      if (completed?.path === path && completed.text === text && current(text)) {
        const was = completed;
        notice(fill(words.done, was), words.undo, () => {
          if (current(was.text)) { completed = null; undoTo(was.before); close(); }
        }, () => { completed = null; close(); }, true);
        return;
      }
      completed = null;
      if (!first || !current(text)) return;
      const button = notice(fill(words.hidden, first), words.copy, async () => {
        if (!current(text) || button.disabled) return;
        button.disabled = true;
        strip.querySelector('[role="alert"]')?.remove();
        try {
          const file = await AppAttach.choose(".png,.jpg,.jpeg,.gif,.webp");
          if (!file || !current(text)) return;
          if (file.name.toLowerCase() !== first.name.toLowerCase()) throw Error(fill(words.choose, first));
          const saved = await api.pastePicture(file, { path, folder: setting("pictureFolder"), copy: first.name });
          added(saved.path);
          if (!current(text)) throw Error(fill(words.changed, saved));
          const link = saved.link;
          const next = text.slice(0, first.from) + link + text.slice(first.from + first.src.length);
          completed = { path, text: next, before: text, name: saved.path.split("/").pop(), folder: saved.path.split("/").slice(0,-1).join("/") || "." };
          editor.change([{ from: first.from, to: first.from + first.src.length, insert: link }]);
          editor.setSelection(first.from, first.from + link.length);
          show(document.createDocumentFragment(), next, path);
        } catch (e) {
          const message = el("div", { textContent: e.message });
          message.setAttribute("role", "alert");
          button.parentElement?.append(message);
        } finally { button.disabled = false; }
      }, () => { hidden = path + "\n" + first.src; close(); });
      button.title = fill(words.choose, first);
    };
  }
  return { start };
})();
