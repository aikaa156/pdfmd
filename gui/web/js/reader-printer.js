// Plan a whole copy at a time, including a blank back before the next copy.
// The driver feeds portrait paper with long-edge duplex. A landscape spread
// therefore needs an extra half-turn on the back, including in manual mode.
window.readerSides = function (n, copies, duplex, manual, landscape) {
  const fronts = [], backs = [];
  const length = n + (duplex ? n % 2 : 0);
  if (length * copies > 10000) throw new RangeError();
  const rotate = Boolean(manual?.rotate) !== landscape;
  for (let copy=0; copy<copies; copy++) {
    for (let page=1; page<=length; page++) {
      const back = duplex && !(page%2);
      const queue = manual && back ? backs : fronts;
      queue.push(page > n ? {blank:true} : {page, rotate:back && rotate});
    }
  }
  if (manual?.feed === "drawer") backs.reverse();
  return {fronts,backs};
};

// Draw only the requested side. The native shell owns the spooler and never receives a file path.
window.readerPrinter = function ({panel, settings, preview, el, button, t, store, paper, label,
  marks, toggle, footer, output, total, message, exit, update, current, sheetCount}) {
  const post = (command, data = {}) => window.NATIVE.post({type:"command", command, ...data});
  const printer = el("select", ""), hint = el("div", "printerHint");
  printer.setAttribute("aria-label", t("Printer"));
  const copies = el("input", ""), copiesLabel = el("label", "", t("Copies"));
  Object.assign(copies, {type:"number", min:"1", max:"99", value:"1"});
  copiesLabel.append(copies);
  const stepper = el("div", "copyStepper");
  const change = amount => { copies.stepUp(amount); refresh(); };
  const less = button("−", () => change(-1)), more = button("+", () => change(1));
  less.setAttribute("aria-label",t("Fewer copies")); more.setAttribute("aria-label",t("More copies"));
  stepper.append(copiesLabel,less,more);
  const options = el("div", "printerOptions");
  label.before(printer, hint, options); options.append(stepper, label);
  const both = el("input", ""), duplex = el("label", "sheetToggle", t("Both sides"));
  both.type = "checkbox"; duplex.append(both); toggle.before(duplex);
  const cancel = footer.querySelector("button");
  const guide = el("div", "duplexHint"); footer.before(guide);
  const reset = button(t("Repeat test sheet"), () => trial(store.get(calibration(),null)?.feed || "rear"));
  reset.hidden = true;
  guide.after(reset);
  const start = button(t("Print"), begin);
  footer.append(start);
  const prompt = el("section", "printPrompt"), picture = el("div", "printPicture");
  prompt.hidden = picture.hidden = true; panel.append(picture, prompt);
  let devices = [], job, phase = "", chosen, plan, booklet = false;
  const selected = () => devices.find(p => p.name === printer.value);
  const calibration = () => "reader.duplex." + printer.value;
  const ready = () => !job && !!selected() && !output.disabled && copies.checkValidity() && !!copies.value;
  function refresh() {
    start.disabled = !ready();
    less.disabled = copies.disabled || +copies.value <= 1;
    more.disabled = copies.disabled || +copies.value >= 99;
    guide.hidden = !selected() || !both.checked || selected().duplex;
    reset.hidden = guide.hidden || !store.get(calibration(),null);
    guide.textContent = t(store.get(calibration(),null) ? "We will show you how to put the stack back." :
      "First, print a test sheet to check how to turn the stack.");
    const count = current().pdf?.numPages;
    if (count) total.textContent = sheetCount(Math.ceil(count / (both.checked ? 2 : 1)) * (+copies.value || 1));
  }
  copies.oninput = refresh;
  both.onchange = update;
  function choose() {
    const device = selected();
    const sizes = device?.paper || ["A4","Letter"];
    const before = paper.value;
    paper.replaceChildren(...sizes.map(name => new Option(name,name)));
    if (sizes.includes(before)) paper.value = before;
    printer.disabled = !device; cancel.hidden = !!device;
    start.hidden = !device; copies.disabled = !device; both.disabled = !device || booklet;
    output.classList.toggle("sheetSave", !device); start.className = "sheetSave";
    hint.hidden = !!device;
    if (!device) {
      hint.replaceChildren(el("div","",t("Turn it on and it shows up here.")),
        button(t("Open printer settings"), () => post("printerSettings")));
    }
    if (paper.value !== before) update();
    refresh();
  }
  printer.onchange = choose;
  function list(rows) {
    if (job || phase) return;
    devices = rows.filter(row => row.paper.length);
    const name = printer.value || store.get("reader.printer", "");
    printer.replaceChildren(...devices.map(row => new Option(row.name,row.name)));
    if (!devices.length) printer.add(new Option(t("No printer found"),""));
    else if (devices.some(row => row.name === name)) printer.value = name;
    choose();
  }
  function show(step, heading, detail, buttons, images) {
    phase = step;
    settings.hidden = preview.hidden = true; prompt.hidden = picture.hidden = false;
    picture.replaceChildren(...images);
    const actions = el("footer","");
    actions.append(button(t("Cancel"), exit), ...buttons);
    prompt.replaceChildren(el("header","",t(heading)), el("p","",detail), actions);
    buttons.at(-1)?.focus();
  }
  function resume() {
    phase = ""; settings.hidden = preview.hidden = false; prompt.hidden = picture.hidden = true;
    refresh(); start.focus();
  }
  function submit(items, duplex, next) {
    if (job || !items.length) return;
    const id = crypto.randomUUID();
    job = { id, items, next, chunk:null };
    show("sending", "Printing…", t("Wait for the printer to finish."), [], []);
    post("printSheets", {id, name:printer.value, paper:paper.value, count:items.length, duplex});
  }
  function stack(test, feed) {
    const drawer = feed === "drawer";
    const instructions = drawer ? "Put the stack into the drawer, printed side up, top edge at the back." :
      "Put the stack back with the blank side towards you. Keep the top at the top.";
    const proceed = button(t("Continue"), () => {
      if (test) submit([{test:2}], false, () => compare(feed));
      else submit(plan.backs, false, exit);
    });
    const flip = button(t(drawer ? "Rear feed" : "Paper drawer"), () => stack(test,drawer ? "rear" : "drawer"));
    const diagram = el("div","paperDiagram");
    const feedArt = drawer ? `
      <path d="M103 59L129 19H290L317 59" fill="white"/>
      <rect x="56" y="56" width="308" height="186" rx="18" fill="#fafafd"/>
      <path d="M89 58h242l-15 17H104zm4 144h234v14H93z" fill="#38383d"/>
      <path d="M93 216h234l37 102H56z" fill="#dcdce2"/>
      <path d="M56 318h308v22q0 10-10 10H66q-10 0-10-10z" fill="#fafafd"/>
      <path d="M184 332h52" stroke-width="9" stroke-linecap="round"/>
      <path d="M328 36C431 45 449 225 365 260l19-23m-19 23 28 9" class="feedArrow"/>` : `
      <rect x="136" y="17" width="148" height="152" fill="white"/>
      <path d="M210 55v54l-18-18m18 18 18-18" class="feedArrow"/>
      <rect x="56" y="141" width="308" height="122" rx="18" fill="#fafafd"/>
      <path d="M105 151h210" stroke="#a6aaba" stroke-width="5"/>
      <path d="M101 229h218l26 128H75z" fill="#d1d2d9"/>
      <rect x="94" y="221" width="232" height="26" rx="6" fill="#1b1b21"/>
      <path d="M328 301C431 287 418 77 303 80l21-18m-21 18 20 14" class="feedArrow"/>`;
    diagram.innerHTML = `<svg viewBox="0 0 440 380" fill="none" stroke="#d5d5dd" aria-hidden="true">
      ${feedArt}
      <circle cx="336" cy="${drawer ? 109 : 183}" r="6" fill="#47b472"/>
      <path d="M86 ${drawer ? 109 : 183}h45" stroke-width="9" stroke-linecap="round"/>
      <g transform="translate(0,${drawer ? -9 : 0})">
        <path d="M129 232h162l23 101H106z" fill="white"/>
        <path d="M142 245h65m-67 10h115m-117 10h130m-132 10h97m-99 10h135m-137 10h74m-76 10h123m-125 10h144"
          stroke="#a5aaba" stroke-width="2.5"/>
      </g></svg>`;
    show("stack", "Put the stack back", [sheetCount(test ? 1 : plan.backs.length), t("Wait for the printer to finish."),
      t(instructions),t("Keep the sheets in order.")].join(" "), [proceed], [diagram]);
    prompt.querySelector("footer").before(flip);
    // Enter at the end of the previous step must not feed the next side.
    flip.hidden = !test;
    if (test) flip.focus(); else prompt.querySelector("footer button").focus();
  }
  function trial(feed) { submit([{test:1}], false, () => stack(true,feed)); }
  function compare(feed) {
    chosen = null;
    const again = button(t("Again"), () => trial(chosen === "single" ? (feed === "drawer" ? "rear" : "drawer") : feed));
    const done = button(t("Done"), () => {
      if (!chosen) return;
      store.set(calibration(), {feed, rotate:chosen === "opposite"});
      resume();
    });
    done.disabled = true;
    const cards = [["same","Arrows point one way"],["opposite","Arrows point different ways"],
      ["single","All on one side"]].map(([value,text]) => {
      const card = button(t(text), () => {
        chosen = value;
        for (const b of cards) b.setAttribute("aria-pressed", String(b === card));
        done.disabled = value === "single";
      });
      const pair = el("strong","testPair");
      pair.append(el("span","",value === "single" ? "↑ 1 2" : "↑ 1"),
        el("span",value, value === "single" ? "" : "↑ 2"));
      card.prepend(pair); return card;
    });
    show("compare","Test sheet", t("Turn it like a book page. Choose the matching picture. If both numbers are on one side, try again."),
      [again,done], cards);
  }
  function begin() {
    if (!ready() || phase) return;
    const device = selected(), n = current().pdf.numPages;
    const manual = both.checked && !device.duplex;
    store.set("reader.printer",device.name);
    const config = store.get(calibration(),null);
    if (manual && !config) { trial("rear"); return; }
    try {
      plan = window.readerSides(n, Number(copies.value), both.checked, manual ? config : null,
        preview.classList.contains("wide"));
    } catch { message.textContent = t("Choose fewer pages or copies."); return; }
    if (manual) submit(plan.fronts,false,()=>stack(false,config.feed));
    else submit(plan.fronts,both.checked,exit);
  }
  async function prepare(id,index) {
    const active = job;
    if (!active || active.id !== id || !active.items[index]) return;
    active.chunk = null;
    const item = active.items[index], canvas = el("canvas","");
    try {
      const ctx = canvas.getContext("2d");
      if (item.test || item.blank) {
        canvas.width = 800; canvas.height = paper.value === "A4" ? 1131 : 1035;
        ctx.fillStyle = "white"; ctx.fillRect(0,0,canvas.width,canvas.height);
        if (item.test) {
          ctx.fillStyle = "black"; ctx.font = "80px sans-serif";
          ctx.fillText("↑ " + item.test,300,item.test === 1 ? 220 : 430);
        }
      } else {
        const page = await current().pdf.getPage(item.page);
        const viewport = page.getViewport({scale:240/72,rotation:page.rotate + (item.rotate ? 180 : 0)});
        canvas.width = Math.ceil(viewport.width); canvas.height = Math.ceil(viewport.height);
        await page.render({canvas,viewport,intent:"print"}).promise;
        page.cleanup();
      }
      active.chunk = canvas.toDataURL("image/png").split(",")[1];
    } catch { active.chunk = false; }
    finally { canvas.width = canvas.height = 0; }
  }
  function read(id) {
    if (!job || job.id !== id) return false;
    if (!job.chunk) return job.chunk;
    const part = job.chunk.slice(0,512*1024); job.chunk = job.chunk.slice(part.length); return part;
  }
  function complete(id,ok) {
    if (job?.id !== id) return;
    const next = job.next; job = null;
    if (ok) next();
    else { resume(); message.textContent = t("Printing failed. Check the printer."); }
  }
  window.readerDevices = { list, prepare, read, complete };
  panel.addEventListener("close", () => { delete window.readerDevices; job = null; });
  start.hidden = true; copies.disabled = less.disabled = more.disabled = true; both.disabled = true;
  post("printers");
  const refreshList = () => { if (!phase && !job) post("printers"); };
  window.addEventListener("focus",refreshList);
  panel.addEventListener("close", () => window.removeEventListener("focus",refreshList));
  return {refresh, start, get busy(){ return !!phase; }, get duplex(){ return both.checked; },
    layout(value) {
      if (booklet !== (value === "booklet")) {
        booklet = value === "booklet"; both.checked = booklet; both.disabled = booklet || !selected();
      }
    }};
};
