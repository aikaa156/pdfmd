// Adapted from the Colophon colour draft for issue 53. See tests/colour.cjs.
// the second half is the picker itself. It knows no tool and no setting: whoever opens it hands over the colour, a place to keep things and what to call.
(function (root) {
  "use strict";
  function configure(english) {
    const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));

    // ---- codes ----
    const toRgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
    const toHex = rgb => "#" + rgb.map(v => Math.round(clamp(v, 0, 255)).toString(16).padStart(2, "0")).join("").toUpperCase();
    function toHsv(hex) {
      const [r, g, b] = toRgb(hex).map(v => v / 255), max = Math.max(r, g, b), d = max - Math.min(r, g, b);
      const h = !d ? 0 : max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
      return { h: h * 60, s: max ? d / max : 0, v: max };
    }
    function fromHsv({ h, s, v }) { const f = n => { const k = (n + h / 60) % 6; return 255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1))); }; return toHex([f(5), f(3), f(1)]); }
    // Without a colour profile: the plain sum, in whole per cent. It says how the ink is shared out, not how it will look on paper.
    function toCmyk(hex) { const c = toRgb(hex).map(v => v / 255), k = 1 - Math.max(...c); return [...c.map(v => k === 1 ? 0 : (1 - v - k) / (1 - k)), k].map(v => Math.round(v * 100)); }
    const fromCmyk = ([c, m, y, k]) => toHex([c, m, y].map(v => 255 * (1 - clamp(v / 100)) * (1 - clamp(k / 100))));

    // ---- OKLCH, in which equal steps look equal: for the grid, the names and "nearest" ----
    const line = v => (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4), bent = v => (v <= .0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - .055);
    function toLab(hex) {
      const [r, g, b] = toRgb(hex).map(v => line(v / 255));
      const l = Math.cbrt(.4122214708 * r + .5363325363 * g + .0514459929 * b), m = Math.cbrt(.2119034982 * r + .6806995451 * g + .1073969566 * b), s = Math.cbrt(.0883024619 * r + .2817188376 * g + .6299787005 * b);
      return [.2104542553 * l + .793617785 * m - .0040720468 * s, 1.9779984951 * l - 2.428592205 * m + .4505937099 * s, .0259040371 * l + .7827717662 * m - .808675766 * s];
    }
    const toLch = hex => { const [l, a, b] = toLab(hex); return { l, c: Math.hypot(a, b), h: (Math.atan2(b, a) * 180 / Math.PI + 360) % 360 }; };
    function lchRaw({ l, c, h }) {
      const a = c * Math.cos(h * Math.PI / 180), b = c * Math.sin(h * Math.PI / 180);
      const L = (l + .3963377774 * a + .2158037573 * b) ** 3, M = (l - .1055613458 * a - .0638541728 * b) ** 3, S = (l - .0894841775 * a - 1.291485548 * b) ** 3;
      return [4.0767416621 * L - 3.3077115913 * M + .2309699292 * S, -1.2684380046 * L + 2.6097574011 * M - .3413193965 * S, -.0041960863 * L - .7034186147 * M + 1.707614701 * S];
    }
    const fits = (lch, slack = .0005) => lchRaw(lch).every(v => v > -slack && v < 1 + slack);
    function mostChroma(l, h) { let a = 0, b = .4; for (let i = 0; i < 18; i++) { const c = (a + b) / 2; if (fits({ l, c, h })) a = c; else b = c; } return a; }
    const fromLch = lch => toHex(lchRaw(fits(lch, .004) ? lch : { ...lch, c: Math.min(lch.c, mostChroma(lch.l, lch.h)) }).map(v => bent(clamp(v)) * 255));
    const far = (a, b) => { const x = toLab(a), y = toLab(b); return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]); };

    // The grid: greys on top, then twelve hues, each from its lightest tint through its strongest colour to its darkest shade.
    const HUES = [29, 50, 72, 107, 128, 143, 175, 215, 258, 285, 312, 352];
    function grid(tints = [.2, .45, .72], shades = [.78, .58, .38]) {
      const greys = HUES.map((_, i) => fromLch({ l: i === HUES.length - 1 ? 0 : 1 - i * .083, c: 0, h: 0 }));
      const columns = HUES.map(h => {
        let top = { l: 0, c: 0 }; for (let l = .3; l < .98; l += .01) { const c = mostChroma(l, h); if (c > top.c) top = { l, c }; }
        return [...tints.map(t => ({ l: .97 + (top.l - .97) * t, c: top.c * t * 1.05, h })), { ...top, h }, ...shades.map(t => ({ l: top.l * t + .06, c: top.c * t * 1.08, h }))].map(fromLch);
      });
      return [greys, ...columns[0].map((_, r) => columns.map(c => c[r]))];
    }

    // ---- words ----
    const WORDS = { en: english };
    // What a colour is called when nobody has named it: a family and how light it is.
    function family(hex) {
      const { l, c, h } = toLch(hex);
      if (l < .2) return ["black", 0]; if (c < .025) return l > .97 ? ["white", 0] : ["grey", l < .45 ? -1 : l > .8 ? 1 : 0];
      if (h >= 45 && h < 118 && c < .1) return l > .72 ? ["beige", l > .93 ? 1 : 0] : ["brown", l < .45 ? -1 : 0];
      if ((h < 10 || h >= 325) && l < .5) return [h < 10 || h >= 350 ? "red" : "violet", -1];
      const f = h < 10 || h >= 335 ? "pink" : h < 38 ? (l > .72 ? "pink" : "red") : h < 82 ? (l < .62 ? "brown" : "orange") : h < 115 ? (l < .55 ? "brown" : "yellow") : h < 168 ? "green" : h < 215 ? "teal" : h < 278 ? "blue" : "violet";
      const [low, high] = { yellow: [.7, .955], orange: [.62, .85], teal: [.5, .82], green: [.5, .84], blue: [.42, .7], violet: [.4, .7], pink: [.55, .82], red: [.45, .7], brown: [.38, .7] }[f];
      return [f, l < low ? -1 : l > high ? 1 : 0];
    }
    function name(hex, lang) { const w = WORDS[lang], [f, d] = family(hex), n = w.fam[f]; if (f === "blue" && d > 0 && w.lightBlue) return w.lightBlue; return !d ? n : (d < 0 ? w.dark : w.light) + (w.joined ? "" : " ") + n; }

    const plain = s => s.toLowerCase().normalize("NFC").replace(/[^\p{L}\p{N}#]+/gu, " ").trim();
    const stem = w => w;
    const SHADE = [["dark", "deep"], ["light", "pale", "pastel"]];
    const FAMILY = Object.fromEntries(Object.keys(WORDS.en.fam).map(f => [f, Object.values(WORDS).flatMap(w => plain(w.fam[f]).split(" ").map(stem))]));
    FAMILY.grey.push("gray"); FAMILY.violet.push("purple", "lilac"); FAMILY.teal.push("turquoise", "aqua");
    // Every word of the question must fit: a name or a keyword in any of the languages, a family ("blue") or a shade ("dark").
    function search(question, list) {
      const words = plain(question).split(" ").filter(Boolean).map(stem); if (!words.length) return list;
      return list.map(item => {
        const names = plain([item.name, item.en?.[0], item.ru?.[0], item.kk?.[0]].filter(Boolean).join(" ")).split(" "), more = plain([item.en?.[1], item.ru?.[1], item.kk?.[1]].filter(Boolean).join(" ")).split(" "), [f, d] = family(item.hex);
        let points = 0;
        for (const w of words) {
          const sky = false, shade = SHADE.findIndex(s => s.some(x => w.startsWith(x)));
          const p = names.some(n => n.startsWith(w)) ? 4 : w.length > 1 && more.some(n => n.startsWith(w)) ? 3 : sky ? (f === "blue" && toLch(item.hex).l > .62 ? 2 : 0) : FAMILY[f].some(x => x.startsWith(w) && w.length > 1) ? 2 : shade >= 0 && Math.sign(shade - .5) === d ? 1 : 0;
          if (!p) return null; points += p;
        }
        return { item, points };
      }).filter(Boolean).sort((a, b) => b.points - a.points).map(x => x.item);
    }
    // Whatever a person types or pastes: 7A3CC8, #abc, 122 60 200, rgb(…), c39 m70 y0 k22, a name of the list, anything CSS knows. null = no colour.
    function read(text, list = [], css) {
      const t = text.trim().toLowerCase(), hex = /^#?([0-9a-f]{6}|[0-9a-f]{3})$/.exec(t);
      if (hex) return "#" + (hex[1].length === 3 ? [...hex[1]].map(c => c + c).join("") : hex[1]).toUpperCase();
      const fields = t.replace(/^(rgb|cmyk)\s*/, "").replace(/^\(/, "").replace(/\)$/, "")
        .replace(/[cmykrgb]:?\s*(?=\d)/g, " ").split(/[\s,;/]+/).filter(Boolean);
      const bare = fields.every(field => /^\d+(?:\.\d+)?%?$/.test(field));
      const n = fields.map(parseFloat);
      if (bare && n.length === 4 && !/^rgb/.test(t) && n.every(v => v <= 100)) return fromCmyk(n);
      if (bare && n.length === 3 && !/%/.test(t) && n.every(v => v <= 255)) return toHex(n);
      const own = list.find(i => [i.name, i.en?.[0], i.ru?.[0], i.kk?.[0]].some(x => x && plain(x) === plain(t))); if (own) return own.hex;
      return css ? css(t) : null;
    }
    Object.assign(root.AppColour, { configure, toRgb, toHex, toHsv, fromHsv, toCmyk, fromCmyk, toLch, fromLch, far, grid, family, name, search, read, WORDS });
    if (typeof document === "undefined") return;

    // ==== the picker ====
    const cssColour = t => { if (!CSS.supports("color", t) || /^(currentcolor|inherit|initial|unset|transparent)$/.test(t)) return null; const c = document.createElement("canvas"); c.width = c.height = 1; const x = c.getContext("2d"); x.fillStyle = t; x.fillRect(0, 0, 1, 1); return toHex([...x.getImageData(0, 0, 1, 1).data].slice(0, 3)); };
    const ICON = { pipette: '<path d="M9.5 4.5l2-2a1.4 1.4 0 0 1 2 2l-2 2M8.25 4.75l3 3M10 6l-5.750 5.750L2.500 13.500l.5-2.750L8.500 5.250"/>', star: '<path d="M8 2.200l1.780 3.660 4.020.560-2.920 2.810.710 3.990L8 11.310l-3.590 1.910.710-3.990L2.200 6.420l4.020-.560z"/>', search: '<circle cx="7" cy="7" r="4.250"/><path d="M10.200 10.200L14 14"/>', right: '<path d="M6.500 4.500L10 8l-3.500 3.500"/>', down: '<path d="M4.500 6.500L8 10l3.500-3.500"/>', close: '<path d="M4.500 4.500l7 7M11.500 4.500l-7 7"/>' };
    const icon = (n, cls = "") => `<svg class="ci ${cls}" viewBox="0 0 16 16" aria-hidden="true">${ICON[n]}</svg>`;
    const el = (tag, props = {}, ...kids) => { const e = document.createElement(tag); for (const [k, v] of Object.entries(props)) k === "aria" ? Object.entries(v).forEach(([a, x]) => e.setAttribute(a === "role" ? a : "aria-" + a, x)) : k === "style" ? e.style.cssText = v : e[k] = v; e.append(...kids); return e; };
    let gridOnce;

    /* o = { value, lang, library: {colours, sets}, store: {get(key, default), set(key, value)}, input(hex) while choosing, done(hex) when settled, pipette() | null }.
       In and out, and in the store, a colour is "#7a3cc8" as everywhere in Colophon; only on the screen it is 7A3CC8. Saved ones: [{colour, name?}], the newest first; no name = none given. */
    function picker(o) {
      const W = WORDS[o.lang], store = o.store, all = o.library.colours.map(c => ({ ...c, label: c[o.lang][0] }));
      let value = o.value.toUpperCase(), hsv = toHsv(value), typed = null, view = store.get("colours.view", "grid"), kind = store.get("colours.code", "rgb"), question = "";
      if (!["grid", "exact", "library"].includes(view)) view = "grid";
      if (!["rgb", "cmyk"].includes(kind)) kind = "rgb";
      const validSaved = () => {
        const items = store.get("colours.saved", []);
        return Array.isArray(items) ? items.filter(c => /^#[a-f0-9]{6}$/i.test(c?.colour) && (!c.name || typeof c.name === "string")) : [];
      };
      const saved = () => validSaved().map(c => ({ hex: c.colour.toUpperCase(), ...(c.name ? { name: c.name } : {}) })), write = l => store.set("colours.saved", l.map(c => ({ colour: c.hex.toLowerCase(), ...(c.name ? { name: c.name } : {}) }))), titleOf = c => c.name || nearest(c.hex);
      // "Cherry" where the list has that very colour, else what it looks like
      const nearest = hex => all.find(c => c.hex === hex)?.label || name(hex, o.lang).replace(/^./, x => x.toUpperCase());
      const box = el("div", { className: "clr" });
      function set(hex, settled = true, from = "") { value = hex; if (from !== "hsv") { const n = toHsv(hex); hsv = { h: n.s && n.v ? n.h : hsv.h, s: n.v ? n.s : hsv.s, v: n.v }; } if (from !== "cmyk") typed = null; const out = hex.toLowerCase(); o.input(out); if (settled) o.done?.(out); paint(); }

      // --- which way of choosing, and the pipette
      const views = el("div", { className: "cviews", aria: { role: "tablist" } }), body = el("div", { className: "cbody" });
      for (const v of ["grid", "exact", "library"]) views.append(el("button", { type: "button", textContent: W[v], onclick: () => { view = v; store.set("colours.view", v); build(); }, aria: { role: "tab" } }));
      views.onkeydown = e => { const i = [...views.children].indexOf(document.activeElement), d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (d && views.children[i + d]) { views.children[i + d].focus(); views.children[i + d].click(); } };
      const pip = o.pipette ? el("button", { type: "button", className: "cb", title: W.pipette, innerHTML: icon("pipette"), onclick: async () => { const hex = await o.pipette(); if (hex) set(hex); }, aria: { label: W.pipette } }) : "";

      // --- my colours
      const mine = el("div", { className: "cmine" });
      const swatch = (c, title) => { const b = el("button", { type: "button", className: "cdot", title, onclick: () => set(c), aria: { label: title } }, el("i", { style: "background:" + c })); b.dataset.hex = c; return b; };
      const toggle = () => { const l = saved(); write(l.some(c => c.hex === value) ? l.filter(c => c.hex !== value) : [{ hex: value }, ...l]); if (view === "library") build(); else paint(); };
      function paintMine() {
        const l = saved(), on = l.some(c => c.hex === value), room = o.savedInRow || 7;
        mine.replaceChildren(el("button", { type: "button", className: "cb cstar" + (on ? " on" : ""), title: on ? W.drop : W.keep, innerHTML: icon("star"), onclick: toggle, aria: { pressed: on, label: on ? W.drop : W.keep } }));
        if (!l.length) mine.append(el("span", { className: "cdim", textContent: W.empty }));
        l.slice(0, room).forEach(c => mine.append(swatch(c.hex, titleOf(c) + ", " + c.hex.slice(1))));
        if (l.length > room) mine.append(el("button", { type: "button", className: "cb cmore", title: W.more, innerHTML: icon("right"), onclick: () => { view = "library"; question = ""; build(); }, aria: { label: W.more } }));
      }

      // --- the three ways
      const draw = {
        grid() {
          const rows = gridOnce ||= grid(), g = el("div", { className: "cgrid", aria: { role: "grid", label: W.grid } });
          rows.forEach((row, r) => { const line = el("div", { className: "crow", aria: { role: "row" } }); row.forEach((c, i) => { const n = name(c, o.lang); const b = el("button", { type: "button", style: "background:" + c, title: n + ", " + c.slice(1), tabIndex: -1, onclick: () => set(c), aria: { role: "gridcell", label: n + ", " + c.slice(1) } }); b.dataset.hex = c; line.append(b); }); g.append(line); });
          g.onkeydown = e => { const cells = [...g.querySelectorAll("button")], i = cells.indexOf(document.activeElement), d = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: 12, ArrowUp: -12 }[e.key]; if (d && cells[i + d]) { e.preventDefault(); cells.forEach(c => c.tabIndex = -1); cells[i + d].tabIndex = 0; cells[i + d].focus(); } };
          body.append(g);
        },
        exact() {
          const field = el("div", { className: "cfield", tabIndex: 0, aria: { role: "slider", label: W.field, valuemin: 0, valuemax: 100 } }, el("i")), hue = el("div", { className: "chue", tabIndex: 0, aria: { role: "slider", label: W.hue, valuemin: 0, valuemax: 360 } }, el("i"));
          const drag = (e, at) => { e.preventDefault(); const t = e.currentTarget; t.focus(); t.setPointerCapture(e.pointerId); const go = (x, end) => { const r = t.getBoundingClientRect(); at(clamp((x.clientX - r.left) / r.width), clamp((x.clientY - r.top) / r.height)); set(fromHsv(hsv), end, "hsv"); }; go(e, false); t.onpointermove = x => go(x, false); t.onpointerup = x => { go(x, true); t.onpointermove = t.onpointerup = null; }; };
          field.onpointerdown = e => drag(e, (x, y) => { hsv.s = x; hsv.v = 1 - y; }); hue.onpointerdown = e => drag(e, x => { hsv.h = Math.min(359.9, x * 360); });
          const keys = (t, f) => { t.onkeydown = e => { const s = e.shiftKey ? 10 : 1, d = { ArrowRight: [s, 0], ArrowLeft: [-s, 0], ArrowUp: [0, s], ArrowDown: [0, -s] }[e.key]; if (d) { e.preventDefault(); f(...d); set(fromHsv(hsv), true, "hsv"); } }; };
          keys(field, (x, y) => { hsv.s = clamp(hsv.s + x / 100); hsv.v = clamp(hsv.v + y / 100); }); keys(hue, (x, y) => { hsv.h = clamp(hsv.h + x + y, 0, 359); });
          const pick = el("button", { type: "button", className: "ckind", title: W.code, onclick: () => { kind = kind === "rgb" ? "cmyk" : "rgb"; store.set("colours.code", kind); build(); body.querySelector(".ckind").focus(); }, aria: { label: W.code + ": " + kind.toUpperCase() }, innerHTML: kind.toUpperCase() + icon("down") });
          const boxes = [...(kind === "rgb" ? "RGB" : "CMYK")].map((l, i) => el("label", {}, l, el("input", { inputMode: "numeric", autocomplete: "off", onfocus: e => e.target.select(), oninput: () => { const v = boxes.map(b => parseInt(b.lastChild.value, 10)); if (v.some(isNaN)) return; if (kind === "rgb") { if (v.every(x => x <= 255)) set(toHex(v)); } else if (v.every(x => x <= 100)) { typed = v; set(fromCmyk(v), true, "cmyk"); } },
            onkeydown: e => { const d = { ArrowUp: 1, ArrowDown: -1 }[e.key]; if (d) { e.preventDefault(); e.target.value = clamp((+e.target.value || 0) + d * (e.shiftKey ? 10 : 1), 0, kind === "rgb" ? 255 : 100); e.target.oninput(); } } })));
          body.append(field, hue, el("div", { className: "ccodes " + kind }, pick, ...boxes), el("div", { className: "cdim csay" }));
        },
        library() {
          const find = el("input", { type: "text", value: question, placeholder: W.find, spellcheck: false, aria: { label: W.find } }), list = el("div", { className: "clist", aria: { role: "listbox", label: W.library } });
          const row = (c, own) => {
            const b = el("div", { className: "cline", tabIndex: -1, onclick: () => set(c.hex), aria: { role: "option", selected: c.hex === value } }, el("i", { style: "background:" + c.hex }), el("span", { textContent: c.label || titleOf(c) }), el("small", { textContent: c.hex.slice(1) })); b.dataset.hex = c.hex;
            if (own) { b.oncontextmenu = e => { e.preventDefault(); menu(b, c); }; b.onkeydown = e => { if (e.key === "F2") rename(b, c); if (e.key === "Delete") { write(saved().filter(x => x.hex !== c.hex)); build(); } }; } return b; };
          const head = (t, title = "") => el("div", { className: "chead", textContent: t, title }), fill = () => {
            const own = search(question, saved().map(c => ({ ...c, label: titleOf(c) }))), code = question.trim() ? read(question, all, cssColour) : null, sets = question.trim() ? [] : Object.values(o.library.sets);
            let rest = search(question, all).filter(c => !own.some(x => x.hex === c.hex));
            if (code && !rest.some(c => c.hex === code) && !own.some(c => c.hex === code)) rest = [{ hex: code, label: nearest(code) }, ...rest, ...(rest.length ? [] : [...all].sort((a, b) => far(a.hex, code) - far(b.hex, code)).slice(0, 6))];
            list.replaceChildren(...(own.length ? [head(W.saved), ...own.map(c => row(c, true))] : []), ...sets.flatMap(s => [head(s.name[o.lang], s.why?.[o.lang]), el("div", { className: "cset" }, ...s.list.map(c => swatch(c, nearest(c))))]), ...(rest.length ? [question.trim() && !own.length ? "" : head(W.all), ...rest.map(c => row(c))] : own.length ? [] : [el("div", { className: "cdim cnone", textContent: W.none })])); paint(); };
          find.oninput = () => { question = find.value; fill(); list.scrollTop = 0; };
          const step = (e, from) => { const l = [...list.querySelectorAll(".cline")], d = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (d) { e.preventDefault(); (l[from + d] || find).focus(); } if (e.key === "Enter") { e.preventDefault(); l[Math.max(0, from)]?.click(); } };
          find.onkeydown = e => step(e, -1); list.onkeydown = e => { if (e.target.isContentEditable) return; step(e, [...list.querySelectorAll(".cline")].indexOf(document.activeElement)); };
          body.append(el("label", { className: "cfind", innerHTML: icon("search") }, find), list); fill();
        } };
      function rename(b, c) { const s = b.querySelector("span"); s.contentEditable = "plaintext-only"; s.focus(); getSelection().selectAllChildren(s); const end = keep => { s.onblur = s.onkeydown = null; if (keep) { const n = s.textContent.trim(); write(saved().map(x => x.hex === c.hex ? (n && n !== nearest(c.hex) ? { hex: x.hex, name: n } : { hex: x.hex }) : x)); } build(); }; s.onblur = () => end(true); s.onkeydown = e => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); end(true); } if (e.key === "Escape") end(false); }; }
      function menu(b, c) { box.querySelector(".cmenu")?.remove(); const m = el("div", { className: "cmenu", aria: { role: "menu" } }), add = (t, run) => m.append(el("button", { type: "button", textContent: t, onclick: () => { m.remove(); run(); }, aria: { role: "menuitem" } })); add(W.rename, () => rename(b, c)); add(W.copy, () => navigator.clipboard?.writeText(c.hex)); add(W.remove, () => { write(saved().filter(x => x.hex !== c.hex)); build(); }); box.append(m); const r = b.getBoundingClientRect(), p = box.getBoundingClientRect(); m.style.top = r.bottom - p.top - 4 + "px"; m.style.left = "54px"; setTimeout(() => addEventListener("pointerdown", e => { if (!m.contains(e.target)) m.remove(); }, { once: true })); }

      function paint() {
        [...views.children].forEach((b, i) => { const on = ["grid", "exact", "library"][i] === view; b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; });
        const cells = [...body.querySelectorAll(".cgrid button")]; if (cells.length) { cells.forEach(c => { const on = c.dataset.hex === value; c.classList.toggle("on", on); c.style.setProperty("--ring", toLch(c.dataset.hex).l > .7 ? "#1d1d1f" : "#fff"); if (on) { cells.forEach(x => x.tabIndex = -1); c.tabIndex = 0; } }); if (!cells.some(c => c.tabIndex === 0)) cells[0].tabIndex = 0; }
        for (const l of body.querySelectorAll(".cline")) { const on = l.dataset.hex === value; l.classList.toggle("on", on); l.setAttribute("aria-selected", on); }
        const f = body.querySelector(".cfield"), h = body.querySelector(".chue");
        if (f) { const says = nearest(value) + ", " + value.slice(1); f.style.setProperty("--h", fromHsv({ h: hsv.h, s: 1, v: 1 })); f.firstChild.style.cssText = `left:${hsv.s * 100}%;top:${(1 - hsv.v) * 100}%;background:${value}`; f.setAttribute("aria-valuetext", says); f.setAttribute("aria-valuenow", Math.round(hsv.s * 100)); h.firstChild.style.left = hsv.h / 3.6 + "%"; h.setAttribute("aria-valuenow", Math.round(hsv.h)); h.setAttribute("aria-valuetext", says);
          const n = kind === "rgb" ? toRgb(value) : typed || toCmyk(value); body.querySelectorAll(".ccodes input").forEach((i, k) => { if (i !== document.activeElement || +i.value !== n[k]) i.value = n[k]; }); body.querySelector(".csay").textContent = kind === "rgb" ? nearest(value) : W.cmyk; }
        paintMine();
      }
      function build() { body.replaceChildren(); body.className = "cbody " + view; draw[view](); paint(); }
      box.append(el("div", { className: "ctop" }, views, pip), body, mine); build();
      return { box, set: hex => { value = hex.toUpperCase(); hsv = toHsv(value); typed = null; paint(); }, show: v => { view = v; build(); }, ask: q => { view = "library"; question = q; build(); }, menu: i => { const b = body.querySelectorAll(".cline")[i]; menu(b, saved()[i]); }, get value() { return value; } };
    }
    /* The picker by itself, under the field that was pressed (Settings, Convert, an option of a kit). Its first row is the colour and its code; the rest is the same picker.
       It goes above the field where there is no room under it. Esc or a press elsewhere closes it; the colour chosen last stays. */
    function popover(anchor, o) {
      const chip = el("i", { style: "background:" + o.value }), code = el("input", { type: "text", value: o.value.slice(1).toUpperCase(), spellcheck: false, autocomplete: "off", onfocus: e => e.target.select(), aria: { label: o.title } });
      const p = picker({ ...o, input: hex => { chip.style.background = hex; if (document.activeElement !== code) code.value = hex.slice(1).toUpperCase(); o.input(hex); } });
      const row = el("label", { className: "ccode" }, chip, code), top = el("div", { className: "chow" }, el("span", { textContent: o.title }), row), pop = el("div", { className: "cpop clr", aria: { role: "dialog", label: o.title } }, top, p.box);
      code.onkeydown = e => { if (e.key !== "Enter") return; e.preventDefault(); const hex = read(code.value, o.library.colours, cssColour); row.classList.toggle("bad", !hex); if (hex) { p.set(hex); chip.style.background = hex; code.value = hex.slice(1); code.select(); o.input(hex.toLowerCase()); o.done?.(hex.toLowerCase()); } };
      code.onblur = () => { code.value = p.value.slice(1); row.classList.remove("bad"); };
      document.body.append(pop); const a = anchor.getBoundingClientRect(), h = pop.offsetHeight, w = pop.offsetWidth;
      pop.style.left = clamp(a.left + a.width / 2 - w / 2, 8, innerWidth - w - 8) + "px"; pop.style.top = (a.bottom + 6 + h <= innerHeight - 8 ? a.bottom + 6 : Math.max(8, a.top - 6 - h)) + "px";
      const close = () => { pop.remove(); removeEventListener("pointerdown", out, true); removeEventListener("keydown", esc, true); anchor.focus?.(); o.closed?.(); }, out = e => { if (!pop.contains(e.target) && !document.documentElement.classList.contains("cpicking")) close(); }, esc = e => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
      addEventListener("pointerdown", out, true); addEventListener("keydown", esc, true); code.focus(); return { ...p, close, pop };
    }
    function well({ title, value, store, words }) {
      const button = el("button", { type: "button", className: "colourWell", title, aria: { label: title, haspopup: "dialog" } });
      button.setColour = hex => { button.value = hex; button.style.backgroundColor = hex; };
      button.setColour(value);
      button.onclick = () => {
        const original = button.value;
        let settled = original;
        popover(button, {
          value: original, title, store, lang: "en", library: words.colourLibrary,
          input: hex => { button.style.backgroundColor = hex; },
          done: hex => { settled = hex; button.setColour(hex); button.onchange?.(); },
          closed: () => button.setColour(settled)
        });
      };
      return button;
    }
    Object.assign(root.AppColour, { picker, popover, cssColour, well });
  }
  root.AppColour = { configure };
})(typeof window === "undefined" ? globalThis : window);
