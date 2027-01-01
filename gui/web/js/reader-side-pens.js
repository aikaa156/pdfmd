// The four drawings from the reader-tools design, with unique gradient ids.
function readerSidePens({ body, bar, box, tools, undo, redo, showSide, preferences, store, el, labelEl, words, viewer, controls }) {
  const drawings = {
    "eraser": "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"124\" height=\"30\" viewBox=\"0 0 124 30\" overflow=\"visible\"><defs><linearGradient id=\"side-eraser-mb\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyffffff)\" stop-opacity=\"1\"/><stop offset=\"0.55\" stop-color=\"var(--bodyf4f4f7)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyd6d7df)\" stop-opacity=\"1\"/></linearGradient><linearGradient id=\"side-eraser-mc\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyfdfdfe)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyc6c8d2)\" stop-opacity=\"1\"/></linearGradient><linearGradient id=\"side-eraser-ms\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"#fff\" stop-opacity=\"0.22\"/><stop offset=\"0.5\" stop-color=\"#fff\" stop-opacity=\"0\"/><stop offset=\"1\" stop-color=\"#000\" stop-opacity=\"0.2\"/></linearGradient></defs><path d=\"M78 3h26a11 11 0 0 1 11 11v2a11 11 0 0 1-11 11H78z\" fill=\"#f2a3a0\"/><path d=\"M78 3h26a11 11 0 0 1 11 11v2a11 11 0 0 1-11 11H78z\" fill=\"url(#side-eraser-ms)\"/><rect x=\"-14\" y=\"3\" width=\"101\" height=\"24\" rx=\"4\" fill=\"url(#side-eraser-mb)\"/></svg>",
    "highlight": "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"124\" height=\"30\" viewBox=\"0 0 124 30\" overflow=\"visible\"><defs><linearGradient id=\"side-highlighter-mb\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyffffff)\" stop-opacity=\"1\"/><stop offset=\"0.55\" stop-color=\"var(--bodyf4f4f7)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyd6d7df)\" stop-opacity=\"1\"/></linearGradient><linearGradient id=\"side-highlighter-mc\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyfdfdfe)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyc6c8d2)\" stop-opacity=\"1\"/></linearGradient><linearGradient id=\"side-highlighter-ms\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"#fff\" stop-opacity=\"0.22\"/><stop offset=\"0.5\" stop-color=\"#fff\" stop-opacity=\"0\"/><stop offset=\"1\" stop-color=\"#000\" stop-opacity=\"0.2\"/></linearGradient></defs><path d=\"M98 9.5h9.500l8.500 4.500v7h-18z\" fill=\"var(--highlight)\"/><path d=\"M98 9.500h9.500l8.500 4.500v7h-18z\" fill=\"url(#side-highlighter-ms)\"/><path d=\"M79 3c8 0 10 4.500 20 5v14c-10 .5-12 5-20 5z\" fill=\"url(#side-highlighter-mc)\"/><rect x=\"-14\" y=\"3\" width=\"95\" height=\"24\" rx=\"4\" fill=\"url(#side-highlighter-mb)\"/><rect x=\"66\" y=\"3\" width=\"6\" height=\"24\" fill=\"var(--highlight)\"/><rect x=\"66\" y=\"3\" width=\"6\" height=\"24\" fill=\"url(#side-highlighter-ms)\"/></svg>",
    "pen": "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"124\" height=\"30\" viewBox=\"0 0 124 30\" overflow=\"visible\"><defs><linearGradient id=\"side-pen-mb\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyffffff)\" stop-opacity=\"1\"/><stop offset=\"0.55\" stop-color=\"var(--bodyf4f4f7)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyd6d7df)\" stop-opacity=\"1\"/></linearGradient><linearGradient id=\"side-pen-mc\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyfdfdfe)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyc6c8d2)\" stop-opacity=\"1\"/></linearGradient><linearGradient id=\"side-pen-ms\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"#fff\" stop-opacity=\"0.22\"/><stop offset=\"0.5\" stop-color=\"#fff\" stop-opacity=\"0\"/><stop offset=\"1\" stop-color=\"#000\" stop-opacity=\"0.2\"/></linearGradient></defs><path d=\"M104 12.700l8.500 1.200c1.500.3 1.500 1.900 0 2.200l-8.500 1.200z\" fill=\"var(--pen)\"/><path d=\"M79 5c9 0 14 5.500 27 7v6c-13 1.500-18 7-27 7z\" fill=\"url(#side-pen-mc)\"/><rect x=\"-14\" y=\"5\" width=\"95\" height=\"20\" rx=\"4\" fill=\"url(#side-pen-mb)\"/><rect x=\"66\" y=\"5\" width=\"6\" height=\"20\" fill=\"var(--pen)\"/><rect x=\"66\" y=\"5\" width=\"6\" height=\"20\" fill=\"url(#side-pen-ms)\"/></svg>",
    "text": "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"124\" height=\"38\" viewBox=\"0 0 124 38\" overflow=\"visible\"><defs><linearGradient id=\"side-text-mb\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyffffff)\" stop-opacity=\"1\"/><stop offset=\"0.6\" stop-color=\"var(--bodyfdfdfe)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyececf1)\" stop-opacity=\"1\"/></linearGradient><linearGradient id=\"side-text-mf\" x1=\"0\" y1=\"0\" x2=\"1\" y2=\"1\"><stop offset=\"0\" stop-color=\"var(--bodyd3d5de)\" stop-opacity=\"1\"/><stop offset=\"1\" stop-color=\"var(--bodyeff0f4)\" stop-opacity=\"1\"/></linearGradient></defs><path d=\"M-14 1H111a4 4 0 0 1 4 4V26L104 37H-14z\" fill=\"url(#side-text-mb)\"/><path d=\"M-14 36.500h118\" stroke=\"#000\" stroke-opacity=\".10\" stroke-width=\"1\"/><path d=\"M115 26h-7.500a3.500 3.500 0 0 0-3.500 3.500V37z\" fill=\"url(#side-text-mf)\"/><path d=\"M80.14 26.5 78.84 22.32H73.84L72.54 26.5H70L74.95 11.47H77.72L82.69 26.5ZM78.28 20.25 77 16Q76.92 15.68 76.8 15.22Q76.67 14.76 76.54 14.29Q76.42 13.81 76.33 13.46Q76.25 13.86 76.14 14.34Q76.02 14.81 75.9 15.25Q75.78 15.7 75.7 16L74.42 20.25ZM88.42 14.93Q90.4 14.93 91.4 15.9Q92.39 16.88 92.39 18.88V26.5H90.72L90.29 24.9H90.22Q89.79 25.51 89.32 25.91Q88.85 26.31 88.24 26.51Q87.63 26.71 86.77 26.71Q85.78 26.71 85.06 26.29Q84.33 25.88 83.93 25.11Q83.54 24.34 83.54 23.25Q83.54 21.5 84.74 20.61Q85.94 19.71 88.32 19.63L90.08 19.55V18.95Q90.08 17.78 89.61 17.27Q89.13 16.75 88.22 16.75Q87.48 16.75 86.76 16.97Q86.04 17.2 85.32 17.56L84.58 15.89Q85.38 15.45 86.36 15.19Q87.35 14.93 88.42 14.93ZM90.08 21.06 88.8 21.12Q87.24 21.18 86.58 21.72Q85.93 22.26 85.93 23.24Q85.93 24.1 86.37 24.5Q86.82 24.9 87.56 24.9Q88.66 24.9 89.37 24.17Q90.08 23.44 90.08 22.08Z\" fill=\"var(--text)\"/></svg>"
};
  const dock = el("div", "sidePens"), history = el("div", "sideUndo");
  const toggle = el("input", ""), label = labelEl("label", "readerAuto", words.side);
  toggle.type = "checkbox";
  toggle.checked = store.get("reader.sidePens", false) === true;
  label.append(toggle);
  preferences.append(label);
  const original = new Map();
  for (const b of tools.children) original.set(b, b.innerHTML);
  function place() {
    const on = toggle.checked;
    body.classList.toggle("pensOn", on);
    if (on) {
      box.append(dock); dock.append(tools, history); history.append(undo, redo);
    } else {
      showSide.after(tools, undo, redo);
      dock.remove();
    }
    for (const [b, svg] of original) {
      const art = drawings[b.dataset.control];
      b.innerHTML = on && art ? art : svg;
      b.hidden = on && !art;
    }
  }
  toggle.onchange = () => {
    store.set("reader.sidePens", toggle.checked);
    place();
    preferences.hidden = true;
    controls(viewer.tool);
  };
  box.addEventListener("pointerdown", e => {
    if (toggle.checked && viewer.tool !== "select" && e.target.closest(".pdfPage") &&
        !document.documentElement.classList.contains("cpicking")) dock.classList.add("drawing");
  });
  const release = () => dock.classList.remove("drawing");
  for (const event of ["pointerup", "pointercancel", "blur"]) window.addEventListener(event, release, true);
  place();
}
