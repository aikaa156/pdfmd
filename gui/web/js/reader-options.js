// Both the toolbar and the side pens open this box. Each tool keeps three sizes.
function readerOptions({ tool, params, el, setting, defaults, store, put, palette, tintTools, controls, t, locale, words }) {
  const pen = tool === "pen", text = tool === "text", erase = tool === "eraser";
  const kind = text ? "Text" : pen ? "Pen" : erase ? "Eraser" : "Highlighter";
  const prefix = "pdf" + (tool === "highlight" ? "Highlight" : kind);
  const sizeKey = prefix + (text || erase ? "Size" : "Width");
  const sizesKey = "reader." + prefix + "Sizes";
  const presets = pen ? [1.4, 2.6, 4.4] : text ? [10, 14, 24] : erase ? [8, 16, 32] : [6, 12, 24];
  const sizes = store.get(sizesKey, presets.slice());
  let slot = sizes.indexOf(setting(sizeKey));
  if (slot < 0) { slot = 1; sizes[slot] = setting(sizeKey); }
  const top = el("div", "optionTop"), quick = el("div", "readerQuick"), dots = el("div", "readerColourRow");
  const widths = el("div", "optionSizes"), more = el("button", "optionExpand", "☷");
  const preview = el("canvas", "optionSample"), fields = el("div", "optionFields");
  const reset = el("button", "optionReset", t(words.reset));
  more.innerHTML = '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M1 4h8m3 0h3M1 11h3m3 0h8"/><circle cx="10.5" cy="4" r="1.6"/><circle cx="5.5" cy="11" r="1.6"/></svg>';
  more.title = t("Tool options"); more.setAttribute("aria-label", more.title);
  if (!erase) quick.append(dots);
  quick.append(widths); top.append(quick, preview);
  params.append(top, fields);
  params.dataset.kind = tool;
  const active = () => erase ? "#656565" : setting(prefix + "Colors");
  function sample(hex = active()) {
    const ctx = preview.getContext("2d");
    const w = 128, h = erase ? 30 : dots.childElementCount > 4 ? 92 : 64;
    preview.width = w * 2; preview.height = h * 2;
    ctx.scale(2, 2); ctx.fillStyle = "white"; ctx.fillRect(0, 0, w, h);
    const size = setting(sizeKey);
    if (pen) {
      ctx.strokeStyle = "#bec9e2";
      ctx.lineWidth = 0.7;
      for (let n = 10; n < w; n += 14) {
        ctx.beginPath(); ctx.moveTo(n,0); ctx.lineTo(n,h); ctx.moveTo(0,n); ctx.lineTo(w,n); ctx.stroke();
      }
    }
    ctx.strokeStyle = ctx.fillStyle = hex;
    ctx.globalAlpha = erase ? 1 : setting(prefix + "Opacity") / 100;
    if (text) {
      ctx.font = size + 'pt "' + setting("pdfTextFont") + '"';
      ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(words.sample, w/2, h/2, w-8);
    } else if (tool === "highlight") {
      ctx.fillRect(12, h/2-size/2, 104, size);
      ctx.globalAlpha = 1; ctx.fillStyle = "black"; ctx.font = "16px serif";
      ctx.fillText(t(kind), 20, h/2+5, 88);
    } else {
      ctx.lineWidth = erase ? 2 : size; ctx.lineCap = "round";
      ctx.beginPath(); ctx.moveTo(22,h/2); ctx.bezierCurveTo(44,h/2-25,48,h/2+26,66,h/2);
      ctx.bezierCurveTo(86,h/2-26,92,h/2+27,106,h/2); ctx.stroke();
      if (erase) {
        ctx.beginPath(); ctx.arc(80,h/2,size/2,0,2*Math.PI); ctx.fillStyle = "white"; ctx.fill(); ctx.stroke();
      }
    }
  }
  function title(name) { return locale() === "en" ? kind + " " + name.toLowerCase() : t(kind) + " — " + t(name); }
  function repaint() {
    tintTools();
    params.style.setProperty("--ink", active());
    dots.replaceChildren();
    if (!erase) palette.colours(prefix).forEach((hex, i) => {
      const dot = el("button", "dot"), chip = el("i", "");
      dot.title = hex; chip.style.background = hex; dot.append(chip);
      dot.setAttribute("aria-label", t(kind) + " " + hex);
      dot.setAttribute("aria-pressed", String(hex === active()));
      dot.onclick = () => {
        if (hex === active()) params.expand(true);
        else field.select(hex);
        dots.children[i]?.focus();
      };
      const move = (from, to) => {
        palette.move(prefix, from, to); repaint(); dots.children[to]?.focus();
      };
      dot.draggable = true;
      const type = "application/x-colophon-swatch";
      dot.ondragstart = e => e.dataTransfer.setData(type, String(i));
      dot.ondragover = e => { if (e.dataTransfer.types.includes(type)) e.preventDefault(); };
      dot.ondrop = e => {
        if (!e.dataTransfer.types.includes(type)) return;
        e.preventDefault(); move(Number(e.dataTransfer.getData(type)), i);
      };
      dot.onkeydown = e => {
        if (e.altKey && ["ArrowLeft", "ArrowRight"].includes(e.key)) {
          e.preventDefault(); move(i, i + (e.key === "ArrowLeft" ? -1 : 1));
        }
      };
      dots.append(dot);
    });
    for (const [i, b] of [...widths.querySelectorAll(".wid")].entries()) {
      b.title = t(kind) + " " + sizes[i] + " pt";
      b.setAttribute("aria-label", b.title); b.setAttribute("aria-pressed", String(i === slot));
    }
    reset.hidden = !Object.keys(defaults).some(k => k.startsWith(prefix) && setting(k) !== defaults[k])
      && sizes.every((v, i) => v === presets[i]);
    sample();
  }
  for (let i = 0; i < 3; i++) {
    const b = el("button", "wid", text ? "A" : erase ? "○" : pen ? "∿" : "▰");
    b.style.fontSize = (text ? 10 + 4*i : 14 + 5*i) + "px";
    if (pen) b.innerHTML = '<svg width="22" height="14" viewBox="0 0 22 14"><path d="M3 8Q6 1 10 7T19 6" fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="' + (1 + i * 1.4) + '"/></svg>';
    b.onclick = () => { slot = i; put(sizeKey, sizes[i]); syncSize(); repaint(); };
    widths.append(b);
  }
  widths.append(more);
  params.expand = open => {
    store.set("reader.optionsExpanded", open);
    params.classList.toggle("expanded", open);
    fields.hidden = preview.hidden = !open;
    more.setAttribute("aria-expanded", String(open));
    if (!open) field?.closePicker();
  };
  more.onclick = () => params.expand(fields.hidden);
  const field = erase ? null : palette.field(prefix, title("Colour"), repaint);
  if (field) {
    field.onpreview = sample;
    field.querySelector(".readerColourLine").prepend(el("span", "", t("Colour")));
    fields.append(field);
  }
  if (text) {
    const row = el("label", "optionRow"), fonts = el("input", ""), list = el("datalist", "");
    list.id = "readerFonts";
    for (const family of ["Arial","Georgia","Times New Roman","Verdana","Courier New","Segoe UI","Noto Sans","DejaVu Sans"])
      list.append(new Option(family, family));
    fonts.value = setting("pdfTextFont"); fonts.maxLength = 128;
    fonts.setAttribute("aria-label", t("Font family")); fonts.setAttribute("list", list.id);
    const warning = el("small", "optionWarning", words.missing);
    async function check() {
      warning.hidden = true;
      const family = setting("pdfTextFont");
      await document.fonts.load('16px "' + family + '"').catch(() => []);
      if (!warning.isConnected || family !== setting("pdfTextFont")) return;
      sample();
      if (family === "DejaVu Sans") return;
      const ctx = preview.getContext("2d"), letters = "ӘҒҚҢӨҰҮҺІәғқңөұүһі";
      const measure = fallback => {
        ctx.font = '16px "' + setting("pdfTextFont") + '", ' + fallback;
        return ctx.measureText(letters).width;
      };
      warning.hidden = measure("serif") === measure("monospace");
    }
    fonts.onchange = () => {
      const name = fonts.value.replace(/["\\]/g, "").trim();
      if (name) put("pdfTextFont", name);
      fonts.value = setting("pdfTextFont"); check(); repaint();
    };
    row.append(el("span", "", t("Font")), fonts, list); fields.append(row, warning); check();
  }
  function number(transparency) {
    const label = transparency ? words.transparency : text || erase ? words.size : "Width";
    const row = el("div", "optionRow"), slider = el("input", ""), num = el("input", "");
    row.append(el("span", "", t(label)), slider, num, el("small", "", transparency ? "%" : "pt"));
    fields.append(row);
    const min = transparency ? 0 : text ? 10 : 1, max = transparency ? 99 : text ? 36 : 60;
    const curved = !transparency && !text;
    num.type = "number"; num.min = min; num.max = max; num.step = pen && !transparency ? 0.1 : 1;
    slider.className = transparency ? "fade" : "thickness";
    slider.type = "range"; slider.min = curved ? 0 : min; slider.max = curved ? 1000 : max;
    const name = text && !transparency ? t("Font size") : title(label);
    num.setAttribute("aria-label", name); slider.setAttribute("aria-label", name + " " + t("slider"));
    function sync() {
      const v = transparency ? 100 - setting(prefix + "Opacity") : setting(sizeKey);
      num.value = v;
      slider.value = !curved ? v : v <= 10 ? (v - 1) * 500 / 9 : 500 + (v - 10) * 10;
      slider.setAttribute("aria-valuetext", v + (transparency ? "%" : " pt"));
    }
    function change(value) {
      if (transparency) put(prefix + "Opacity", 100 - value);
      else { sizes[slot] = value; store.set(sizesKey, sizes); put(sizeKey, value); }
      sync(); repaint();
    }
    slider.oninput = () => {
      const v = +slider.value, n = !curved ? v : v <= 500 ? 1 + v * 9 / 500 : 10 + (v - 500) / 10;
      change(Number((Math.round(n / +num.step) * +num.step).toFixed(1)));
    };
    num.oninput = () => { if (num.value && num.validity.valid) change(+num.value); };
    num.onblur = sync; sync();
    return sync;
  }
  const syncSize = number(false);
  if (!erase) number(true);
  fields.append(reset);
  reset.onclick = () => {
    for (const [key, value] of Object.entries(defaults)) if (key.startsWith(prefix)) put(key, value);
    store.set(sizesKey, undefined); controls(tool);
  };
  repaint();
  params.expand(store.get("reader.optionsExpanded", false));
}
