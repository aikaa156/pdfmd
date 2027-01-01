// TOGETHER. The text and the live view beside it scroll as one. A place is a line of the text with a fraction: 12.5 is the middle of line 12, Infinity the end.
// The side that a person moves leads: the one the wheel or the finger is over, the text while its caret moves. The other one follows and never leads back.
// `blocks`: [{node, lines: [first, last]}], the blocks of the view in the order of the document.
(function () {
  "use strict";
  const EDGE = 1;                        // a pixel: positions are rounded
  const atEnd = box => box.scrollTop + box.clientHeight >= box.scrollHeight - EDGE;
  const fits = box => box.scrollHeight <= box.clientHeight + EDGE;

  // Which line stands at which height of the view: [height, line] in the order of the page, both only growing. Between two of them the way is even, so nothing jumps where the text has
  // lines that the view does not show (a comment, the settings at the top) or the view a gap that is no line. A block that stands elsewhere (a footnote) is left out.
  function ways(view, blocks) {
    const zero = view.getBoundingClientRect().top - view.scrollTop, all = [];
    for (const b of blocks) {
      const r = b.node.getBoundingClientRect(), title = !!b.node.closest?.("#title-block-header");
      if (r.height) all.push([r.top - zero, b.lines[0], title], [r.top - zero + r.height, b.lines[1] + 1, title]);
    }
    const out = [[0, 1]];
    for (const p of all.sort((a, b) => a[0] - b[0] || a[1] - b[1])) if (p[1] >= out[out.length - 1][1]) out.push(p);
    // Lines above the first block (the settings of the document) have next to no height in the view: they get what they would have there, at most half a window, or one turn of the wheel would leap over them all.
    // A title drawn from the settings stands above them and has its own line near the start, so the first block of the body is what counts.
    const top = out.find(p => p[1] > 1 && !p[2]), last = out[out.length - 1], room = top ? Math.min(view.clientHeight / 2, (top[1] - 1) * last[0] / last[1]) : 0;
    return top && top[0] < room ? [[0, 1], [room, along(out, room, 0, 1)], ...out.filter(p => p[0] > room)] : out;
  }
  // What belongs to `x` on that way; `from` and `to`: 0 for the height, 1 for the line.
  function along(way, x, from, to) {
    let n = 0; while (n + 1 < way.length && way[n + 1][from] <= x) n++;
    const a = way[n], b = way[n + 1];
    return b ? a[to] + (x - a[from]) / (b[from] - a[from]) * (b[to] - a[to]) : a[to];
  }
  // How near its end a box is: 0 until the last screenful, 1 at the end. The two ends seldom meet by themselves, so the one that follows is drawn to its own over that way.
  function pull(box) {
    const most = box.scrollHeight - box.clientHeight, way = Math.min(box.clientHeight, most / 2);
    return way > 0 ? Math.min(1, Math.max(0, 1 - (most - box.scrollTop) / way)) : 0;
  }

  // The view, moved so that a place is at its top; `drawn`: how far it is drawn to its end.
  function show(view, blocks, place, drawn = 0) {
    if (place === Infinity) { view.scrollTop = view.scrollHeight; return; }
    const y = place <= 1 ? 0 : along(ways(view, blocks), place, 1, 0);
    view.scrollTop = y + Math.max(0, view.scrollHeight - view.clientHeight - y) * drawn;
  }
  // The place that is at the top of the view; null: it has no blocks.
  function placeOf(view, blocks) {
    if (!blocks.length) return null;
    if (view.scrollTop <= 0) return 1;
    return atEnd(view) ? Infinity : along(ways(view, blocks), view.scrollTop, 0, 1);
  }

  // {view, text: the element of the editor, scroller(): what scrolls in it (null: a window beside the page), editor(), blocks(), on(): whether they scroll together now}
  function start({ view, text, scroller = () => null, editor, blocks, on }) {
    let leads = "text", waits = false;
    const follow = () => {
      if (!leads || !on()) return;
      const box = scroller();
      if (leads === "text") { const place = editor().topPlace(); if (place !== null) show(view, blocks(), place, box ? pull(box) : 0); return; }
      const place = fits(view) ? null : placeOf(view, blocks()); if (place === null) return;
      const drawn = pull(view), last = box ? 1 + editor().lineCount() * (1 - box.clientHeight / box.scrollHeight) : place;      // about the line at its top when the text is at its end
      editor().showPlace(place === Infinity ? place : place + Math.max(0, last - place) * drawn, drawn);
    };
    const soon = () => { if (!waits) { waits = true; const run = () => { waits = false; follow(); }; if (document.hidden) setTimeout(run); else requestAnimationFrame(run); } };      // a page out of sight gets no frames
    for (const [box, side] of [[text, "text"], [view, "view"]])
      for (const kind of ["wheel", "touchstart", "pointerdown", "keydown"]) box.addEventListener(kind, () => { leads = side; }, { capture: true, passive: true });
    view.addEventListener("scroll", () => { if (leads === "view") soon(); }, { passive: true });
    view.addEventListener("load", () => { if (leads === "text") soon(); }, true);          // a picture came in: what stands under it moved
    return {
      textScrolled() { if (leads === "text") soon(); },
      caretMoved() { leads = "text"; },
      rest() { leads = ""; },                       // both stay where they are until one is moved
      followText() { leads = "text"; soon(); },
    };
  }
  window.AppTogether = { show, placeOf, pull, start };
})();
