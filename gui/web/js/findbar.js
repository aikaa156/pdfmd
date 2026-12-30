// THE FIND BAR in the bottom row: what is looked for, where to search (Both, Only the Text, Only the Live View),
// what stands in its place, ticks at the edge of both sheets, and the list of every match (opening upwards over the sheets).
// What a match is says find.js (text) and findpairs.js (live view + pairing); expressions run in a worker so one that never
// ends stops after `findSeconds` instead of the page. It knows the editor by its contract (editor.js) and the page by `page`:
//   editor()  ticksHost?()  readable()  locked?()  num(setting)  label(command)  words?()
//   live? { sheets(), rendering(), root(), view(), ticksHost(), blockLines(node), showBoth(), restTogether(), lastSide() }
(function () {
  "use strict";
  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
  const icon = name => { const i = el("i", { className: "i i-" + name }); i.setAttribute("aria-hidden", "true"); return i; };

  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "TEMPLATE", "NOSCRIPT", "ANNOTATION", "ANNOTATION-XML"]);
  const UNIT_BLOCKS = new Set(["P", "H1", "H2", "H3", "H4", "H5", "H6", "LI", "TR", "PRE", "DT", "DD", "FIGCAPTION", "SUMMARY"]);
  const CONTAINER_BLOCKS = new Set(["DIV", "SECTION", "ARTICLE", "HEADER", "FOOTER", "ASIDE", "MAIN", "NAV", "FIGURE", "BLOCKQUOTE", "TABLE", "THEAD", "TBODY", "TFOOT", "UL", "OL", "DL", "DETAILS"]);
  const CELL_TAGS = new Set(["TD", "TH"]);
  const MATHML_NS = "http://www.w3.org/1998/Math/MathML";

  const isBlockTag = tag => UNIT_BLOCKS.has(tag) || CONTAINER_BLOCKS.has(tag);

  // Each match's vertical position in the whole text, as a fraction in [0, 1], in one linear pass.
  function textFractions(text, places, totalLines) {
    const n = places.length / 2, total = Math.max(1, totalLines || 1), out = new Float64Array(n);
    let line = 1, at = 0;
    for (let i = 0; i < n; i++) {
      const p = places[2 * i];
      for (let nl; (nl = text.indexOf("\n", at)) >= 0 && nl < p; at = nl + 1) line++;
      out[i] = (line - 0.5) / total;
    }
    return out;
  }

  // At most one tick per pixel row so thousands of matches stay fast; the current match's row wins.
  function tickRows(fractions, currentIndex, height, tickHeight = 3) {
    const h = Math.floor(height || 0);
    if (h <= 0 || !fractions.length) return [];
    const span = Math.max(1, h - tickHeight), rows = new Map();
    for (let i = 0; i < fractions.length; i++) {
      const f = Math.min(1, Math.max(0, fractions[i])), row = Math.round(f * span);
      if (i === currentIndex) rows.set(row, true);
      else if (!rows.has(row)) rows.set(row, false);
    }
    return [...rows.entries()].map(([row, now]) => ({ row, now }));
  }

  function drawTicks(container, fractions, currentIndex) {
    if (!container) return;
    const rows = tickRows(fractions, currentIndex, container.clientHeight);
    container.replaceChildren(...rows.map(({ row, now }) => {
      const tick = el("i", now ? { className: "now" } : {});
      tick.style.top = row + "px";
      return tick;
    }));
  }

  function spanRangeOf(node) {
    let minA = Infinity, maxEnd = 0;
    const walk = n => {
      for (const c of n.childNodes || []) {
        if (c.nodeType !== 1) continue;
        const pos = c.getAttribute?.("data-pos") || "";
        const m = /@(\d+):\d+-(\d+):(\d+)$/.exec(pos);
        if (m) {
          const a = +m[1], b = +m[2], d = +m[3], end = d === 1 && b > a ? b - 1 : b;
          if (a < minA) minA = a;
          if (end > maxEnd) maxEnd = end;
        }
        walk(c);
      }
    };
    walk(node);
    return Number.isFinite(minA) ? [minA, maxEnd] : null;
  }

  function hasBlockChild(node) {
    for (const c of node.childNodes || []) {
      if (c.nodeType !== 1 || c.hidden || SKIP_TAGS.has(c.tagName)) continue;
      if (isBlockTag(c.tagName) || hasBlockChild(c)) return true;
    }
    return false;
  }

  // Partition #live into non-overlapping leaf blocks with their DOM text nodes and source line ranges.
  function extractLiveBlocks(root, blockLines) {
    if (!root) return [];
    const blocks = [];

    function collectPieces(node, out) {
      for (const c of node.childNodes || []) {
        if (c.nodeType === 3) {
          if (c.data) out.push({ node: c, str: c.data, sep: false });
        } else if (c.nodeType === 1) {
          if (c.hidden || SKIP_TAGS.has(c.tagName)) continue;
          if (c.tagName === "BR") {
            if (out.length) out[out.length - 1].sep = true;
            continue;
          }
          const before = out.length;
          collectPieces(c, out);
          if (CELL_TAGS.has(c.tagName) && out.length > before) out[out.length - 1].sep = true;
        }
      }
    }

    function pushBlock(node, pieces, lines, mirrorNode) {
      if (!pieces.length) return;
      // Clear trailing cell separator on the last piece of the block
      pieces[pieces.length - 1].sep = false;
      blocks.push({ node, mirrorNode: mirrorNode || node, lines, pieces, idxLower: null, idxCase: null });
    }

    function walk(node, ancLines, ancMirror) {
      if (!node || node.nodeType !== 1 || node.hidden || SKIP_TAGS.has(node.tagName)) return;
      const ownLines = node === root ? null : (blockLines ? blockLines(node) : null);
      const lines = ownLines || ancLines;
      const mirrorNode = ownLines ? node : ancMirror;

      if (node !== root && isBlockTag(node.tagName) && !hasBlockChild(node)) {
        const effLines = ownLines || (node.tagName === "LI" ? spanRangeOf(node) : null) || ancLines;
        const pieces = [];
        collectPieces(node, pieces);
        pushBlock(node, pieces, effLines, ownLines ? node : (node.tagName === "LI" ? node : ancMirror || node));
        return;
      }

      // Container with block children: recurse on block children, grouping any stray inline runs beside them
      let inlinePieces = [];
      const flushInline = () => {
        if (inlinePieces.length) { pushBlock(node, inlinePieces, lines, mirrorNode || node); inlinePieces = []; }
      };
      for (const c of node.childNodes || []) {
        if (c.nodeType === 3) {
          if (c.data && c.data.trim()) inlinePieces.push({ node: c, str: c.data, sep: false });
          else if (c.data && inlinePieces.length) inlinePieces.push({ node: c, str: c.data, sep: false });
        } else if (c.nodeType === 1) {
          if (c.hidden || SKIP_TAGS.has(c.tagName)) continue;
          if (isBlockTag(c.tagName) || hasBlockChild(c)) {
            flushInline();
            walk(c, lines, mirrorNode);
          } else if (c.tagName === "BR") {
            if (inlinePieces.length) inlinePieces[inlinePieces.length - 1].sep = true;
          } else {
            collectPieces(c, inlinePieces);
          }
        }
      }
      flushInline();
    }

    walk(root, null, null);
    return blocks;
  }

  function AppFindBar(box, page) {
    const word = (key, vars) => {
      const all = page.words?.() || {}, raw = all[key];
      let text = raw && typeof raw === "object" ? (vars && vars.count === 1 ? raw.one : raw.other) : raw;
      if (typeof text !== "string") return "";
      if (vars) text = text.replace(/\{\{(\w+)\}\}/g, (_, k) => (k in vars ? String(vars[k]) : ""));
      return text;
    };
    const field = (name, id) => { const f = el("textarea", { id, rows: 1, spellcheck: false, placeholder: name }); f.setAttribute("aria-label", name); f.autocapitalize = "off"; return f; };
    const sign = (text, name, id) => { const b = el("button", { type: "button", id, textContent: text, title: name, className: "sign" }); b.setAttribute("aria-label", name); b.setAttribute("aria-pressed", "false"); return b; };
    const press = (text, title, id, run, cls = "") => el("button", { type: "button", id, textContent: text, title, className: cls, onclick: run });
    const iconBtn = (name, label, title, id, run) => {
      const b = el("button", { type: "button", id, title, className: "icon", onclick: run }, icon(name));
      b.setAttribute("aria-label", label);
      return b;
    };

    const scopeLabelOf = s => (s === "text" ? word("inTextOnly") : s === "live" ? word("inLiveOnly") : word("inBoth"));
    const what = field(word("find"), "findText"), by = field(word("replaceWith"), "findBy"), says = el("span", { id: "findSays" });
    says.setAttribute("role", "status");
    const otherBtn = press("", "", "findOther", () => jumpToOther(), "btn");
    otherBtn.hidden = true;

    const scopeLabel = el("span", { className: "scopeLabel" }, word("inBoth"));
    const scopeBtn = el("button", { type: "button", id: "findScope", title: word("scope"), onclick: e => { e?.stopPropagation?.(); toggleScopeMenu(); } }, scopeLabel, icon("down"));
    scopeBtn.setAttribute("aria-label", word("scope"));
    scopeBtn.setAttribute("aria-haspopup", "menu");
    scopeBtn.setAttribute("aria-expanded", "false");
    scopeBtn.hidden = true;

    const scopeMenu = el("div", { id: "findScopeMenu", hidden: true });
    scopeMenu.setAttribute("role", "menu");
    scopeMenu.setAttribute("aria-label", word("scope"));
    const scopeOptions = ["both", "text", "live"].map(val => {
      const b = el("button", { type: "button", onclick: e => { e?.stopPropagation?.(); chooseScope(val); } }, icon("check"), el("span", {}, scopeLabelOf(val)));
      b.setAttribute("role", "menuitemradio");
      b.setAttribute("aria-checked", String(val === "both"));
      b.setAttribute("data-scope", val);
      scopeMenu.append(b);
      return b;
    });
    const scopeWrap = el("div", { className: "scopeWrap", hidden: true }, scopeBtn, scopeMenu);
    const statusWrap = el("div", { className: "statusWrap" }, says, otherBtn);

    const rules = {
      case: sign("Aa", word("case"), "findCase"),
      word: sign("W", word("word"), "findWord"),
      regex: sign(".*", word("regex"), "findRegex"),
    };
    const back = iconBtn("up", word("previous"), word("previous"), "findPrevious", () => go(-1));
    const on = iconBtn("down", word("next"), word("next"), "findNext", () => go(1));
    const more = press(word("replace"), word("replace"), "findMore", () => { showReplace(!replacing); (replacing ? by : what).focus(); });
    const listed = press(word("list"), word("listTip"), "findList", () => { listing = !listing; listed.setAttribute("aria-pressed", String(listing)); showList(); });
    const closeBtn = iconBtn("close", word("close"), word("closeTip"), "findClose", () => close());
    const one = press(word("replace"), word("replaceTip"), "findReplace", () => replaceOne(), "btn");
    const every = press(word("replaceAll"), word("replaceAllTip"), "findReplaceAll", () => replaceAll(), "btn");
    const framed = (...kids) => el("div", { className: "frame" }, ...kids);
    const second = el("div", { className: "row replaceRow", hidden: true }, framed(icon("pen"), by), el("div", { className: "actions" }, one, every));
    const list = el("div", { id: "findRows", hidden: true });
    list.setAttribute("role", "listbox"); list.setAttribute("aria-label", word("matches"));
    listed.setAttribute("aria-pressed", "false"); more.setAttribute("aria-expanded", "false"); more.setAttribute("aria-pressed", "false");
    box.append(
      el("div", { className: "row" }, framed(icon("search"), what, ...Object.values(rules)), scopeWrap, statusWrap, el("div", { className: "keys" }, back, on, more, listed, closeBtn)),
      second,
      list
    );
    box.hidden = true; box.setAttribute("role", "search"); box.setAttribute("aria-label", word("find"));

    const ticksEl = el("div", { className: "findTicks" }); ticksEl.setAttribute("aria-hidden", "true");
    const liveTicksEl = el("div", { className: "findTicks" }); liveTicksEl.setAttribute("aria-hidden", "true");
    let observedHost = null, observedLiveHost = null;
    const ticksResize = typeof ResizeObserver === "function" ? new ResizeObserver(() => { liveFractionsFor = null; if (open_()) { paintTextTicks(); paintLiveTicks(); } }) : null;

    let replacing = false, listing = false, choice = "both", lastSheets = "text";
    let textPlaces = [], textFractionsFor = null, textFractionsArr = [];
    let liveCache = null, liveBlocksData = [], liveMatchList = [], liveFractionsFor = null, liveFractionsArr = [];
    let activePlaces = [], activeIndex = -1, otherSheetCount = 0, otherSheetKind = "";
    let error = "", textBusy = false, liveBusy = false, holdCount = false, replacedNote = "";
    let from = 0, timer = 0, home = "", navigating = false, didDecorateText = false, mirroredLiveNode = null;
    let textWorker = null, textTurn = 0, textWaiting = null;
    let liveWorker = null, liveTurn = 0, liveWaiting = null;
    let spanGroups = [], mathMarked = [], lastSpanNow = -1, spanMarkedFor = null;

    const query = () => ({ text: what.value, regex: on_("regex"), case: on_("case"), word: on_("word") });
    const on_ = r => rules[r].getAttribute("aria-pressed") === "true";
    const open_ = () => !box.hidden;
    const liveApi = () => page.live || null;
    const sheets = () => (liveApi() ? liveApi().sheets() : "text");
    const effectiveScope = () => {
      const sh = sheets();
      if (sh === "both") return choice;
      if (sh === "live") return "live";
      if (sh === "text") return "text";
      return "none";
    };
    const textCount = () => textPlaces.length / 2;
    const count = () => activePlaces.length;
    const hasHighlightAPI = () => typeof CSS !== "undefined" && !!CSS.highlights && typeof Highlight === "function";

    // Workers: separate instances for text and live view so text search never waits for live view,
    // and both enforce the same `findSeconds` timeout.
    function stopText() { if (textWaiting) { clearTimeout(textWaiting.clock); textWaiting = null; textWorker.terminate(); textWorker = null; } }
    function stopLive() { if (liveWaiting) { clearTimeout(liveWaiting.clock); liveWaiting = null; liveWorker.terminate(); liveWorker = null; } }

    function askText(message) {
      stopText();
      const id = ++textTurn;
      const here = () => {
        const wrong = AppFind.compile(message.q).error;
        return wrong ? { error: wrong } : message.by !== undefined ? { changes: AppFind.changes(message.q, message.by, message.text) } : { places: AppFind.all(message.q, message.text).flatMap(([a, b]) => [a, b]) };
      };
      if (textWorker === null) { try { textWorker = new Worker(home = home || URL.createObjectURL(new Blob([AppFind.source], { type: "text/javascript" }))); } catch (e) { textWorker = undefined; } }
      if (textWorker === undefined) return Promise.resolve(here());
      return new Promise(done => {
        const seconds = page.num("findSeconds");
        textWaiting = { clock: seconds > 0 ? setTimeout(() => { stopText(); done({ error: word("stopped", { s: seconds }) }); }, seconds * 1000) : 0 };
        textWorker.onmessage = e => { if (e.data.id !== id) return; clearTimeout(textWaiting && textWaiting.clock); textWaiting = null; done(e.data); };
        textWorker.onerror = e => { e.preventDefault(); stopText(); textWorker = undefined; done(here()); };
        textWorker.postMessage({ id, ...message });
      }).then(answer => (id === textTurn ? answer : null));
    }

    function askLive(q, blockTexts) {
      stopLive();
      const id = ++liveTurn;
      const here = () => {
        const cq = { ...q, text: q.regex ? q.text.normalize("NFKC") : q.text };
        const wrong = AppFind.compile(cq).error;
        if (wrong) return { error: wrong };
        const out = [];
        for (let i = 0; i < blockTexts.length; i++) {
          const found = AppFind.all(cq, blockTexts[i]);
          for (let j = 0; j < found.length; j++) out.push(i, found[j][0], found[j][1]);
        }
        return { livePlaces: new Uint32Array(out) };
      };
      if (liveWorker === null) { try { liveWorker = new Worker(home = home || URL.createObjectURL(new Blob([AppFind.source], { type: "text/javascript" }))); } catch (e) { liveWorker = undefined; } }
      if (liveWorker === undefined) return Promise.resolve(here());
      return new Promise(done => {
        const seconds = page.num("findSeconds");
        liveWaiting = { clock: seconds > 0 ? setTimeout(() => { stopLive(); done({ error: word("stopped", { s: seconds }) }); }, seconds * 1000) : 0 };
        liveWorker.onmessage = e => { if (e.data.id !== id) return; clearTimeout(liveWaiting && liveWaiting.clock); liveWaiting = null; done(e.data); };
        liveWorker.onerror = e => { e.preventDefault(); stopLive(); liveWorker = undefined; done(here()); };
        liveWorker.postMessage({ id, q, blocks: blockTexts });
      }).then(answer => (id === liveTurn ? answer : null));
    }

    // Scope chooser menu
    function closeScopeMenu() {
      if (scopeMenu.hidden) return;
      scopeMenu.hidden = true;
      scopeBtn.setAttribute("aria-expanded", "false");
    }
    function toggleScopeMenu() {
      if (scopeMenu.hidden) {
        scopeMenu.hidden = false;
        scopeBtn.setAttribute("aria-expanded", "true");
        const cur = scopeOptions.find(b => b.getAttribute("data-scope") === choice) || scopeOptions[0];
        cur.focus();
      } else closeScopeMenu();
    }
    function updateScopeUI() {
      const two = sheets() === "both";
      scopeWrap.hidden = !two;
      scopeBtn.hidden = !two;
      if (!two) closeScopeMenu();
      scopeLabel.textContent = scopeLabelOf(choice);
      for (const b of scopeOptions) b.setAttribute("aria-checked", String(b.getAttribute("data-scope") === choice));
    }
    function chooseScope(val) {
      closeScopeMenu();
      if (choice === val) { what.focus(); return; }
      choice = val;
      replacedNote = "";
      updateScopeUI();
      if (choice === "live") second.hidden = true;
      else if (replacing) second.hidden = false;
      what.focus();
      look(true);
    }
    document.addEventListener?.("mousedown", e => {
      if (!scopeMenu.hidden && !scopeWrap.contains(e.target)) closeScopeMenu();
    });

    // Live view marking: CSS Custom Highlight API when supported, else clean temporary spans.
    function clearLiveSpans() {
      if (spanGroups.length) {
        const touched = new Set();
        for (const group of spanGroups) {
          for (const sp of group) {
            const p = sp.parentNode;
            if (!p) continue;
            while (sp.childNodes.length) p.insertBefore(sp.childNodes[0], sp);
            p.removeChild(sp);
            touched.add(p);
          }
        }
        for (const p of touched) p.normalize?.();
        spanGroups = [];
      }
      if (mathMarked.length) {
        for (const m of mathMarked) m.classList.remove("liveFound", "now");
        mathMarked = [];
      }
      lastSpanNow = -1;
      spanMarkedFor = null;
    }

    function clearLiveMarks() {
      if (hasHighlightAPI()) {
        CSS.highlights.delete("colophon-found");
        CSS.highlights.delete("colophon-found-now");
      }
      clearLiveSpans();
    }

    function clearMirrors() {
      if (didDecorateText) { page.editor().decorate?.([]); didDecorateText = false; }
      if (mirroredLiveNode) { mirroredLiveNode.classList.remove("mirror"); mirroredLiveNode = null; }
      const root = liveApi()?.root?.();
      if (root) root.querySelectorAll(".mirror").forEach(n => n.classList.remove("mirror"));
    }

    function makeLiveRange(m, liveRange = false) {
      const [p0, o0, p1, o1] = m.mapped;
      const n0 = m.block.pieces[p0]?.node, n1 = m.block.pieces[p1]?.node;
      if (!n0 || !n1 || !n0.isConnected || !n1.isConnected) return null;
      const s0 = Math.max(0, Math.min(o0, n0.data.length));
      const s1 = Math.max(0, Math.min(o1, n1.data.length));
      if (!liveRange && typeof StaticRange === "function") return new StaticRange({ startContainer: n0, startOffset: s0, endContainer: n1, endOffset: s1 });
      const r = document.createRange();
      r.setStart(n0, s0); r.setEnd(n1, s1);
      return r;
    }

    function paintLiveMarks(nowLiveIdx) {
      const scope = effectiveScope();
      if (!open_() || !liveMatchList.length || (scope !== "both" && scope !== "live")) {
        clearLiveMarks();
        return;
      }
      if (hasHighlightAPI()) {
        clearLiveSpans();
        const build = useLive => {
          const other = [], now = [];
          for (let i = 0; i < liveMatchList.length; i++) {
            const r = makeLiveRange(liveMatchList[i], useLive);
            if (!r) continue;
            if (i === nowLiveIdx) now.push(r); else other.push(r);
          }
          if (other.length) CSS.highlights.set("colophon-found", new Highlight(...other));
          else CSS.highlights.delete("colophon-found");
          if (now.length) CSS.highlights.set("colophon-found-now", new Highlight(...now));
          else CSS.highlights.delete("colophon-found-now");
        };
        try { build(false); } catch { try { build(true); } catch { CSS.highlights.delete("colophon-found"); CSS.highlights.delete("colophon-found-now"); } }
        return;
      }

      // Fallback spans when CSS Custom Highlight API is unavailable
      if (spanMarkedFor !== liveMatchList) {
        clearLiveSpans();
        const byNode = new Map();
        spanGroups = Array.from({ length: liveMatchList.length }, () => []);
        for (let i = 0; i < liveMatchList.length; i++) {
          const m = liveMatchList[i], [p0, o0, p1, o1] = m.mapped;
          for (let p = p0; p <= p1; p++) {
            const node = m.block.pieces[p]?.node;
            if (!node || !node.parentNode) continue;
            const start = p === p0 ? o0 : 0, end = p === p1 ? o1 : node.data.length;
            if (end <= start) continue;
            if (!byNode.has(node)) byNode.set(node, []);
            byNode.get(node).push({ i, start, end });
          }
        }
        for (const [node, slices] of byNode.entries()) {
          if (node.parentNode?.namespaceURI === MATHML_NS) {
            const tok = node.parentNode;
            tok.classList.add("liveFound");
            mathMarked.push(tok);
            for (const s of slices) spanGroups[s.i].push(tok);
            continue;
          }
          slices.sort((a, b) => b.start - a.start);
          let cur = node;
          for (const s of slices) {
            const a = Math.max(0, Math.min(s.start, cur.data.length));
            const b = Math.max(a, Math.min(s.end, cur.data.length));
            if (b <= a) continue;
            if (b < cur.data.length) cur.splitText(b);
            const mid = a > 0 ? cur.splitText(a) : cur;
            const sp = el("span", { className: "liveFound" });
            mid.parentNode.insertBefore(sp, mid);
            sp.append(mid);
            spanGroups[s.i].push(sp);
            if (a === 0) break;
          }
        }
        spanMarkedFor = liveMatchList;
      }
      if (lastSpanNow >= 0 && spanGroups[lastSpanNow]) {
        for (const sp of spanGroups[lastSpanNow]) sp.classList.remove("now");
      }
      if (nowLiveIdx >= 0 && spanGroups[nowLiveIdx]) {
        for (const sp of spanGroups[nowLiveIdx]) sp.classList.add("now");
      }
      lastSpanNow = nowLiveIdx;
    }

    function ensureLiveCache() {
      const api = liveApi();
      if (!api || !api.root?.()) { liveCache = []; return liveCache; }
      if (!liveCache) {
        clearLiveSpans();
        liveCache = extractLiveBlocks(api.root(), api.blockLines);
      }
      return liveCache;
    }

    function indexForBlock(b, q) {
      const P = window.AppFindPairs;
      if (!P) return { text: "", startPiece: [], startOff: [], endPiece: [], endOff: [] };
      const caseSens = !!(q.regex || q.case);
      if (caseSens) return b.idxCase || (b.idxCase = P.indexBlock(b.pieces, { caseSensitive: true, divided: !q.regex && q.text.includes("-") }));
      if (!q.regex && q.text.includes("-")) return P.indexBlock(b.pieces, { caseSensitive: false, divided: true });
      return b.idxLower || (b.idxLower = P.indexBlock(b.pieces, { caseSensitive: false }));
    }

    async function searchLiveNow(q) {
      const P = window.AppFindPairs;
      const blocks = ensureLiveCache();
      if (!P || !q.text || !blocks.length) return { blocks: [], matches: [], error: "" };
      const indexed = blocks.map(b => indexForBlock(b, q));
      if (q.regex) {
        const answer = await askLive(q, indexed.map(x => x.text));
        if (!answer) return null;
        if (answer.error) return { blocks: [], matches: [], error: answer.error };
        const perBlock = blocks.map(() => []);
        const raw = answer.livePlaces || [];
        for (let k = 0; k < raw.length; k += 3) perBlock[raw[k]].push([raw[k + 1], raw[k + 2]]);
        return finalizeLiveSearch(blocks, indexed, perBlock);
      }
      const perBlock = indexed.map(idx => P.searchBlock(q, idx));
      return finalizeLiveSearch(blocks, indexed, perBlock);
    }

    function finalizeLiveSearch(blocks, indexed, perBlock) {
      const P = window.AppFindPairs;
      const data = [], flat = [];
      for (let bi = 0; bi < blocks.length; bi++) {
        const mList = perBlock[bi], idx = indexed[bi];
        const bEntry = { node: blocks[bi].node, mirrorNode: blocks[bi].mirrorNode, lines: blocks[bi].lines, text: idx.text, pieces: blocks[bi].pieces, matches: mList, flatStart: flat.length };
        data.push(bEntry);
        for (let li = 0; li < mList.length; li++) {
          const [fromOff, toOff] = mList[li];
          flat.push({ blockIndex: bi, liveIndex: li, block: bEntry, from: fromOff, to: toOff, mapped: P.mapMatch(idx, fromOff, toOff) });
        }
      }
      return { blocks: data, matches: flat, error: "" };
    }

    function setTextPlaces(next) { textPlaces = next; textFractionsFor = null; textFractionsArr = []; }
    function setLiveResults(blocks, matches) {
      liveBlocksData = blocks;
      liveMatchList = matches;
      liveFractionsFor = null;
      liveFractionsArr = [];
    }

    // Build activePlaces, otherSheetCount, otherSheetKind from textPlaces + liveBlocksData according to scope
    function rebuildPlaces() {
      const scope = effectiveScope(), sh = sheets(), P = window.AppFindPairs;
      const text = page.editor().getText();
      otherSheetCount = 0; otherSheetKind = "";

      if (scope === "text" || !P || !liveApi()) {
        // Text-only places (either single text sheet, or user chose Only the Text)
        const lines = AppFind.lines(text, Array.from({ length: textCount() }, (_, i) => textPlaces[2 * i]));
        activePlaces = lines.map((line, i) => ({
          kind: "text", textIndex: i, textFrom: textPlaces[2 * i], textTo: textPlaces[2 * i + 1], line,
          blockIndex: -1, liveIndex: -1, liveFrom: -1, liveTo: -1, afterBlockIndex: -1,
        }));
        if (sh === "both" && !activePlaces.length && liveMatchList.length) {
          otherSheetCount = liveMatchList.length;
          otherSheetKind = "live";
        }
        return;
      }

      if (scope === "live") {
        activePlaces = liveMatchList.map((m, idx) => ({
          kind: "live", textIndex: -1, textFrom: -1, textTo: -1,
          line: m.block.lines ? m.block.lines[0] : 0,
          blockIndex: m.blockIndex, liveIndex: m.liveIndex, liveFrom: m.from, liveTo: m.to, afterBlockIndex: -1,
          flatLiveIdx: idx,
        }));
        if (!activePlaces.length && textCount()) {
          otherSheetCount = textCount();
          otherSheetKind = "text";
        }
        return;
      }

      // scope === "both": pair text and live view via AppFindPairs
      activePlaces = P.pair({ text, textPlaces, blocks: liveBlocksData });
      for (const p of activePlaces) {
        if (p.blockIndex >= 0 && p.liveIndex >= 0) p.flatLiveIdx = liveBlocksData[p.blockIndex].flatStart + p.liveIndex;
        else p.flatLiveIdx = -1;
      }
    }

    function lineBounds(text, lineA, lineB) {
      let line = 1, at = 0, fromOff = 0;
      while (line < lineA) { const nl = text.indexOf("\n", at); if (nl < 0) break; at = nl + 1; line++; }
      fromOff = at;
      while (line < lineB) { const nl = text.indexOf("\n", at); if (nl < 0) { at = text.length; break; } at = nl + 1; line++; }
      const endNl = text.indexOf("\n", at);
      const toOff = endNl < 0 ? text.length : endNl;
      return [fromOff, toOff];
    }

    function scrollLiveToRect(rect) {
      const v = liveApi()?.view?.();
      if (!v || !rect) return;
      const vr = v.getBoundingClientRect();
      if (rect.top < vr.top + 30 || rect.bottom > vr.bottom - 30) {
        v.scrollTop += rect.top - vr.top - vr.height / 3;
      }
    }

    function scrollLiveToMatch(flatIdx) {
      const m = liveMatchList[flatIdx];
      if (!m) return;
      let rect = null;
      if (!hasHighlightAPI() && spanGroups[flatIdx]?.[0]) {
        rect = spanGroups[flatIdx][0].getBoundingClientRect();
      } else {
        const r = makeLiveRange(m, true);
        if (r) rect = r.getBoundingClientRect();
      }
      if (!rect || !rect.height) rect = m.block.node.getBoundingClientRect();
      scrollLiveToRect(rect);
    }

    function firstPlaceFromView() {
      const v = liveApi()?.view?.();
      if (!v || !activePlaces.length) return 0;
      const vr = v.getBoundingClientRect();
      for (let i = 0; i < activePlaces.length; i++) {
        const p = activePlaces[i];
        const b = p.blockIndex >= 0 ? liveBlocksData[p.blockIndex] : (p.afterBlockIndex >= 0 ? liveBlocksData[p.afterBlockIndex] : null);
        if (!b) continue;
        const r = b.node.getBoundingClientRect();
        if (r.bottom > vr.top + 4) return i;
      }
      return 0;
    }

    function firstPlaceFromText(offset) {
      const text = page.editor().getText();
      // Line of `offset`
      let line = 1;
      for (let at = 0; (at = text.indexOf("\n", at)) >= 0 && at < offset; at++) line++;
      for (let i = 0; i < activePlaces.length; i++) {
        const p = activePlaces[i];
        if (p.textFrom >= 0) { if (p.textFrom >= offset) return i; }
        else if (p.blockIndex >= 0 && liveBlocksData[p.blockIndex]?.lines) {
          if (liveBlocksData[p.blockIndex].lines[1] >= line) return i;
        } else return i;
      }
      return 0;
    }

    function firstPlace() {
      const scope = effectiveScope();
      if (scope === "live" || (scope === "both" && liveApi()?.lastSide?.() === "live")) return firstPlaceFromView();
      return firstPlaceFromText(from);
    }

    function currentFromSelection() {
      if (!activePlaces.length) return -1;
      if (activeIndex >= 0 && activeIndex < activePlaces.length && activePlaces[activeIndex].kind === "live") return activeIndex;
      const s = page.editor().selection();
      for (let i = 0; i < activePlaces.length; i++) {
        const p = activePlaces[i];
        if (p.textFrom === s.from && p.textTo === s.to) return i;
      }
      return activeIndex >= 0 && activeIndex < activePlaces.length ? activeIndex : -1;
    }

    function selectPlace(i) {
      if (i < 0 || i >= activePlaces.length) { activeIndex = -1; clearMirrors(); return; }
      activeIndex = i;
      const p = activePlaces[i], scope = effectiveScope(), sh = sheets(), ed = page.editor();
      clearMirrors();
      navigating = true;
      try {
        if (p.kind === "both") {
          ed.setSelection(p.textFrom, p.textTo, true);
          paintLiveMarks(p.flatLiveIdx);
          scrollLiveToMatch(p.flatLiveIdx);
          liveApi()?.restTogether?.();
        } else if (p.kind === "text") {
          ed.setSelection(p.textFrom, p.textTo, true);
          if (scope === "both" && sh === "both") {
            paintLiveMarks(-1);
            if (p.blockIndex >= 0 && liveBlocksData[p.blockIndex]) {
              const target = liveBlocksData[p.blockIndex].mirrorNode;
              target.classList.add("mirror");
              mirroredLiveNode = target;
              scrollLiveToRect(target.getBoundingClientRect());
            } else if (p.afterBlockIndex >= 0 && liveBlocksData[p.afterBlockIndex]) {
              // Comment or front matter: scroll to the block after it and mark nothing
              scrollLiveToRect(liveBlocksData[p.afterBlockIndex].node.getBoundingClientRect());
            }
            liveApi()?.restTogether?.();
          }
        } else if (p.kind === "live") {
          paintLiveMarks(p.flatLiveIdx);
          scrollLiveToMatch(p.flatLiveIdx);
          if (scope === "both" && sh === "both") {
            const b = liveBlocksData[p.blockIndex];
            if (b && b.lines) {
              const [aOff, bOff] = lineBounds(ed.getText(), b.lines[0], b.lines[1]);
              ed.setSelection(aOff, aOff, true);
              ed.decorate?.([{ from: aOff, to: Math.max(aOff, bOff) }]);
              didDecorateText = true;
            } else {
              const anchor = p.blockIndex === 0 ? 0 : ed.getText().length;
              ed.setSelection(anchor, anchor, true);
            }
            liveApi()?.restTogether?.();
          }
        }
      } finally {
        navigating = false;
      }
    }

    function paintTextTicks() {
      const host = page.ticksHost?.();
      if (!host) return;
      if (!ticksEl.isConnected || ticksEl.parentNode !== host) {
        host.append(ticksEl);
        if (ticksResize && observedHost !== host) { observedHost = host; ticksResize.observe(host); }
      }
      const scope = effectiveScope();
      if (!open_() || !textCount() || (scope !== "both" && scope !== "text")) { ticksEl.replaceChildren(); return; }
      if (textFractionsFor !== textPlaces) {
        const ed = page.editor();
        textFractionsArr = textFractions(ed.getText(), textPlaces, ed.lineCount());
        textFractionsFor = textPlaces;
      }
      const p = activeIndex >= 0 ? activePlaces[activeIndex] : null;
      const nowTextIdx = p && p.textIndex >= 0 ? p.textIndex : -1;
      drawTicks(ticksEl, textFractionsArr, nowTextIdx);
    }

    function paintLiveTicks() {
      const api = liveApi(), host = api?.ticksHost?.();
      if (!host) return;
      if (!liveTicksEl.isConnected || liveTicksEl.parentNode !== host) {
        host.append(liveTicksEl);
        if (ticksResize && observedLiveHost !== host) { observedLiveHost = host; ticksResize.observe(host); }
      }
      const scope = effectiveScope(), sh = sheets();
      if (!open_() || !liveMatchList.length || (sh !== "both" && sh !== "live") || (scope !== "both" && scope !== "live")) {
        liveTicksEl.replaceChildren();
        return;
      }
      if (liveFractionsFor !== liveMatchList) {
        const v = api.view?.(), totalH = Math.max(1, v ? v.scrollHeight : 1);
        const viewTop = v ? v.getBoundingClientRect().top - v.scrollTop : 0;
        const blockGeo = new Map(), out = new Float64Array(liveMatchList.length);
        for (let i = 0; i < liveMatchList.length; i++) {
          const m = liveMatchList[i], b = m.block;
          let g = blockGeo.get(b);
          if (!g) {
            const r = b.node.getBoundingClientRect();
            g = { top: r.top - viewTop, h: r.height };
            blockGeo.set(b, g);
          }
          const fracInBlock = b.text.length ? ((m.from + m.to) / 2) / b.text.length : 0.5;
          out[i] = (g.top + fracInBlock * g.h) / totalH;
        }
        liveFractionsArr = out;
        liveFractionsFor = liveMatchList;
      }
      const p = activeIndex >= 0 ? activePlaces[activeIndex] : null;
      const nowLiveIdx = p && p.flatLiveIdx >= 0 ? p.flatLiveIdx : -1;
      drawTicks(liveTicksEl, liveFractionsArr, nowLiveIdx);
    }

    function renderSays(n, at, scope) {
      const said = k => k.toLocaleString("en");
      if (error) { says.textContent = error; says.title = error; return; }
      says.title = "";
      if (!what.value) { says.textContent = ""; return; }
      if (!n) {
        says.textContent = otherSheetCount > 0 ? word("notHere") : word("findNone");
        return;
      }
      if (at < 0) { says.textContent = word("findFound", { all: said(n) }); return; }
      const main = word("findOf", { at: said(at + 1), all: said(n) });
      const p = activePlaces[at];
      if (scope === "both" && p && (p.kind === "text" || p.kind === "live")) {
        const note = p.kind === "text" ? word("onlyText") : word("onlyLive");
        says.replaceChildren(main, el("span", { className: "dim" }, ", " + note));
      } else {
        says.textContent = main;
      }
    }

    function show() {
      updateScopeUI();
      const scope = effectiveScope(), sh = sheets(), n = count();
      const at = n ? currentFromSelection() : -1;
      const said = k => k.toLocaleString("en");
      const waitingOnBoth = textBusy || liveBusy || (holdCount && (scope === "both" || scope === "live"));

      what.setAttribute("aria-invalid", String(!!error));
      if (!waitingOnBoth) {
        if (replacedNote) { says.textContent = replacedNote; says.title = ""; }
        else renderSays(n, at, scope);
      }

      // "1 in the text" / "1 in the live view" action button
      const showOther = !waitingOnBoth && !error && !!what.value && !n && otherSheetCount > 0;
      otherBtn.hidden = !showOther;
      if (showOther) {
        otherBtn.textContent = otherSheetKind === "text"
          ? word("inText", { count: otherSheetCount, n: said(otherSheetCount) })
          : word("inLive", { count: otherSheetCount, n: said(otherSheetCount) });
      }

      const has = n > 0, tCount = textCount(), liveOnlyScope = scope === "live";
      const curPlace = at >= 0 ? activePlaces[at] : null;
      back.hidden = on.hidden = listed.hidden = !has;
      more.hidden = liveOnlyScope || (!has && !replacing && !!what.value);
      second.hidden = liveOnlyScope || !replacing;

      back.disabled = on.disabled = !has;
      one.disabled = !has || !tCount || (curPlace && curPlace.kind === "live");
      every.disabled = !tCount;
      every.textContent = tCount ? word("replaceIn", { count: tCount, n: said(tCount) }) : word("replaceAll");

      // Marks and ticks
      const showTextMarks = open_() && (scope === "both" || scope === "text") && sh !== "live";
      page.editor().showFound(showTextMarks ? textPlaces : []);
      paintTextTicks();
      const nowLiveIdx = curPlace && curPlace.flatLiveIdx >= 0 ? curPlace.flatLiveIdx : -1;
      paintLiveMarks(nowLiveIdx);
      paintLiveTicks();
      showList(at);
    }

    function showList(at = -1) {
      list.hidden = !listing || !count();
      if (list.hidden) { list.textContent = ""; list.of = null; return; }
      if (list.of !== activePlaces) {
        const text = page.editor().getText(), scope = effectiveScope();
        const most = Math.min(count(), page.num("findListMost"));
        list.of = activePlaces; list.textContent = "";
        for (let i = 0; i < most; i++) {
          const p = activePlaces[i];
          let noText = "", pre = "", mid = "", post = "", where = null;
          if (p.kind !== "live") {
            const a = p.textFrom, b = p.textTo;
            const begins = a ? text.lastIndexOf("\n", a - 1) + 1 : 0;
            const left = Math.max(begins, a - 20);
            const end = text.indexOf("\n", a);
            const right = Math.min(end < 0 ? text.length : end, Math.max(a, Math.min(b, a + 80)) + 80);
            noText = String(p.line);
            pre = (left > begins ? "\u2026" : "") + text.slice(left, a);
            mid = text.slice(a, Math.min(b, right));
            post = text.slice(Math.min(b, right), right);
          } else {
            const bt = liveBlocksData[p.blockIndex]?.text || "";
            const a = p.liveFrom, b = p.liveTo;
            const left = Math.max(0, a - 20), right = Math.min(bt.length, Math.max(a, Math.min(b, a + 80)) + 80);
            noText = p.line ? String(p.line) : "";
            pre = (left > 0 ? "\u2026" : "") + bt.slice(left, a);
            mid = bt.slice(a, Math.min(b, right));
            post = bt.slice(Math.min(b, right), right);
            if (scope === "both") where = el("span", { className: "where" }, word("onlyLive"));
          }
          const row = el(
            "div",
            { className: "hit", onclick: () => { selectPlace(i); if (p.kind !== "live") page.editor().focus(); show(); } },
            el("span", { className: "no" }, noText),
            el("span", { className: "said" }, pre, el("mark", {}, mid), post),
            ...(where ? [where] : [])
          );
          row.setAttribute("role", "option");
          list.append(row);
        }
        if (most < count()) list.append(el("div", { className: "dim rest" }, word("firstOf", { shown: most.toLocaleString("en"), all: count().toLocaleString("en") })));
      }
      [...list.children].forEach((row, i) => { if (row.classList.contains("hit")) row.setAttribute("aria-selected", String(i === at)); });
      if (at >= 0 && list.children[at]) list.children[at].scrollIntoView({ block: "nearest" });
    }

    // Core search runner: text search runs immediately and never waits for live view rendering.
    async function look(move, opts = {}) {
      clearTimeout(timer);
      if (!open_()) return;
      const sh = sheets(), scope = effectiveScope();
      if (!page.readable() || !what.value) {
        stopText(); stopLive(); textTurn++; liveTurn++;
        setTextPlaces([]); setLiveResults([], []); activePlaces = []; activeIndex = -1; otherSheetCount = 0;
        error = ""; textBusy = false; liveBusy = false; holdCount = false; replacedNote = "";
        clearMirrors(); clearLiveMarks(); show(); return;
      }

      const q = query();
      const wantLive = (sh === "both" || sh === "live") && !!liveApi();
      const skipLiveBecauseRendering = !!opts.fromEdit && wantLive && !!liveApi()?.rendering?.();
      holdCount = skipLiveBecauseRendering;
      if (!opts.keepReplaced) replacedNote = "";

      // 1. Always search the text immediately (never waits for live view)
      const textPromise = (async () => {
        textBusy = true;
        const answer = await askText({ q, text: page.editor().getText() });
        if (!answer) return false;
        textBusy = false;
        error = answer.error || "";
        setTextPlaces(answer.places || []);
        // Text marks and ticks update immediately even while live view is rendering
        if (scope === "both" || scope === "text") {
          page.editor().showFound(open_() && sh !== "live" ? textPlaces : []);
          paintTextTicks();
        }
        return true;
      })();

      // 2. Search live view when a live sheet is present and not currently waiting for a re-render
      const livePromise = (async () => {
        if (!wantLive || skipLiveBecauseRendering || opts.textOnly) return true;
        liveBusy = true;
        const res = await searchLiveNow(q);
        if (!res) return false;
        liveBusy = false;
        if (res.error) error = error || res.error;
        setLiveResults(res.blocks, res.matches);
        return true;
      })();

      show();
      const [textOk, liveOk] = await Promise.all([textPromise, livePromise]);
      if (!textOk || !liveOk) return; // superseded by a newer search

      if (skipLiveBecauseRendering) {
        // The count waits for the live view, the places do not: Next and Replace go by the text as it is now
        rebuildPlaces();
        activeIndex = -1; activeIndex = currentFromSelection();
        show();
        return;
      }

      rebuildPlaces();
      if (move && count()) {
        selectPlace(firstPlace());
      } else if (count()) {
        const cur = currentFromSelection();
        activeIndex = cur >= 0 ? cur : -1;
      } else {
        activeIndex = -1;
        clearMirrors();
      }
      show();
    }

    async function jumpToOther() {
      if (sheets() === "live") liveApi()?.showBoth?.();
      choice = "both";
      updateScopeUI();
      if (replacing) second.hidden = false;
      await look(true);
      what.focus();
    }

    function go(step) {
      replacedNote = "";
      if (!open_()) { open(); if (!what.value) return; }
      if (textBusy || liveBusy || !count()) { if (what.value) { from = page.editor().selection().from; look(true); } return; }
      const n = count(), at = currentFromSelection();
      let i;
      if (at >= 0) i = at + step;
      else {
        const next = firstPlace();
        i = step > 0 ? next : next - 1;
      }
      selectPlace(((i % n) + n) % n);
      if (activePlaces[activeIndex]?.textFrom >= 0) from = activePlaces[activeIndex].textFrom;
      show();
    }

    async function replaceOne() {
      if (page.locked?.()) return;
      if (effectiveScope() === "live") return;
      const at = (textBusy || liveBusy) ? -1 : currentFromSelection();
      if (at < 0) { go(1); return; }
      const p = activePlaces[at];
      if (!p || p.kind === "live") return;
      const ed = page.editor(), q = query(), a = p.textFrom, m = AppFind.all(q, ed.getText(), a, p.textTo, 1)[0];
      if (!m || m[0] !== a) { look(false); return; }
      const insert = AppFind.put(q, by.value, m[2]);
      ed.change([{ from: a, to: m[1], insert }]);
      from = a + insert.length + (m[1] === a ? 1 : 0);
      await look(true);
    }

    async function replaceAll() {
      if (page.locked?.()) return;
      if (effectiveScope() === "live") return;
      const ed = page.editor(), text = ed.getText();
      textBusy = true;
      const answer = await askText({ q: query(), text, by: by.value });
      if (!answer) return;
      textBusy = false;
      if (answer.error) { error = answer.error; show(); return; }
      if (page.editor() !== ed || ed.getText() !== text) { look(false); return; }
      if (answer.changes.length) ed.change(answer.changes);
      replacedNote = word("replaced", { n: answer.changes.length.toLocaleString("en") });
      await look(false, { keepReplaced: true });
      says.textContent = replacedNote;
    }

    function showReplace(yes) {
      replacing = yes;
      second.hidden = !yes || effectiveScope() === "live";
      more.setAttribute("aria-expanded", String(yes && effectiveScope() !== "live"));
      more.setAttribute("aria-pressed", String(yes && effectiveScope() !== "live"));
    }
    function grow(f) { f.rows = Math.min(f.value.split("\n").length, 6); }

    function open(replace) {
      if (!page.readable()) return;
      const wasOpen = open_();
      const ed = page.editor(), s = ed.selection(), chosen = ed.slice(s.from, s.to);
      const prevKey = page.label("edit.findPrevious"), nextKey = page.label("edit.findNext");
      back.title = word("previous") + (prevKey ? " (" + prevKey + ")" : "");
      on.title = word("next") + (nextKey ? " (" + nextKey + ")" : "");
      if (!wasOpen) {
        choice = "both";
        lastSheets = sheets();
        liveCache = null;
        activeIndex = -1;
      } else if (replace && choice === "live" && sheets() === "both") {
        choice = "both";
      }
      box.hidden = false;
      from = s.from;
      updateScopeUI();
      if (replace) showReplace(true);
      if (!what.value && chosen && !chosen.includes("\n")) what.value = chosen;
      what.focus(); what.select();
      if (!wasOpen || replace) look(false);
    }

    function close() {
      if (!open_()) return;
      closeScopeMenu();
      box.hidden = true;
      choice = "both";
      stopText(); stopLive(); textTurn++; liveTurn++;
      textBusy = false; liveBusy = false; holdCount = false; replacedNote = "";
      clearTimeout(timer);
      activeIndex = -1;
      clearMirrors();
      clearLiveMarks();
      page.editor().showFound([]);
      ticksEl.replaceChildren();
      liveTicksEl.replaceChildren();
      if (sheets() === "live") liveApi()?.view?.()?.focus?.();
      else page.editor().focus();
    }

    function useSelection() {
      const s = page.editor().selection(), chosen = page.editor().slice(s.from, s.to);
      if (!chosen) return;
      what.value = chosen; grow(what);
      for (const r of ["regex", "word"]) rules[r].setAttribute("aria-pressed", "false");
      if (open_()) look(false);
    }

    for (const r in rules) rules[r].onclick = () => { rules[r].setAttribute("aria-pressed", String(!on_(r))); look(true); };
    what.addEventListener("input", () => { grow(what); look(true); });
    by.addEventListener("input", () => grow(by));

    scopeMenu.addEventListener("keydown", e => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeScopeMenu(); scopeBtn.focus(); return; }
      const idx = scopeOptions.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); scopeOptions[(idx + 1 + scopeOptions.length) % scopeOptions.length].focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); scopeOptions[(idx - 1 + scopeOptions.length) % scopeOptions.length].focus(); }
      else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (idx >= 0) chooseScope(scopeOptions[idx].getAttribute("data-scope")); }
    });

    box.addEventListener("keydown", e => {
      if (e.isComposing) return;
      if (e.key === "Escape") {
        e.preventDefault(); e.stopPropagation();
        if (!scopeMenu.hidden) { closeScopeMenu(); scopeBtn.focus(); return; }
        close(); return;
      }
      if (e.key !== "Enter" || !(e.target === what || e.target === by) || e.ctrlKey || e.metaKey) return;
      e.preventDefault();
      if (e.altKey) { e.target.setRangeText("\n", e.target.selectionStart, e.target.selectionEnd, "end"); e.target.dispatchEvent(new Event("input")); }
      else if (e.target === by) replaceOne(); else go(e.shiftKey ? -1 : 1);
    });

    return {
      open, close, go, useSelection, isOpen: open_,
      busy: () => textBusy || liveBusy,
      ownsMirror: () => open_() && (navigating || (activeIndex >= 0 && (effectiveScope() === "both" || effectiveScope() === "live"))),
      edited() {
        if (!open_()) return;
        clearTimeout(timer);
        timer = setTimeout(() => look(false, { fromEdit: true }), page.num("statusDelayMs"));
      },
      shown() {
        if (!open_()) return;
        liveCache = null; setTextPlaces([]); setLiveResults([], []); activePlaces = []; activeIndex = -1;
        clearMirrors(); clearLiveMarks();
        if (!page.readable()) { box.hidden = true; ticksEl.replaceChildren(); liveTicksEl.replaceChildren(); return; }
        lastSheets = sheets();
        from = page.editor().selection().from;
        look(false);
      },
      selected() {
        if (!open_() || navigating || textBusy || liveBusy || !count()) return;
        const s = page.editor().selection();
        let foundIdx = -1;
        for (let i = 0; i < activePlaces.length; i++) {
          if (activePlaces[i].textFrom === s.from && activePlaces[i].textTo === s.to) { foundIdx = i; break; }
        }
        if (foundIdx >= 0) { activeIndex = foundIdx; show(); }
        else if (activeIndex >= 0) { activeIndex = -1; clearMirrors(); show(); }
      },
      layoutChanged() {
        if (!open_()) return;
        const nowSh = sheets();
        // When a sheet returns so both are shown again, reset choice to Both
        if (nowSh === "both" && lastSheets !== "both") choice = "both";
        lastSheets = nowSh;
        liveCache = null;
        clearMirrors(); clearLiveMarks();
        updateScopeUI();
        look(false);
      },
      liveRendering() {
        if (!open_()) return;
        const sh = sheets();
        if (sh === "both" || sh === "live") holdCount = true;
      },
      async liveRendered() {
        liveCache = null;
        spanMarkedFor = null;
        if (!open_()) return;
        const wasPending = holdCount;
        holdCount = false;
        const sh = sheets();
        if (sh !== "both" && sh !== "live") { if (wasPending) show(); return; }
        if (!what.value) { clearLiveMarks(); liveTicksEl.replaceChildren(); show(); return; }
        liveBusy = true;
        const res = await searchLiveNow(query());
        if (!res) return;
        liveBusy = false;
        if (res.error) error = error || res.error;
        setLiveResults(res.blocks, res.matches);
        rebuildPlaces();
        if (activeIndex >= count()) activeIndex = count() ? count() - 1 : -1;
        show();
      },
      liveFailed() {
        liveCache = null;
        holdCount = false;
        if (!open_()) return;
        clearLiveMarks();
        liveTicksEl.replaceChildren();
        lastSheets = sheets();
        updateScopeUI();
        rebuildPlaces();
        show();
      },
    };
  }
  AppFindBar.textFractions = textFractions;
  AppFindBar.tickRows = tickRows;
  AppFindBar.drawTicks = drawTicks;
  AppFindBar.extractLiveBlocks = extractLiveBlocks;
  window.AppFindBar = AppFindBar;
})();
