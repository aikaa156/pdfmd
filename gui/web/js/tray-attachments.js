// Embedded names are untrusted. Only a user click starts a download.
function trayAttachments({ view, model, docs, words, el, button, draw, cancel }) {
  const dialog = el("dialog", "ptDetails ptAttachments");
  dialog.setAttribute("aria-label", words.attach);
  const urls = [], pick = el("input", ""), added = el("ul", "");
  const pending = new Map();
  dialog.onclose = () => {
    for (const url of urls) URL.revokeObjectURL(url);
    dialog.remove();
  };
  dialog.append(el("h3", "", words.attach));
  const files = new Set(model.affected().flat().filter(p => !p.blank).map(p => p.file));
  for (const file of files) {
    const doc = docs.get(file), list = el("div", "");
    dialog.append(list);
    doc.pdf.getAttachments().then(items => {
      if (!dialog.open || !items) return;
      list.append(el("strong", "", doc.name));
      for (const item of Object.values(items)) {
        const name = item.filename.split(/[\\/]/).pop().replace(/[<>:"|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]/g, "_").replace(/[. ]+$/, "") || "attachment";
        const link = el("a", "", name);
        link.download = name;
        link.href = URL.createObjectURL(new Blob([item.content], { type: "application/octet-stream" }));
        urls.push(link.href);
        list.append(link);
      }
    }).catch(() => { list.textContent = words.readFailed; });
  }
  const apply = button("cvSave", words.apply, () => {
    model.attach(Object.fromEntries(pending));
    dialog.close();
    draw();
  });
  apply.disabled = true;
  pick.type = "file"; pick.multiple = true;
  pick.setAttribute("aria-label", words.addFiles);
  pick.onchange = async () => {
    apply.disabled = pick.disabled = true;
    try {
      for (const file of pick.files) {
        const data = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(",")[1]);
          reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        let name = file.name, n = 2;
        while (pending.has(name)) name = n++ + "-" + file.name;
        pending.set(name, data);
        added.append(el("li", "", name));
      }
    } catch { added.append(el("li", "", words.readFailed)); }
    pick.value = "";
    pick.disabled = false;
    apply.disabled = !pending.size;
  };
  dialog.append(el("p", "", words.adding), pick, added, button("cvAction", cancel, () => dialog.close()), apply);
  view.append(dialog);
  dialog.showModal();
}
