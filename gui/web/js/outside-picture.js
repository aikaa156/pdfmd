// Only the picker supplies bytes. Never ask the server to read a path from Markdown.
window.AppOutsidePicture = (() => {
  const fill = (s, args) => s.replace(/\{\{(\w+)\}\}/g, (_, key) => args[key]);
  function local(src, path) {
    if (!src || /^(?:\/api\/|\/\/|https?:|data:|blob:)/i.test(src)) return null;
    let name;
    try {
      const bare = src.replace(/^file:\/\/localhost(?=\/)/i, "file://")
        .replace(/^file:\/\/\/(?=[a-z]:[\\/])/i, "")
        .replace(/^file:\/\/\/?/i, "/");
      name = decodeURIComponent(bare);
    } catch { return null; }
    const parts = name.split(/[\\/]/), leaf = parts.pop();
    if (!/\.(png|gif|jpe?g|webp)$/i.test(leaf)) return null;
    let depth = path.split("/").length - 1;
    const outside = /^(?:[a-z]:[\\/]|\/)/i.test(name) || parts.some(p => {
      if (p && p !== ".") depth += p === ".." ? -1 : 1;
      return depth < 0;
    });
    return outside ? { name: leaf, folder: name.slice(0, -leaf.length - 1) || "/", src } : null;
  }

  // Check the rendered image's own source span. The same address can occur
  // in a code sample, a normal link or a reference definition elsewhere.
  function destination(img, src, lines, starts) {
    const pos = /@(\d+):(\d+)-(\d+):(\d+)$/.exec(img.dataset.pos || "");
    if (!pos || pos[1] !== pos[3]) return null;
    const row = Number(pos[1]) - 1, line = lines[row];
    if (!line) return null;
    const chars = Array.from(line), prefix = chars.slice(0, Number(pos[2]) - 1).join("");
    const span = chars.slice(Number(pos[2]) - 1, Number(pos[4]) - 1).join("").replace(/\{[^{}]*\}\s*$/, "");
    if (!span.startsWith("![")) return null;
    // Keep shared definitions intact. An ordinary link may still use the original.
    const reference = /^!\[[^\[\]]*\](\[[^\[\]]*\])?$/.exec(span);
    if (reference) {
      const to = starts[row] + prefix.length + span.length;
      const title = img.title ? ' "' + img.title.replace(/[\\"]/g, "\\$&") + '"' : "";
      return { from: to - (reference[1]?.length || 0), to, reference: true, title };
    }
    if (!span.endsWith(")")) return null;
    const start = span.lastIndexOf("](");
    if (start < 0) return null;
    const target = span.slice(start + 2, -1).trimStart();
    const angle = target.startsWith("<");
    const raw = angle ? target.slice(1, target.indexOf(">")) : target.split(/\s/, 1)[0];
    if (!raw || (angle && !target.includes(">"))) return null;
    try { if (decodeURIComponent(raw) !== decodeURIComponent(src)) return null; }
    catch { return null; }
    const from = starts[row] + prefix.length + span.length - 1 - target.length + Number(angle);
    return { from, to: from + raw.length };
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
      const lines = text.split("\n"), starts = [0], ranges = [];
      for (const line of lines) starts.push(starts[starts.length - 1] + line.length + 1);
      let first;
      for (const img of root.querySelectorAll("img[src]")) {
        const item = local(img.getAttribute("src"), path);
        if (!item) continue;
        img.replaceWith(el("span", { className: "outsideAlt" }, icon(false), img.alt || item.name));
        if ((first && first.src !== item.src) || hidden === path + "\n" + item.src) continue;
        const range = destination(img, item.src, lines, starts);
        if (!range || (ranges.length && range.from < ranges[ranges.length - 1].to)) continue;
        first ||= item;
        ranges.push(range);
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
          const edits = ranges.map(({ from, to, reference, title }) =>
            ({ from, to, insert: reference ? "(" + link + title + ")" : link }));
          let at = 0, next = "";
          for (const edit of edits) { next += text.slice(at, edit.from) + edit.insert; at = edit.to; }
          next += text.slice(at);
          completed = { path, text: next, before: text, name: saved.path.split("/").pop(), folder: saved.path.split("/").slice(0,-1).join("/") || "." };
          editor.change(edits);
          const selected = edits[0].from + Number(!!ranges[0].reference);
          editor.setSelection(selected, selected + link.length);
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
  return { start, local, destination };
})();
