// Show local file information as text. Never interpret metadata as markup.
function trayDetails(inspect, { view, model, docs, words, el, button, draw, cancel }) {
  const dialog = el("dialog", "ptDetails");
  const heading = inspect ? words.details : words.labels;
  dialog.setAttribute("aria-label", heading);
  dialog.onclose = () => dialog.remove();
  dialog.append(el("h3", "", heading));
  const rows = model.affected();
  const apply = button("cvSave", inspect ? words.removeDetails : words.apply, () => {
    if (inspect) model.hide();
    else model.labels(front.valueAsNumber, prefix.value);
    dialog.close();
    draw();
  });
  const front = el("input", ""), prefix = el("input", "");
  if (inspect) {
    const files = new Set(rows.flat().filter(p => !p.blank).map(p => p.file));
    for (const file of files) {
      const doc = docs.get(file), list = el("dl", "");
      dialog.append(el("strong", "", doc.name), list);
      doc.pdf.getMetadata().then(({ info }) => {
        for (const [key, label] of Object.entries(words.fields)) {
          if (info[key]) list.append(el("dt", "", label), el("dd", "", String(info[key])));
        }
        if (!list.children.length) list.textContent = words.missing;
      }).catch(() => { list.textContent = words.missing; });
    }
    dialog.append(el("p", "", words.scope));
  } else {
    front.type = "number"; front.min = 0; front.max = Math.min(...rows.map(row => row.length));
    front.value = 0; front.required = true;
    front.oninput = () => { apply.disabled = !front.validity.valid; };
    dialog.append(el("label", "", words.front, front), el("label", "", words.prefix, prefix));
  }
  dialog.append(button("cvAction", cancel, () => dialog.close()), apply);
  view.append(dialog);
  dialog.showModal();
}
