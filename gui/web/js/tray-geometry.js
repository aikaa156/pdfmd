// PDF.js supplies unrotated pixel bounds. The writer uses the same fractions.
const trayPaper = { A4: [210, 297], Letter: [612, 792] };
async function trayBounds(page, pixels) {
  const bounds = page.getViewport({ scale: 1, rotation: 0 });
  const viewport = page.getViewport({ scale: 1 / Math.max(1, Math.max(bounds.width, bounds.height) / (pixels > 0 ? pixels : 1024)), rotation: 0 });
  const canvas = document.createElement("canvas"), ctx = canvas.getContext("2d");
  const width = canvas.width = Math.ceil(viewport.width), height = canvas.height = Math.ceil(viewport.height);
  await page.render({ canvasContext: ctx, viewport }).promise;
  const data = ctx.getImageData(0, 0, width, height).data;
  let l = width, top = height, r = 0, bottom = 0;
  for (let y = 0, i = 0; y < height; y++) {
    for (let x = 0; x < width; x++, i += 4) {
      if (!data[i + 3] || (data[i] === 255 && data[i + 1] === 255 && data[i + 2] === 255)) continue;
      l = Math.min(l, x); r = Math.max(r, x + 1);
      top = Math.min(top, y); bottom = Math.max(bottom, y + 1);
    }
  }
  if (!r || (!l && !top && r === width && bottom === height)) return null;
  return [l / viewport.width, top / viewport.height, Math.min(1, r / viewport.width), Math.min(1, bottom / viewport.height)];
}

function trayPreview(canvas, geometry, rotation) {
  if (!geometry) return canvas;
  let [x, y, r, b] = geometry.crop || [0, 0, 1, 1];
  for (let i = 0; i < rotation; i += 90) [x, y, r, b] = [1 - b, x, 1 - y, r];
  const w = canvas.width * (r - x), h = canvas.height * (b - y);
  const result = document.createElement("canvas"), ctx = result.getContext("2d");
  const [pw, ph] = trayPaper[geometry.paper] || [w, h];
  const scale = Math.max(canvas.width, canvas.height) / Math.max(pw, ph);
  result.width = Math.ceil(pw * scale); result.height = Math.ceil(ph * scale);
  const k = Math.min(result.width / w, result.height / h);
  ctx.fillStyle = "white";
  ctx.fillRect(0, 0, result.width, result.height);
  ctx.drawImage(canvas, canvas.width * x, canvas.height * y, w, h,
    (result.width - w * k) / 2, (result.height - h * k) / 2, w * k, h * k);
  return result;
}

function trayGeometry(crop, { view, model, docs, words, el, button, draw, cancel, cropPixels }) {
  const dialog = el("dialog", "ptDetails"), paper = el("select", ""), note = el("p", "");
  note.setAttribute("role", "status");
  const title = crop ? words.crop : words.size;
  dialog.setAttribute("aria-label", title);
  dialog.onclose = () => dialog.remove();
  dialog.append(el("h3", "", title));
  for (const key of Object.keys(trayPaper)) paper.append(el("option", "", key));
  if (crop) note.textContent = words.cropHint;
  else dialog.append(el("label", "", words.paper, paper));
  const apply = button("cvSave", words.apply, async () => {
    apply.disabled = paper.disabled = true;
    const changes = new Map();
    try {
      for (const p of model.pages().filter(model.chosen)) {
        if (!dialog.open) return;
        const page = await docs.get(p.file).pdf.getPage(p.index + 1);
        if (!crop) {
          if (!p.blank && (await page.getAnnotations()).length) {
            note.textContent = words.annotations;
            return;
          }
          changes.set(p.id, { paper: paper.value });
        } else if (!p.blank) {
          const box = await trayBounds(page, cropPixels);
          if (box) changes.set(p.id, { crop: box });
        }
      }
      if (!dialog.open) return;
      if (!changes.size) { note.textContent = words.noMargins; return; }
      model.geometry(changes);
      dialog.close();
      draw();
    } catch { note.textContent = words.geometryError; }
    finally { apply.disabled = paper.disabled = false; }
  });
  dialog.append(note, button("cvAction", cancel, () => dialog.close()), apply);
  view.append(dialog);
  dialog.showModal();
}
