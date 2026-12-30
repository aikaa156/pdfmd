// Convert works with the same formats and build requests as Export As.
(function (root) {
  "use strict";
  const word = path => /\.docx?$/i.test(path);
  function choices(formats, path) {
    if (word(path)) return formats.filter(f => f.id === "pdf");
    if (!/\.(md|markdown|mdown|mkd|mkdn|mdwn)$/i.test(path)) return [];
    return formats.filter(f => !f.id.startsWith("pdf:") && f.id !== "mdz");
  }
  function row(formats, stars, counts, limit) {
    const ids = formats.map(f => f.id);
    const used = ids.filter(id => !stars.includes(id) && counts[id] > 0);
    return [stars.filter(id => ids.includes(id)), used.sort((a, b) => counts[b] - counts[a]).slice(0, Math.max(0, limit))];
  }
  // Only the server knows whether the name (or a picture folder) is free.
  async function make(file, format, build) {
    const stem = file.replace(/\.[^./]+$/, "");
    const original = stem + "." + format.extension;
    for (let n = 1; ; n++) {
      const output = stem + (n === 1 ? "" : "-" + n) + "." + format.extension;
      if (output.toLowerCase() === file.toLowerCase()) continue;
      const result = await build({ file, format: format.id, output, replace: false });
      if (result.code === "exists" || result.code === "output_is_source") continue;
      return { ...result, original, path: result.outputs?.[0] || output, renamed: n > 1 };
    }
  }
  const targets = (files, chosen) => chosen.size ? files.filter(file => chosen.has(file)) : files;

  // Stop takes effect between files. A job already accepted by the server finishes.
  async function batch(files, format, build, stopped, update) {
    let made = 0, failed = 0;
    for (const file of files) {
      if (stopped()) break;
      update(file);
      let result;
      try { result = await make(file, format, build); }
      catch (e) { result = { ok: false, message: e.message }; }
      if (result.ok) made++; else failed++;
      update(file, result);
    }
    return { made, failed, remaining: files.length - made - failed };
  }

  const binary = path => /\.(docx?|odt|pptx|epub|mobi|azw3|kepub|tiff)$/i.test(path);
  const name = path => path.split("/").pop();
  function el(tag, cls, ...kids) {
    const node = document.createElement(tag);
    node.className = cls;
    node.append(...kids);
    return node;
  }
  function button(cls, label, action) {
    const node = el("button", cls, label);
    node.type = "button";
    node.onclick = action;
    return node;
  }
  function sourcePage(text, ctx) {
    const pre = el("pre", "");
    if (!window.AppSyntax) { pre.textContent = text; return pre; }
    const colours = AppSyntax.runs(ctx.syntax ||= AppSyntax.compile(ctx.syntaxes), "markdown", text);
    let end = 0;
    for (const [from, to, role] of colours) {
      pre.append(text.slice(end, from), el("span", "syn-" + role, text.slice(from, to)));
      end = to;
    }
    pre.append(text.slice(end));
    return pre;
  }

  // The server streams pictures and PDFs only. For binary exports use the live
  // rendering of the source, explicitly labelled, without inserting its HTML.
  async function sample(box, source, ctx) {
    const text = ctx.text(source) ?? (await ctx.api.peekFile(source)).text;
    const article = articleText(await ctx.api.renderLive(source, text, false));
    if (!article.childElementCount) throw Error(ctx.words.noPreview);
    box.replaceChildren(article, el("small", "cvApprox", ctx.words.approximate));
  }
  // Only copy text from the inert template. Do not activate scripts or remote images.
  function articleText(html) {
    const template = document.createElement("template");
    template.innerHTML = html;
    const article = el("div", "cvSample");
    for (const node of template.content.querySelectorAll("h1,h2,h3,h4,p,pre,li")) {
      article.append(el(node.localName, "", node.textContent));
    }
    return article;
  }
  async function preview(box, path, ctx, source) {
    try {
      if (binary(path)) {
        if (source && !word(source)) await sample(box, source, ctx);
        else box.replaceChildren(el("span", "dim", ctx.words.noPreview));
      } else if (/\.pdf$/i.test(path)) {
        const pdf = await AppPdf.load();
        const task = pdf.getDocument(await ctx.api.rawUrl(path));
        try {
          const page = await (await task.promise).getPage(1);
          const canvas = el("canvas", ""), viewport = page.getViewport({ scale: 756 / page.getViewport({ scale: 1 }).width });
          canvas.width = viewport.width; canvas.height = viewport.height;
          await page.render({ canvasContext: canvas.getContext("2d"), viewport }).promise;
          box.replaceChildren(canvas);
        } finally { await task.destroy(); }
      } else if (/\.(png|jpe?g|svg)$/i.test(path)) {
        const image = new Image();
        image.src = await ctx.api.rawUrl(path);
        await image.decode();
        box.replaceChildren(image);
      } else {
        const text = ctx.text(path) ?? (await ctx.api.peekFile(path)).text;
        if (/\.html?$/i.test(path)) {
          const article = articleText(text);
          if (article.childElementCount) { box.replaceChildren(article); return; }
        }
        box.replaceChildren(/\.(md|markdown)$/i.test(path) ? sourcePage(text, ctx) : el("pre", "", text));
      }
    } catch { box.replaceChildren(el("span", "dim", ctx.words.noPreview)); }
  }

  // The payload comes only from this window's project tree.
  let dragged = null;
  function draggable(node, path) {
    node.draggable = true;
    node.ondragstart = e => {
      dragged = path;
      e.dataTransfer.effectAllowed = "copy";
      e.dataTransfer.setData("application/x-colophon-project", path);
    };
    node.ondragend = () => { dragged = null; };
  }

  function panel(ctx) {
    const { api, words: w } = ctx;
    const status = el("div", "cvStatus"), pages = el("div", "cvPages"), bar = el("div", "cvBar");
    const tab = el("section", "convertTab", status, pages, bar);
    status.setAttribute("role", "status");
    const stars = api.store.get("convertStars", ["pdf", "docx", "md", "txt", "html"]);
    const counts = api.store.get("convertCounts", {});
    const link = path => button("cvName", name(path), () => ctx.open(path));
    let observer, source, formats, running = false, selected;
    function card(path, result) {
      const paper = el("div", "cvPaper");
      const page = el("div", "cvPage", paper, link(path), el("small", "", result?.renamed ? w.taken.replace("{name}", name(result.original)) : ""));
      preview(paper, path, ctx, result && source);
      return page;
    }
    let receipts = [];
    const undo = button("cvAction", w.undo, async () => {
      if (running) return;
      running = true; undo.disabled = bar.inert = chooseFiles.disabled = true;
      try {
        const { moved, left } = await api.undoExports(receipts);
        const message = [w.undone.replace("{n}", moved.length), ...left.map(r => r.file + " — " + (w.reasons[r.why] || w.left))].join(" · ");
        status.textContent = status.title = message;
        if (files.length === 1 && moved.length) pages.replaceChildren(card(source));
        for (const [file, result] of results) if (moved.includes(result.path)) {
          results.delete(file); paint(file, files.indexOf(file));
        }
        folders();
        offerUndo([]);
        await ctx.refresh();
      } catch (e) { status.textContent = e.message; }
      finally { running = false; undo.disabled = bar.inert = chooseFiles.disabled = false; }
    });
    function offerUndo(ids) {
      receipts = ids.filter(Boolean);
      undo.hidden = !receipts.length;
    }
    offerUndo([]);
    async function run(f) {
      if (running) return;
      running = true;
      offerUndo([]); status.title = "";
      status.replaceChildren(w.running);
      bar.inert = true; chooseFiles.hidden = true;
      try {
        if (files.length > 1) { await runMany(f); return; }
        const result = await make(source, f, ctx.build);
        if (!result.ok) throw Error(result.summary || result.message || w.failed);
        offerUndo([result.undo]);
        remember(f);
        pages.replaceChildren(card(source), card(result.path, result));
        status.replaceChildren("✓ ", link(result.path), el("span", "cvSaved", " " + w.saved));
      } catch (e) { status.replaceChildren(e.message); }
      finally { running = false; bar.inert = false; chooseFiles.hidden = false; }
    }
    const title = f => w.titles[f.id] || f.title.replace(/ \(\.[^)]+\)$/, "");
    function draw() {
      const strip = el("div", "cvStrip");
      (formats.length === 1 ? [[formats[0].id]] : row(formats, stars, counts, ctx.limit())).forEach((ids, i) => {
        if (!ids.length) return;
        const group = el("div", "cvGroup");
        if (formats.length > 1) group.append(el("small", "", i ? w.used : "★ " + w.starred));
        for (const id of ids) {
          const f = formats.find(item => item.id === id);
          const b = button("cvFormat", title(f), () => run(f));
          const icon = new Image();
          icon.alt = "";
          icon.src = "convert/" + id.replace("+", "-plus-").replace(":", "-") + ".svg";
          b.prepend(icon);
          if (selected === id) b.classList.add("chosen");
          group.append(b);
        }
        strip.append(group);
      });
      bar.replaceChildren(strip);
      observer?.disconnect();
      if (formats.length === 1) return;
      const more = button("cvMore cvFormat", w.more, () => pick(more));
      more.prepend(el("span", "cvGrid", ...Array.from({ length: 9 }, () => el("i", ""))));
      const next = button("cvNext", "›", () => {
        if (strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 1) strip.scrollLeft = 0;
        else strip.scrollLeft += strip.clientWidth;
      });
      next.setAttribute("aria-label", w.next);
      bar.append(next, more);
      strip.onwheel = e => {
        if (!e.deltaX && e.deltaY && strip.scrollWidth > strip.clientWidth) {
          e.preventDefault(); strip.scrollLeft += e.deltaY;
        }
      };
      bar.onkeydown = e => {
        const buttons = [...bar.querySelectorAll(".cvFormat")], i = buttons.indexOf(e.target);
        if (i < 0 || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
        e.preventDefault();
        buttons[i + (e.key === "ArrowRight" ? 1 : -1)]?.focus();
      };
      const resize = () => {
        next.hidden = strip.scrollWidth <= strip.clientWidth;
        next.textContent = strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 1 ? "‹" : "›";
      };
      strip.onscroll = resize;
      observer = new ResizeObserver(resize);
      observer.observe(strip);
    }

    function pick(anchor) {
      const input = el("input", "cvSearch"), groups = el("div", "cvGroups"), list = el("div", "cvList");
      const d = el("dialog", "cvPicker", input, groups, list);
      input.type = "search";
      input.placeholder = w.search.replace("{count}", formats.length);
      input.setAttribute("aria-label", input.placeholder);
      d.setAttribute("aria-label", w.more);
      let current = stars.length ? -1 : 0;
      function group(f) {
        if (["pdf", "pdf-cropped", "ps"].includes(f.id)) return 0;
        if (f.id === "docx" || f.menu[1] === "Documents") return 1;
        if (f.menu[1] === "Slides") return 2;
        if (f.id === "html" || f.menu[1] === "Web") return 3;
        if (f.menu[1] === "E-books") return 4;
        if (f.id === "md" || f.menu[1] === "Plain text and Markdown") return 5;
        if (/wiki|jira|bbcode|muse/.test(f.id)) return 6;
        if (["latex", "typst", "context", "texinfo", "ms"].includes(f.id)) return 7;
        if (f.menu[1] === "Markup") return 8;
        if (f.menu[1] === "Pictures" || f.menu[0] === "Cropped") return 10;
        return 9;
      }
      const members = i => formats.filter(f => i === -1 ? stars.includes(f.id) : group(f) === i);
      function categories() {
        groups.replaceChildren();
        [w.starred, ...w.groups].forEach((label, index) => {
          const i = index - 1, count = members(i).length;
          if (!count && i !== -1) return;
          const b = button("", el("span", "", label), () => {
            current = i; input.value = ""; showList(); list.scrollTop = 0;
          });
          b.dataset.group = i;
          b.append(el("span", "dim", String(count)));
          groups.append(b);
        });
      }
      function showList() {
        const q = input.value.trim().toLowerCase();
        for (const b of groups.children) b.classList.toggle("chosen", !q && +b.dataset.group === current);
        const matches = q ? formats.filter(f => [title(f), f.id, "." + f.extension].some(s => s.toLowerCase().includes(q))) : members(current);
        list.replaceChildren();
        if (!matches.length) list.append(el("p", "dim", w.empty));
        for (const f of matches) {
          const go = button("cvGo", title(f), () => { d.close(); run(f); });
          go.append(el("span", "dim", " ." + f.extension));
          const on = stars.includes(f.id);
          const star = button("cvStar", on ? "★" : "☆", () => {
            if (on) stars.splice(stars.indexOf(f.id), 1); else stars.push(f.id);
            api.store.set("convertStars", stars);
            categories(); showList(); draw();
            ([...list.querySelectorAll(".cvStar")].find(b => b.dataset.id === f.id) || input).focus();
          });
          star.dataset.id = f.id;
          star.setAttribute("aria-label", (on ? w.unstar : w.star) + " " + title(f));
          star.setAttribute("aria-pressed", on);
          list.append(el("div", "cvChoice", go, star));
        }
      }
      input.oninput = showList;
      input.onkeydown = e => {
        if (e.key === "Escape") { e.preventDefault(); d.close(); }
        if (e.key === "Enter") { e.preventDefault(); list.querySelector(".cvGo")?.click(); }
        if (e.key === "ArrowDown") list.querySelector(".cvGo")?.focus();
      };
      d.onclick = e => {
        const rect = d.getBoundingClientRect();
        if (!e.detail || e.target !== d) return;
        if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) d.close();
      };
      d.onclose = () => { d.remove(); if (!running) bar.querySelector(".cvMore")?.focus(); };
      categories(); showList(); tab.append(d); d.showModal();
      const rect = anchor.getBoundingClientRect();
      d.style.left = Math.max(4, Math.min(innerWidth - d.offsetWidth - 4, rect.right - d.offsetWidth)) + "px";
      d.style.bottom = innerHeight - rect.top + 16 + "px";
      input.focus();
    }
    const chooseFiles = button("cvAction", w.projectFiles, pickFiles);
    const all = button("cvAction", w.all, () => { chosen.clear(); anchor = null; selection(); });
    const stop = button("cvAction", w.stop, () => {
      stopping = true;
      stop.disabled = true;
      stop.textContent = w.stopping;
    });
    const head = el("div", "cvHead", status, undo, all, chooseFiles, stop);
    tab.prepend(head);
    all.hidden = stop.hidden = true;
    let files = [], anchor = null, stopping = false;
    const chosen = new Set(), items = new Map(), results = new Map();

    function pickFiles() {
      const list = el("div", "cvFiles");
      const d = el("dialog", "cvDialog", el("h2", "", w.pick), list);
      const apply = button("cvAction", w.apply, () => {
        const paths = [...list.querySelectorAll("input:checked")].map(input => input.value);
        d.close();
        if (paths.length) showFiles(paths);
      });
      const paths = new Set([...files, ...ctx.tree().map(n => n.name)]);
      for (const path of paths) {
        if (!choices(ctx.formats, path).length) continue;
        const input = el("input", "");
        input.type = "checkbox"; input.value = path; input.checked = files.includes(path);
        input.onchange = () => { apply.disabled = !list.querySelector("input:checked"); };
        list.append(el("label", "", input, path));
      }
      apply.disabled = !files.length;
      d.append(button("cvAction", w.cancel, () => d.close()), apply);
      d.onclose = () => d.remove();
      tab.append(d); d.showModal();
    }

    function selection() {
      all.hidden = !chosen.size;
      status.textContent = (chosen.size ? w.some : w.many).replace("{n}", chosen.size).replace("{total}", files.length);
      files.forEach(file => items.get(file).querySelector(".cvPaper").setAttribute("aria-pressed", chosen.has(file)));
      const paths = targets(files, chosen);
      formats = choices(ctx.formats, paths.find(word) || paths[0]);
      draw();
    }

    function toggle(index, shift) {
      if (running) return;
      const path = files[index];
      if (shift && anchor !== null) {
        for (let i = Math.min(anchor, index); i <= Math.max(anchor, index); i++) chosen.add(files[i]);
      } else {
        if (chosen.has(path)) chosen.delete(path); else chosen.add(path);
        anchor = index;
      }
      selection();
    }

    function paint(file, index) {
      const result = results.get(file), path = result?.ok ? result.path : file;
      const paper = button("cvPaper", "", e => toggle(index, e.shiftKey));
      paper.setAttribute("aria-label", file);
      paper.setAttribute("aria-pressed", chosen.has(file));
      const item = items.get(file);
      item.replaceChildren(paper, el("div", "cvCaption", result?.ok ? "✓ " : "", link(path)));
      if (result && !result.ok) {
        const said = el("small", "cvError", result.summary || result.message || w.failed);       // the short sentence; the whole message under the pointer
        said.title = result.message || ""; item.append(said);
      }
      if (result?.renamed) item.append(el("small", "dim", w.taken.replace("{name}", name(result.original))));
      preview(paper, path, ctx, result?.ok && file);
    }

    function folders() {
      const seen = new Map();
      for (const [file, item] of items) {
        item.querySelector(".cvFolder")?.remove();
        const path = results.get(file)?.ok ? results.get(file).path : file;
        const key = name(path).toLowerCase();
        if (!seen.has(key)) seen.set(key, []);
        seen.get(key).push([path, item]);
      }
      for (const group of seen.values()) if (group.length > 1) {
        for (const [path, item] of group) {
          const folder = path.split("/").slice(0, -1).join("/") || w.root;
          item.append(el("small", "cvFolder", w.from.replace("{folder}", folder)));
        }
      }
    }

    function showFiles(paths) {
      offerUndo([]); status.title = "";
      files = paths;
      source = paths[0]; selected = null; anchor = null;
      items.clear(); results.clear(); chosen.clear();
      pages.classList.toggle("cvMany", files.length > 1);
      all.hidden = true;
      if (files.length === 1) {
        formats = choices(ctx.formats, source);
        status.replaceChildren(w.one);
        pages.replaceChildren(card(source));
        draw();
        return;
      }
      pages.replaceChildren();
      files.forEach((file, index) => {
        const item = el("div", "cvItem");
        items.set(file, item);
        pages.append(item);
        paint(file, index);
      });
      folders(); selection();
    }

    function remember(f) {
      counts[f.id] = (counts[f.id] || 0) + 1;
      api.store.set("convertCounts", counts);
      selected = f.id;
      draw();
    }

    async function runMany(f) {
      const paths = targets(files, chosen);
      stopping = false;
      stop.hidden = stop.disabled = false;
      stop.textContent = w.stop;
      all.hidden = true;
      pages.inert = true;
      const ids = [];
      let done = 0;
      try {
        const summary = await batch(paths, f, ctx.build, () => stopping, (file, result) => {
          const item = items.get(file);
          item.classList.toggle("cvWorking", !result);
          if (!result) {
            status.textContent = w.progress.replace("{n}", done).replace("{total}", paths.length).replace("{format}", title(f));
            return;
          }
          done++;
          if (result.undo) ids.push(result.undo);
          results.set(file, result);
          paint(file, files.indexOf(file));
          folders();
        });
        const parts = [summary.remaining ? w.stopped : "", w.made.replace("{n}", summary.made)];
        if (summary.failed) parts.push(w.errors.replace("{n}", summary.failed));
        status.textContent = parts.filter(Boolean).join(" · ");
        offerUndo(ids);
        if (summary.made) remember(f);
      } finally {
        pages.inert = false;
        all.hidden = !chosen.size;
        stop.hidden = true;
      }
    }
    tab.ondragover = e => {
      if (dragged && !running) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; }
    };
    tab.ondrop = e => {
      if (!dragged || running || e.dataTransfer.getData("application/x-colophon-project") !== dragged) return;
      e.preventDefault();
      if (!files.includes(dragged)) showFiles([...files, dragged]);
      dragged = null;
    };
    tab.dispose = () => { stopping = true; observer?.disconnect(); tab.remove(); };
    tab.choose = (path, tree) => {
      if (running) return;
      if (choices(ctx.formats, path).length) return showFiles([path]);
      if (source) return;
      status.replaceChildren(w.pick);
      pages.replaceChildren(el("div", "cvPick", ...tree.filter(n => choices(ctx.formats, n.name).length)
        .map(n => button("cvName", n.name, () => showFiles([n.name])))));
    };
    return tab;
  }
  const api = { panel, binary, choices, row, make, draggable, batch, targets };
  if (typeof module !== "undefined") module.exports = api;
  else root.AppConvert = api;
})(globalThis);
