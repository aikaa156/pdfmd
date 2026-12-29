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
    for (let n = 1; ; n++) {
      const output = stem + (n === 1 ? "" : "-" + n) + "." + format.extension;
      if (output.toLowerCase() === file.toLowerCase()) continue;
      const result = await build({ file, format: format.id, output, replace: false });
      if (result.code === "exists" || result.code === "output_is_source") continue;
      return { ...result, path: result.outputs?.[0] || output, renamed: n > 1 };
    }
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
  async function preview(box, path, ctx) {
    try {
      if (/\.pdf$/i.test(path)) {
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
        const text = ctx.text(path) ?? (await ctx.api.readFile(path)).text;
        box.replaceChildren(el("pre", "", text));
      }
    } catch { box.replaceChildren(el("span", "dim", ctx.words.noPreview)); }
  }

  function panel(ctx) {
    const { api, words: w } = ctx;
    const status = el("div", "cvStatus"), pages = el("div", "cvPages"), bar = el("div", "cvBar");
    const tab = el("section", "convertTab", status, pages, bar);
    status.setAttribute("role", "status");
    const stars = api.store.get("convertStars", ["pdf", "docx", "md", "txt", "html"]);
    const counts = api.store.get("convertCounts", {});
    const link = path => button("cvName", name(path), () => ctx.open(path));
    let source, formats, running = false, selected;
    function card(path, renamed) {
      const paper = el("div", "cvPaper");
      const page = el("div", "cvPage", paper, link(path), el("small", "", renamed ? w.taken : ""));
      preview(paper, path, ctx);
      return page;
    }
    async function run(f) {
      if (running) return;
      running = true;
      status.replaceChildren(w.running);
      bar.inert = true;
      try {
        const result = await make(source, f, ctx.build);
        if (!result.ok) throw Error(result.message || result.summary || w.failed);
        counts[f.id] = (counts[f.id] || 0) + 1;
        api.store.set("convertCounts", counts);
        selected = f.id;
        pages.replaceChildren(card(source), card(result.path, result.renamed));
        status.replaceChildren("✓ ", link(result.path), " " + w.saved);
        draw();
      } catch (e) { status.replaceChildren(e.message); }
      finally { running = false; bar.inert = false; }
    }
    const title = f => w.titles[f.id] || f.title.replace(/ \(\.[^)]+\)$/, "");
    function draw() {
      const strip = el("div", "cvStrip");
      row(formats, stars, counts, ctx.limit()).forEach((ids, i) => {
        if (!ids.length) return;
        const group = el("div", "cvGroup", el("small", "", i ? w.used : "★ " + w.starred));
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
    }
    function show(path) {
      source = path; selected = null;
      formats = choices(ctx.formats, source);
      status.replaceChildren(w.one);
      pages.replaceChildren(card(path));
      draw();
    }
    tab.choose = (path, tree) => {
      if (running) return;
      if (choices(ctx.formats, path).length) return show(path);
      if (source) return;
      status.replaceChildren(w.pick);
      pages.replaceChildren(el("div", "cvPick", ...tree.filter(n => choices(ctx.formats, n.name).length)
        .map(n => button("cvName", n.name, () => show(n.name)))));
    };
    return tab;
  }
  const api = { panel, binary, choices, row, make };
  if (typeof module !== "undefined") module.exports = api;
  else root.AppConvert = api;
})(globalThis);
