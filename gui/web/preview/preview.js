// THE PREVIEW AT THE SPACE BAR (Finder's Quick Look; gui/mac/Preview hands it a file). The text as it will look, and its source with the editor's colours, one at a time, with a
// switch; a file that is not Markdown has its source only. An `.mdz` is shown by its first file. The program around the page sets
//   window.PREVIEW = {name, text, problem: a sentence that stands there instead of a text, pictures: true when it answers for them (see `fill`), cut: true when the file goes on, table: syntax/syntaxes.json, themes: {NAME: a .cottheme file}, defaults: defaults.json, settings: what the person has set}
// before the page loads. `ready` is called when the first view stands.
(function () {
  "use strict";
  const given = window.PREVIEW || { name: "", text: "", table: { roles: [], syntaxes: {} }, themes: {}, defaults: {}, settings: {} }, $ = id => document.getElementById(id);
  const setting = key => { const v = given.settings[key]; return v === undefined || v === null || v === "" ? given.defaults[key] : String(v); };
  const number = (key, least) => { const v = parseFloat(setting(key)); return Number.isFinite(v) && v >= least ? v : parseFloat(given.defaults[key]); };
  const root = document.documentElement.style, HEX = /^#[0-9a-f]{6}$/i;

  // a theme file's colour as CotEditor shows it: the same numbers as `shown` in tools/sync_syntax_fixture.py and `parseThemeHex` in the Mac's Theme.swift
  function shown(code) {
    const l = [1, 3, 5].map(i => (parseInt(code.slice(i, i + 2), 16) / 255) ** 1.8);
    return "#" + [[1.0252, -0.0265, 0.0013], [0.0194, 0.9480, 0.0326], [-0.0018, -0.0014, 1.0032]].map(r => {
      const v = Math.min(1, Math.max(0, r[0] * l[0] + r[1] * l[1] + r[2] * l[2]));
      return Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055)).toString(16).padStart(2, "0");
    }).join("");
  }
  function look() {
    const themes = {}, sheet = document.createElement("style");
    for (const [name, file] of Object.entries(given.themes)) themes[name] = Object.fromEntries(Object.entries(file).filter(([, e]) => e && HEX.test(e.color || "") && !e.usesSystemSetting).map(([k, e]) => [k, shown(e.color)]));
    document.documentElement.dataset.look = "";
    const both = { light: AppColours.resolve(given.table, themes, setting, false), dark: AppColours.resolve(given.table, themes, setting, true) };
    const vars = c => `color-scheme: ${c.dark ? "dark" : "light"};`, pane = c => `#source, pre { ${vars(c)} ${c.text ? "" : "--ed-fg: var(--fg);"} }`;
    let css = AppColours.css(given.table, both) + `${pane(both.light)} @media (prefers-color-scheme: dark) { ${pane(both.dark)} }`;
    const ground = setting("previewBackground"), own = ground.split(",").map(s => s.trim());
    const at = (light, dark) => { css += `:root { ${light} } @media (prefers-color-scheme: dark) { :root { ${dark} } }`; };
    const paper = (bg, dark, fg) => `--bg: ${bg}; --fg: ${fg || (dark ? "#e8e8ea" : "#1d1d1f")}; ` + (dark ? "--dim: #a0a0a6; --line: #ffffff2e; --soft: #ffffff14; --accent: #6cb0ff; --mark: #6b5a12; color-scheme: dark;" : "--dim: #6e6e73; --line: #0000002a; --soft: #0000000d; --accent: #0a60c2; --mark: #fff0a8; color-scheme: light;");
    const deep = hex => { const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)); return .2126 * r + .7152 * g + .0722 * b < 128; };
    if (ground === "theme" && both.light.background && both.dark.background) at(paper(both.light.background, both.light.dark, both.light.text), paper(both.dark.background, both.dark.dark, both.dark.text));
    else if (own.length <= 2 && own.every(h => HEX.test(h))) at(paper(own[0], deep(own[0])), paper(own[1] || own[0], deep(own[1] || own[0])));
    sheet.textContent = css; document.head.append(sheet);
    const family = setting("previewFont"), quoted = f => `"${f.replace(/["\\\n;{}]/g, "")}"`, after = getComputedStyle(document.documentElement);
    if (family === "serif") root.setProperty("--font", 'ui-serif, "New York", "Iowan Old Style", Cambria, Georgia, serif'); else if (family !== "sans") root.setProperty("--font", quoted(family) + ", " + after.getPropertyValue("--font"));
    root.setProperty("--mono", quoted(setting("fontName")) + ", " + after.getPropertyValue("--mono"));
    root.setProperty("--size", number("previewSize", 1) + "px"); root.setProperty("--source", number("previewSourceSize", 1) + "px"); root.setProperty("--lead", number("previewLineHeight", .5));
    const width = number("previewWidth", 0); root.setProperty("--width", width ? width + "px" : "100vw");
  }

  const table = SyntaxEngine.compile(given.table), ending = (/\.([^.\/]*)$/.exec(given.name.toLowerCase()) || ["", ""])[1];
  // the table takes an ending it does not know for Markdown; here only Markdown's other endings are, and the rest (JSON, Typst, Lua, CSL ...) is source without colours
  const known = Object.values(given.table.syntaxes).some(s => (s.extensions || []).includes(ending)) || /^(?:|mkdn?|mdwn|mdtxt|mdtext|markdn|rmd)$/.test(ending);
  const syntax = known ? SyntaxEngine.syntaxFor(given.table, given.name) : "", markdown = syntax === "markdown" && !given.problem;
  const esc = s => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  function coloured(text, name) {
    if (!name || !table.syntaxes[name]) return esc(text);
    let html = "", at = 0;
    for (const [from, to, role] of SyntaxEngine.runs(table, name, text)) { html += esc(text.slice(at, from)) + `<span class="syn-${role}">${esc(text.slice(from, to))}</span>`; at = to; }
    return html + esc(text.slice(at));
  }
  const pictures = [];
  let filled = Promise.resolve();
  /** The boxes of the pictures that the program can give become pictures: the page has no file and no address, only what the program answers (data:). What it does not give, or the page cannot read, stays a box. */
  async function fill() {
    const boxes = [...document.querySelectorAll("#preview [data-picture]")], asked = pictures.map(p => ({ to: p.to, exact: p.exact }));
    const got = boxes.length ? await window.webkit.messageHandlers.pictures.postMessage(asked) : [];
    await Promise.all(boxes.map(box => new Promise(done => {
      const n = +box.dataset.picture, image = new Image(), words = document.createElement("span"); if (!got[n]) return done();
      for (let x = (box.querySelector("br") || box.lastChild).nextSibling; x; x = x.nextSibling) words.append(x.cloneNode(true));
      image.alt = words.textContent; image.title = box.childNodes[1].textContent.trim(); image.style.width = pictures[n].width;
      image.onload = () => {
        const beside = [...box.parentNode.childNodes].some(x => x !== box && (x.nodeType === 3 ? x.textContent.trim() : /^(?:SPAN|A|EM|STRONG|CODE|SUB|SUP|MARK|DEL)$/.test(x.nodeName) && !x.classList.contains("picture")));
        box.replaceChildren(image); box.classList.add("shown");
        if (words.firstChild && !beside && !box.closest("p, th, td, dt, h1, h2, h3, h4, h5, h6")) { words.className = "caption"; box.append(words); }      // alone in its place a picture has its words below, as in the document
        done();
      };
      image.onerror = done; image.src = got[n];
    })));
  }
  const more = given.cut ? '<p class="more">The file goes on; the preview stops here (Settings &gt; Space Bar).</p>' : "", made = {};
  const make = {
    source() { if (given.problem) return `<p class="problem">${esc(given.problem)}</p>`; return `<pre><code>${coloured(given.text, syntax)}</code></pre>${more}`; },
    preview() {
      const text = given.text.replace(/^\ufeff/, "").replace(/\r\n?/g, "\n"), end = SyntaxEngine.frontMatterEnd(table, "markdown", text), front = text.slice(0, end).trim();
      const body = PreviewMarkdown.render(text.slice(end), { breaks: setting("previewBreaks") === "1", tabWidth: number("tabWidth", 1), pictures: given.pictures ? pictures : undefined, math: PreviewMath.mathml, code: (source, language) => coloured(source, table.languages[language]) });
      const said = front.split("\n").slice(1, -1).join("\n");
      return `<div class="page">${said.trim() && setting("previewMetadata") === "1" ? `<pre class="front" title="Metadata"><code>${coloured(said, "yaml")}</code></pre>` : ""}${body}${more}</div>`;
    },
  };
  function show(view) {
    if (!markdown) view = "source";
    const other = view === "preview" ? "source" : "preview", from = $(other), to = $(view), part = from.hidden ? 0 : from.scrollTop / Math.max(1, from.scrollHeight - from.clientHeight);
    if (!made[view]) { to.innerHTML = make[view](); made[view] = true; if (view === "preview" && given.pictures) filled = fill().catch(() => {}); }
    from.hidden = true; to.hidden = false; to.scrollTop = part * (to.scrollHeight - to.clientHeight);      // the same place in the other view, as near as it goes
    for (const b of $("switch").children) { const on = b.dataset.view === view; b.setAttribute("aria-checked", on); b.tabIndex = on ? 0 : -1; }
  }

  look();
  $("switch").hidden = !markdown;
  $("switch").addEventListener("mousedown", e => { const b = e.target.closest("button"); if (b) show(b.dataset.view); });
  $("switch").addEventListener("click", e => { const b = e.target.closest("button"); if (b) show(b.dataset.view); });
  $("switch").addEventListener("keydown", e => { if (["ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"].includes(e.key)) { const v = e.key === "ArrowLeft" || e.key === "ArrowUp" ? "preview" : "source"; show(v); $("switch").querySelector(`[data-view=${v}]`).focus(); e.preventDefault(); } });
  show(markdown && setting("previewFirst") !== "source" ? "preview" : "source");
  // the pictures stand, or have taken a second: a bound for a picture that takes long, no setting (one that blocks the page is ended by the program, `previewSeconds`), since the window comes up all the same and the picture when it is there
  const stands = () => Promise.race([filled, new Promise(done => setTimeout(done, 1000))]);
  window.PreviewPage = { show, stands, state: () => ({ view: $("preview").hidden ? "source" : "preview", switch: !$("switch").hidden, blocks: document.querySelectorAll("#preview .page > *").length, pictures: document.querySelectorAll("#preview img").length, spans: document.querySelectorAll("#source span").length, syntax }) };
})();
