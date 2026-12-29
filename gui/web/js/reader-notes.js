// An editor lives in its PDF page. All positions kept outside the DOM are PDF points.
window.readerNotes = function (setting, report, message, t) {
  const unit = 96 / 72;
  let draft = null;
  const measure = document.createElement("canvas").getContext("2d");
  const cleanFont = f => String(f || "DejaVu Sans").replace(/[\x00-\x1f"\\]/g, "").slice(0, 128) || "DejaVu Sans";
  function style(old) {
    return {
      font: cleanFont(old?.font || setting("pdfTextFont")),
      size: old?.size || setting("pdfTextSize") / unit,
      color: old?.color || setting("pdfTextColors"),
      opacity: old?.opacity ?? setting("pdfTextOpacity") / 100
    };
  }

  function wrap(text, face, width) {
    measure.font = face;
    const lines = [];
    for (const paragraph of text.split("\n")) {
      let line = "";
      for (const part of paragraph.match(/\S+|\s+/gu) || []) {
        if (line && measure.measureText(line + part).width > width) {
          lines.push(line); line = "";
        }
        if (measure.measureText(part).width <= width) line += part;
        else for (const c of part) {
          if (line && measure.measureText(line + c).width > width) {
            lines.push(line); line = "";
          }
          line += c;
        }
      }
      lines.push(line);
    }
    return lines;
  }

  function render(note) {
    const {font, size, text, color, quads} = note;
    const [x, y, right, top] = quads[0];
    const w = Math.round((right-x)*4), h = Math.round((top-y)*4);
    if (w < 1 || h < 1 || w > 8192 || h > 8192 || w*h > 16000000) return null;
    const face = size*4 + 'px "' + font + '"';
    const lines = wrap(text, face, w-30);
    const canvas = document.createElement("canvas");
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.font = face; ctx.fillStyle = color;
    lines.forEach((l, i) => ctx.fillText(l, 12, 12 + size*4 + i*size*5.4));
    const pixels = ctx.getImageData(0, 0, w, h).data, stride = Math.ceil(w/8);
    const bits = new Uint8Array(stride*h).fill(255);
    for (let j=0; j<h; j++) for (let k=0; k<w; k++)
      if (pixels[4*(j*w+k)+3] >= 100) bits[j*stride+(k>>3)] &= ~(128 >> (k%8));
    let binary = "";
    for (let i=0; i<bits.length; i+=32768) binary += String.fromCharCode(...bits.subarray(i, i+32768));
    return {...note, lines, pixels:[w,h], image:canvas.toDataURL(), mask:btoa(binary)};
  }

  function edit(p, at, old, done) {
    const frame = document.createElement("div"), input = document.createElement("textarea");
    frame.className = "textEditor";
    input.setAttribute("aria-label", t("Annotation text"));
    input.maxLength = 4000; input.rows = 1; input.spellcheck = false;
    input.value = old?.text || "";
    const [left, bottom, right, top] = p.view.viewBox;
    const box = old?.quads[0];
    let width = box ? box[2]-box[0] : Math.min(right-left, 238/unit);
    let x = box?.[0] ?? Math.max(left, Math.min(right-width, at[0]));
    let y = box?.[3] ?? Math.min(top, Math.max(bottom+26, at[1]));
    let height, changed = false;
    const values = style(old);
    function place() {
      const [a,b,c,d] = p.view.transform, ratio = p.box.getBoundingClientRect().width / p.view.width;
      const [u,v] = p.view.convertToViewportPoint(x,y);
      frame.style.left = u*ratio + "px"; frame.style.top = v*ratio + "px";
      frame.style.transform = "matrix(" + [a,b,-c,-d].map(n => n*ratio/unit).join(",") + ",0,0)";
      frame.style.width = width*unit + "px";
      input.style.fontFamily = '"' + values.font + '"';
      input.style.fontSize = values.size*unit + "px";
      input.style.color = values.color;
      input.style.opacity = values.opacity;
      const lines = wrap(input.value, values.size*4 + 'px "' + values.font + '"', width*4-30);
      height = Math.ceil(8+lines.length*values.size*1.35);
      frame.style.height = height*unit + "px";
    }
    function update() { changed = true; place(); report(); }
    function finish(cancel = false) {
      const text = input.value;
      let mark;
      if (!cancel && changed && text.trim()) {
        const anchor = Math.max(y,bottom+height);
        if (anchor <= top) mark = render({page:p.index, kind:"text", ...values, text,
          quads:[[x,anchor-height,x+width,anchor]]});
        if (!mark) { message("The note does not fit. Shorten it or widen the box."); input.focus(); return false; }
      }
      draft = null; watch.disconnect(); frame.remove();
      done(mark, !cancel && changed && !text.trim() && !!old);
      report(); return true;
    }
    draft = {finish, get dirty() { return changed && (!!old || !!input.value.trim()); },
      change(key,value) {
        if (key === "pdfTextFont") values.font = cleanFont(value);
        else if (key === "pdfTextSize") values.size = value/unit;
        else if (key === "pdfTextColors") values.color = value;
        else if (key === "pdfTextOpacity") values.opacity = value/100;
        else return;
        update();
      }};
    input.oninput = update;
    input.onkeydown = e => {
      if (e.isComposing) return;
      if (e.key === "Escape" || (e.key === "Enter" && (e.ctrlKey || e.metaKey))) {
        e.preventDefault(); e.stopPropagation(); finish(e.key === "Escape");
      } else if (!(e.ctrlKey || e.metaKey) || ["z","y"].includes(AppKeys.letter(e))) e.stopPropagation();
    };
    frame.append(input);
    for (const edge of ["left","right"]) {
      const handle = document.createElement("span");
      handle.className = "noteHandle " + edge;
      handle.onpointerdown = e => {
        e.preventDefault(); handle.setPointerCapture(e.pointerId);
        const startX = x, startRight = x+width;
        const position = e => {
          const r = p.box.getBoundingClientRect();
          return p.view.convertToPdfPoint((e.clientX-r.x)*p.view.width/r.width,(e.clientY-r.y)*p.view.height/r.height)[0];
        };
        const origin = position(e);
        handle.onpointermove = event => {
          const delta = position(event)-origin;
          if (edge === "right") width = Math.min(right-x, Math.max(40,startRight-startX+delta));
          else { x = Math.max(left, Math.min(startRight-40,startX+delta)); width = startRight-x; }
          update();
        };
        handle.onlostpointercapture = () => { handle.onpointermove = null; input.focus(); };
      };
      frame.append(handle);
    }
    frame.onpointerdown = e => e.stopPropagation();
    frame.ondblclick = e => e.stopPropagation();
    const watch = new ResizeObserver(place);
    p.box.append(frame); watch.observe(p.box); place(); input.focus();
  }
  document.addEventListener("pointerdown", e => {
    if (draft && !e.target.closest(".textEditor,.readerParams,.readerQuick,[data-control=options]") && !draft.finish()) {
      e.preventDefault(); e.stopPropagation();
    }
  }, true);
  return {edit, render, finish: () => !draft || draft.finish(), dirty: () => !!draft?.dirty,
    change:(k,v) => draft?.change(k,v)};
};
