// Read the PDF canvas before CSS dimming, and the stored colour before opacity.
async function readerPipette(viewer, box, params, words) {
  const previous = document.activeElement;
  const make = (tag, cls, text = "") => Object.assign(document.createElement(tag), { className: cls, textContent: text });
  const bar = make("div", "chint"), glass = make("div", "cglass"), canvas = make("canvas", "");
  const label = make("div", "ctag"), cancel = make("button", "cb", "×");
  cancel.title = "Esc";
  label.setAttribute("role", "status");
  bar.append(make("span", "", words.press));
  const n = 11, cell = 9, half = Math.floor(n / 2);
  canvas.width = canvas.height = n * cell;
  glass.append(canvas, label);
  const ctx = canvas.getContext("2d");
  const bounds = box.getBoundingClientRect();
  let x = bounds.left + bounds.width / 2, y = bounds.top + bounds.height / 2, hex;
  function show() {
    const sample = viewer.sample(x, y);
    glass.hidden = !sample;
    hex = null;
    if (!sample) return;
    const pixels = sample.canvas.getContext("2d").getImageData(sample.x - half, sample.y - half, n, n).data;
    for (let i = 0; i < n * n; i++) {
      const rgb = pixels.slice(i * 4, i * 4 + 3);
      const colour = sample.pixel(i % n - half, Math.floor(i / n) - half) || AppColour.toHex(Array.from(rgb));
      if (i === half * n + half) hex = sample.mark?.toUpperCase() || colour;
      ctx.fillStyle = i === half * n + half ? hex : colour;
      ctx.fillRect(i % n * cell, Math.floor(i / n) * cell, cell, cell);
    }
    for (const [colour, width] of [["white", 3], ["black", 1]]) {
      ctx.lineWidth = width; ctx.strokeStyle = colour;
      ctx.strokeRect(half * cell, half * cell, cell, cell);
    }
    glass.style.left = x + "px"; glass.style.top = y + "px";
    const chip = make("i", "");
    chip.style.background = hex;
    label.replaceChildren(chip, hex.slice(1));
    if (sample.mark) label.append(make("small", "", words.mark));
  }
  params.hidden = true;
  try {
    return await new Promise(resolve => {
      const controller = new AbortController();
      const listen = (event, handler) => window.addEventListener(event, handler, { capture: true, signal: controller.signal });
      function finish(value) {
        controller.abort();
        resolve(value);
      }
      if (typeof window.EyeDropper === "function") {
        const screen = make("button", "", words.screen);
        screen.onclick = async () => {
          try { finish((await new EyeDropper().open({ signal: controller.signal })).sRGBHex.toUpperCase()); }
          catch { finish(null); }
        };
        bar.append(screen);
      }
      cancel.onclick = () => finish(null);
      bar.append(cancel); box.append(bar); document.body.append(glass);
      bar.style.top = box.querySelector(".pdfBar").getBoundingClientRect().bottom - bounds.top + 10 + "px";
      document.documentElement.classList.add("cpicking");
      listen("pointermove", e => { x = e.clientX; y = e.clientY; show(); });
      listen("pointerdown", e => {
        if (bar.contains(e.target)) return;
        e.preventDefault(); e.stopImmediatePropagation();
        x = e.clientX; y = e.clientY; show();
        if (hex) finish(hex);
      });
      listen("keydown", e => {
        const step = e.shiftKey ? 10 : 1;
        const direction = { ArrowLeft: [-step,0], ArrowRight: [step,0], ArrowUp: [0,-step], ArrowDown: [0,step] }[e.key];
        if (e.key === "Tab" || (bar.contains(e.target) && e.key === "Enter")) return;
        e.preventDefault(); e.stopImmediatePropagation();
        if (direction) {
          x = Math.max(0, Math.min(innerWidth - 1, x + direction[0]));
          y = Math.max(0, Math.min(innerHeight - 1, y + direction[1]));
          show();
        } else if (e.key === "Escape") finish(null);
        else if (e.key === "Enter") finish(hex);
      });
      show();
    });
  } finally {
    glass.remove(); bar.remove(); params.hidden = false;
    document.documentElement.classList.remove("cpicking");
    previous?.focus();
  }
}
