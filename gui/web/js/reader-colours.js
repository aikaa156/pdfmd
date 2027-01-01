// The chosen colour and the editable row are independent preferences.
function readerColours({ words, store, setting, put, el, pipette }) {
  const w = words.colour, library = words.colourLibrary;
  AppColour.configure(w);
  const rows = {};
  const valid = hex => /^#[0-9a-f]{6}$/i.test(hex);
  const rowKey = prefix => "set." + prefix + "Colors";
  const persist = prefix => store.set(rowKey(prefix), rows[prefix].join(", "));
  for (const prefix of ["pdfPen", "pdfHighlight", "pdfText"]) {
    const defaults = prefix === "pdfHighlight" ? "#ffd60a,#7ee08a,#7cc4ff,#ff9ccb" : "#1d1d1f,#d92d20,#1668dc,#1b8a3a";
    const load = raw => [...new Set(String(raw).toLowerCase().split(/[,\s]+/).filter(valid))];
    const list = load(store.get(rowKey(prefix), defaults));
    rows[prefix] = list.length ? list : load(defaults);
    const old = setting(prefix + "Custom");
    if (valid(old)) {
      if (!rows[prefix].includes(old.toLowerCase())) rows[prefix].push(old.toLowerCase());
      persist(prefix);
      if (load(store.get(rowKey(prefix), "")).includes(old.toLowerCase())) store.set("reader." + prefix + "Custom", undefined);
    }
  }
  function colours(prefix) {
    const current = setting(prefix + "Colors"), row = rows[prefix];
    return row.includes(current) ? row : [...row, current];
  }
  function field(prefix, title, refresh) {
    const section = el("div", "readerColours"), line = el("div", "readerColourLine");
    const key = prefix + "Colors", code = el("input", ""), chip = el("button", "");
    const minus = el("button", "", "−"), plus = el("button", "", "+");
    const row = rows[prefix];
    let picker;
    const dots = el("div", "readerColourRow");
    function paintRow() {
      dots.replaceChildren();
      for (const hex of row) {
        const dot = el("button", "readerTint");
        dot.title = hex;
        dot.setAttribute("aria-label", title + " " + hex);
        dot.setAttribute("aria-pressed", String(hex === setting(key)));
        dot.style.background = hex;
        dot.onclick = () => {
          choose(hex);
          picker?.set(hex);
          dots.children[row.indexOf(hex)]?.focus();
        };
        dots.append(dot);
      }
    }
    for (const [b, label] of [[chip, w.choose], [minus, w.removeRow], [plus, w.addRow], [code, title]]) {
      b.title = label;
      b.setAttribute("aria-label", label);
    }
    function preview(hex) {
      chip.style.background = hex;
      code.value = hex.slice(1).toUpperCase();
      code.setAttribute("aria-invalid", "false");
    }
    function choose(hex) {
      put(key, hex);
      preview(hex);
      minus.disabled = row.length <= 1 || !row.includes(hex);
      plus.disabled = row.includes(hex);
      paintRow();
      refresh();
    }
    plus.onclick = () => {
      const value = setting(key);
      if (!row.includes(value)) row.push(value);
      persist(prefix); choose(value);
    };
    minus.onclick = () => {
      const i = row.indexOf(setting(key));
      if (row.length <= 1 || i < 0) return;
      row.splice(i, 1);
      persist(prefix);
      choose(row[Math.min(i, row.length - 1)]);
      picker?.set(setting(key));
    };
    chip.onclick = () => {
      if (!picker) {
        picker = AppColour.picker({ value: setting(key), lang: "en", library, store, pipette, input: preview, done: choose });
        section.append(picker.box);
      } else picker.box.hidden = !picker.box.hidden;
      chip.setAttribute("aria-expanded", String(!picker.box.hidden));
    };
    chip.setAttribute("aria-expanded", "false");
    code.spellcheck = false;
    code.onfocus = () => code.select();
    code.oninput = () => {
      const hex = AppColour.read(code.value, library.colours);
      code.setAttribute("aria-invalid", String(!hex));
      if (hex && /^#?[0-9a-f]{6}$/i.test(code.value)) {
        choose(hex.toLowerCase());
        picker?.set(hex);
      }
    };
    code.onkeydown = e => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      const hex = AppColour.read(code.value, library.colours, AppColour.cssColour);
      if (hex) { choose(hex.toLowerCase()); picker?.set(hex); code.select(); }
    };
    code.onblur = () => preview(setting(key));
    line.append(chip, code, minus, plus);
    paintRow();
    section.append(dots, line);
    preview(setting(key));
    minus.disabled = row.length <= 1 || !row.includes(setting(key));
    plus.disabled = row.includes(setting(key));
    return section;
  }
  return { colours, field };
}
