// The same transparent artwork supplies the preview and the exported image.
function layerPreview(canvas, page) {
  const ctx = canvas.getContext("2d");
  for (const kind of ["letter", "mark"]) {
    const image = page[kind]?.canvas;
    if (!image) continue;
    const k = Math.min(canvas.width / image.width, canvas.height / image.height);
    const w = image.width * k, h = image.height * k;
    ctx.globalCompositeOperation = kind === "letter" ? "destination-over" : "source-over";
    ctx.drawImage(image, (canvas.width - w) / 2, (canvas.height - h) / 2, w, h);
  }
  ctx.globalCompositeOperation = "destination-over";
  ctx.fillStyle = "white";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  return canvas;
}

function layerPayload(row, words) {
  const layers = {};
  for (const kind of ["letter", "mark"]) {
    const art = row.find(p => p[kind])?.[kind];
    if (!art) continue;
    if (row.some(p => p[kind] && p[kind] !== art)) throw Error(words.mixed);
    const { canvas } = art;
    const bytes = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
    let binary = "";
    for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
    layers[kind] = [canvas.width, canvas.height, btoa(binary), row.flatMap((p, i) => p[kind] ? [i] : [])];
  }
  return layers;
}

function trayLayer(kind, { view, model, words, el, button, draw, cancel }) {
  const mark = kind === "mark", dialog = el("dialog", "ptDetails");
  const input = el("input", ""), pick = el("input", ""), alpha = el("input", ""), pixels = el("input", "");
  const note = el("p", "", words.raster);
  note.setAttribute("role", "status");
  dialog.setAttribute("aria-label", words[kind]);
  dialog.onclose = () => dialog.remove();
  dialog.append(el("h3", "", words[kind]));
  if (mark) dialog.append(el("label", "", words.markText, input));
  pick.type = "file"; pick.accept = mark ? "image/jpeg,image/png" : "application/pdf";
  alpha.type = pixels.type = "number";
  alpha.min = pixels.min = 1; alpha.max = 100; alpha.value = mark ? 25 : 100;
  pixels.value = 1024;
  alpha.required = pixels.required = true;
  dialog.append(el("label", "", mark ? words.picture : words.backgroundPdf, pick),
    el("label", "", words.opacity, alpha), el("label", "", words.pixels, pixels), note);
  const apply = button("cvSave", words.apply, async () => {
    const file = pick.files[0];
    if (!alpha.reportValidity() || !pixels.reportValidity()) return;
    if (!file && (!mark || !input.value.trim())) { (mark ? input : pick).focus(); return; }
    apply.disabled = true;
    const canvas = el("canvas", ""), ctx = canvas.getContext("2d");
    const size = pixels.valueAsNumber, opacity = alpha.valueAsNumber / 100;
    let task, image;
    try {
      if (file && !mark) {
        const pdf = await AppPdf.load();
        task = pdf.getDocument({ data: await file.arrayBuffer(), isEvalSupported: false });
        const first = await (await task.promise).getPage(1);
        const box = first.getViewport({ scale: 1 });
        const viewport = first.getViewport({ scale: size / Math.max(box.width, box.height) });
        canvas.width = Math.ceil(viewport.width); canvas.height = Math.ceil(viewport.height);
        await first.render({ canvasContext: ctx, viewport, background: "rgba(0,0,0,0)" }).promise;
        ctx.globalCompositeOperation = "destination-in";
        ctx.globalAlpha = opacity;
        ctx.fillRect(0, 0, canvas.width, canvas.height);
      } else if (file) {
        image = await createImageBitmap(file);
        const k = size / Math.max(image.width, image.height);
        canvas.width = Math.ceil(k * image.width); canvas.height = Math.ceil(k * image.height);
        ctx.globalAlpha = opacity;
        ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
      } else {
        canvas.width = canvas.height = size;
        ctx.globalAlpha = opacity;
        ctx.translate(size / 2, size / 2);
        ctx.rotate(-Math.PI / 4);
        ctx.font = "bold " + size / 6 + "px system-ui";
        ctx.textAlign = "center"; ctx.textBaseline = "middle";
        ctx.fillText(input.value, 0, 0, size);
      }
      if (!dialog.open) return;
      model.layer(kind, { canvas, id: crypto.randomUUID() });
      dialog.close();
      draw();
    } catch { note.textContent = words.badArt; }
    finally { image?.close(); task?.destroy().catch(() => {}); apply.disabled = false; }
  });
  dialog.append(button("cvAction", cancel, () => dialog.close()), apply);
  view.append(dialog);
  dialog.showModal();
}
