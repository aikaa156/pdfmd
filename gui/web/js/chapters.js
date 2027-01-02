// The visible numbers, keyboard order, drag order and export use one list.
window.AppChapters = { start({ w, el, button, status, busy, refresh }) {
  let joined = false, files = [], drag = null;
  const menu = el("div", "");
  menu.setAttribute("role", "menu");
  const trigger = button("", w.each, () => {
    if (busy()) return;
    toggle(menu.hidden);
    if (!menu.hidden) menu.querySelector("[aria-checked=true]").focus();
  });
  trigger.setAttribute("aria-haspopup", "menu");
  const box = el("div", "cvOrder", trigger, menu);
  status.after(box);
  function toggle(open) {
    menu.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
  }
  const options = [w.each, w.together].map((label, i) => {
    const option = button("", label, () => {
      if (busy()) return;
      joined = !!i;
      refresh(files, true);
      trigger.focus();
    });
    option.setAttribute("role", "menuitemradio");
    return option;
  });
  menu.append(...options, el("small", "", w.orderHint));
  box.onfocusout = e => { if (!box.contains(e.relatedTarget)) toggle(false); };
  menu.onkeydown = e => {
    if (e.key === "Escape") { toggle(false); trigger.focus(); }
    else if (["ArrowUp","ArrowDown"].includes(e.key)) options.find(o => o !== e.target)?.focus();
    else return;
    e.preventDefault(); e.stopPropagation();
  };
  function move(from, to) {
    if (busy() || !joined || from === to || from < 0 || to < 0 || to >= files.length) return;
    const next = files.slice();
    next.splice(to, 0, ...next.splice(from, 1));
    refresh(next, true);
  }
  function reset(keep = false) { toggle(false); box.hidden = true; drag = null; if (!keep) joined = false; }
  reset();
  return { reset, active: () => joined && !box.hidden,
    update(all, selected, items, allowed) {
      files = all;
      box.hidden = !allowed || selected.length < 2 || !selected.every(name => /\.md$/i.test(name));
      if (box.hidden) joined = false;
      trigger.textContent = joined ? w.together : w.each;
      options.forEach((o, i) => o.setAttribute("aria-checked", String(joined === !!i)));
      for (const [name, item] of items) {
        item.querySelector(".cvNumber")?.remove();
        const card = item.querySelector(".cvPaper"), n = selected.indexOf(name);
        card.draggable = joined && n >= 0;
        card.ondragstart = card.ondragover = card.ondrop = card.onkeydown = null;
        if (!card.draggable) continue;
        item.append(el("span", "cvNumber", String(n + 1)));
        const i = files.indexOf(name);
        card.ondragstart = e => { drag = i; e.dataTransfer.setData("application/x-colophon-chapter", String(i)); };
        card.ondragend = () => { drag = null; };
        card.ondragover = e => { if (drag !== null) e.preventDefault(); };
        card.ondrop = e => {
          if (drag === null) return;
          e.preventDefault(); e.stopPropagation();
          move(drag, i); drag = null;
        };
        card.onkeydown = e => {
          if (!e.altKey || !/^Arrow(Left|Right|Up|Down)$/.test(e.key)) return;
          e.preventDefault(); e.stopPropagation();
          const target = selected[n + (/Left|Up/.test(e.key) ? -1 : 1)];
          if (target) move(i, files.indexOf(target));
          items.get(name)?.querySelector(".cvPaper").focus();
        };
      }
    }
  };
} };
