// Read the same active shortcuts as the menus each time Help opens.
window.showKeyHelp = function (dialog, el, table, keyLabel, titleOf, words) {
  const list = el("div", { className: "keyHelp", tabIndex: 0 });
  for (const menu of table.menus) {
    const rows = [];
    const moved = window.__colophonKeys ? {} : table.noAppMenu;
    const items = menu.items.filter(id => !moved[id]).concat(Object.keys(moved).filter(id => moved[id] === menu.id));
    for (const id of items) {
      if (id === "-") continue;
      const key = keyLabel(id);
      if (key) rows.push(el("div", { className: "shortcut" }, el("span", {}, titleOf(id)), el("kbd", {}, key)));
    }
    if (rows.length) list.append(el("h3", {}, menu.title), ...rows);
  }
  if (!list.firstChild) list.append(el("p", {}, words.empty));
  const title = titleOf("help.keys");
  list.setAttribute("aria-label", title);
  dialog.replaceChildren(el("h2", {}, title), list,
    el("div", { className: "buttons" }, el("button", { className: "btn", onclick: () => dialog.close() }, words.close)));
  dialog.showModal();
};
