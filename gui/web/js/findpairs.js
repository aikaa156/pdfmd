// PAIRING SEARCH MATCHES across the Markdown text and the rendered live view. Pure functions, no DOM.
// Each block of the live view knows its lines in the text; within such a pair, matches of both sides are aligned in order
// by the ten letters before and after without markup. What finds a partner is one place; what finds none is a place too
// (only in the text, or only in the live view). The order is the text's; a place only in the live view comes after those of its block.
(function (root) {
  "use strict";

  // Ten letters on each side without markup: long enough to tell apart repeated occurrences of a word in one paragraph
  // (for example prose beside a citation or comment), short enough to stay local when markup differs further away.
  // Deliberately a named constant rather than a user setting (no sensible knob).
  const CONTEXT_LETTERS = 10;

  const MARK = /^\p{M}$/u;
  const LETTER = /[\p{L}\p{N}\p{M}]/u;
  const ALNUM = /[\p{L}\p{N}]/u;
  const SPACE = /\s/;
  const HYPHEN_END = /\p{L}-$/u;
  const LOWER_START = /^\s*\p{Ll}/u;

  const firstCp = s => { const cp = s.codePointAt(0); return cp === undefined ? "" : String.fromCodePoint(cp); };
  const lastCp = s => { const cps = [...s.slice(-2)]; return cps.length ? cps[cps.length - 1] : ""; };
  const whole = (text, a, b) => a === b || !(
    LETTER.test(firstCp(text.slice(a, a + 2))) && LETTER.test(lastCp(text.slice(Math.max(0, a - 2), a))) ||
    LETTER.test(lastCp(text.slice(Math.max(a, b - 2), b))) && LETTER.test(firstCp(text.slice(b, b + 2)))
  );

  function isMarkAt(str, off) {
    const cp = str.codePointAt(off);
    return cp !== undefined && cp >= 0x0300 && MARK.test(String.fromCodePoint(cp));
  }

  // Normalise a block's laid-out text pieces into one searchable string with exact back-mapping to the original pieces.
  // `items`: [{ str, hasEOL?, sep? }] (or strings). Follows pdffind.js's rules (soft hyphens dropped, whitespace collapsed,
  // NFKC + optional lower case, hyphenated line-ends rejoined unless `divided`), keeping combining sequences together so
  // decomposed letters such as и + U+0306 normalise to й and map back over both code units.
  function indexBlock(items, options = {}) {
    const caseSensitive = !!options.caseSensitive, divided = !!options.divided;
    const normItems = items.map(it => (typeof it === "string" ? { str: it } : it));
    let text = "";
    const startPiece = [], startOff = [], endPiece = [], endOff = [];

    const pushSpace = (p, o0, o1) => {
      if (!text.length || text.charCodeAt(text.length - 1) === 32) return;
      text += " ";
      startPiece.push(p); startOff.push(o0); endPiece.push(p); endOff.push(o1);
    };
    const pushNorm = (raw, p0, o0, p1, o1) => {
      let s = raw.normalize("NFKC");
      if (!caseSensitive) s = s.toLowerCase();
      for (let i = 0; i < s.length; i++) {
        const ch = s[i];
        if (ch === "\u00ad") continue;
        if (SPACE.test(ch)) { pushSpace(p0, o0, o1); continue; }
        text += ch;
        startPiece.push(p0); startOff.push(o0); endPiece.push(p1); endOff.push(o1);
      }
    };

    for (let i = 0; i < normItems.length; i++) {
      const { str = "", hasEOL, sep } = normItems[i];
      let k = 0;
      while (k < str.length) {
        const cp = str.codePointAt(k), w = cp > 0xffff ? 2 : 1;
        if (cp === 0x00ad) { k += w; continue; }
        // Fast ASCII path when no combining mark follows
        if (cp < 0x80) {
          const nextCode = k + 1 < str.length ? str.charCodeAt(k + 1) : 0;
          if (nextCode < 0x300 && !(k + 1 === str.length && i + 1 < normItems.length && normItems[i + 1].str && isMarkAt(normItems[i + 1].str, 0))) {
            if (cp <= 0x20) pushSpace(i, k, k + 1);
            else {
              text += !caseSensitive && cp >= 65 && cp <= 90 ? String.fromCharCode(cp + 32) : str[k];
              startPiece.push(i); startOff.push(k); endPiece.push(i); endOff.push(k + 1);
            }
            k++;
            continue;
          }
        }
        const ch = w === 2 ? str.slice(k, k + 2) : str[k];
        if (SPACE.test(ch)) { pushSpace(i, k, k + w); k += w; continue; }
        // Collect base code point plus any following combining marks (staying in this piece or crossing to the next)
        let end = k + w;
        while (end < str.length && isMarkAt(str, end)) end += str.codePointAt(end) > 0xffff ? 2 : 1;
        let cluster = str.slice(k, end), p1 = i, o1 = end;
        if (end === str.length) {
          while (p1 + 1 < normItems.length && normItems[p1 + 1].str && isMarkAt(normItems[p1 + 1].str, 0)) {
            const nextStr = normItems[p1 + 1].str;
            let nEnd = 0;
            while (nEnd < nextStr.length && isMarkAt(nextStr, nEnd)) nEnd += nextStr.codePointAt(nEnd) > 0xffff ? 2 : 1;
            cluster += nextStr.slice(0, nEnd);
            p1++; o1 = nEnd;
            // Skip consumed leading marks on the next piece by slicing a shallow copy
            normItems[p1] = { ...normItems[p1], str: nextStr.slice(nEnd), _shift: (normItems[p1]._shift || 0) + nEnd };
            if (nEnd < nextStr.length) break;
          }
        }
        const shift0 = normItems[i]._shift || 0;
        const shift1 = p1 === i ? shift0 : (normItems[p1]._shift || 0) - (p1 > i ? o1 : 0);
        pushNorm(cluster, i, k + shift0, p1, o1 + shift1);
        k = end;
      }
      if (hasEOL) {
        let next = null;
        for (let j = i + 1; j < normItems.length; j++) if ((normItems[j].str || "").trim()) { next = normItems[j]; break; }
        if (HYPHEN_END.test(text) && next && LOWER_START.test(next.str)) {
          if (!divided) { text = text.slice(0, -1); startPiece.pop(); startOff.pop(); endPiece.pop(); endOff.pop(); }
        } else {
          const endLen = (normItems[i]._shift || 0) + str.length;
          pushSpace(i, endLen, endLen);
        }
      } else if (sep) {
        const endLen = (normItems[i]._shift || 0) + str.length;
        pushSpace(i, endLen, endLen);
      }
    }
    if (text.length && text.charCodeAt(text.length - 1) === 32) {
      text = text.slice(0, -1);
      startPiece.pop(); startOff.pop(); endPiece.pop(); endOff.pop();
    }
    return { text, startPiece, startOff, endPiece, endOff };
  }

  // Map [from, to] in indexed.text back to [startPiece, startOff, endPiece, endOff] in the original items.
  function mapMatch(indexed, from, to) {
    if (!indexed.text.length) return [0, 0, 0, 0];
    if (to <= from) {
      const i = Math.min(from, indexed.text.length - 1);
      return [indexed.startPiece[i], indexed.startOff[i], indexed.startPiece[i], indexed.startOff[i]];
    }
    const last = Math.min(to - 1, indexed.text.length - 1);
    return [indexed.startPiece[from], indexed.startOff[from], indexed.endPiece[last], indexed.endOff[last]];
  }

  // Search one indexed block. Plain text runs in O(N) with indexOf; regex uses AppFind when available.
  function searchBlock(q, indexed) {
    if (!q || !q.text || !indexed.text) return [];
    const text = indexed.text;
    if (q.regex) {
      const F = root.AppFind;
      if (!F) return [];
      return F.all({ ...q, text: q.text.normalize("NFKC") }, text).map(([a, b]) => [a, b]);
    }
    const normQ = (q.case ? q.text.normalize("NFKC") : q.text.normalize("NFKC").toLowerCase()).replace(/\s+/g, " ");
    if (!normQ.trim()) return [];
    const out = [];
    for (let at = 0; (at = text.indexOf(normQ, at)) >= 0;) {
      const end = at + normQ.length;
      if (q.word && !whole(text, at, end)) { at += text.codePointAt(at) > 0xffff ? 2 : 1; continue; }
      out.push([at, end]);
      at = end;
    }
    return out;
  }

  // Append NFKC + lowercase letters/digits of a raw cluster to `letters`, returning the new length.
  function clusterLetters(raw) {
    const s = raw.normalize("NFKC").toLowerCase();
    let out = "";
    for (const ch of s) if (ALNUM.test(ch)) out += ch;
    return out;
  }

  // Scan a live block's text once -> { letters, posToLetter }.
  function lettersOfLive(text) {
    const n = text.length, posToLetter = new Int32Array(n + 1);
    let letters = "", i = 0;
    while (i < n) {
      posToLetter[i] = letters.length;
      const cp = text.codePointAt(i), w = cp > 0xffff ? 2 : 1;
      if (cp < 0x80 && (i + 1 >= n || text.charCodeAt(i + 1) < 0x300)) {
        if ((cp >= 48 && cp <= 57) || (cp >= 97 && cp <= 122)) letters += text[i];
        else if (cp >= 65 && cp <= 90) letters += String.fromCharCode(cp + 32);
        i++;
        continue;
      }
      let end = i + w;
      while (end < n && isMarkAt(text, end)) end += text.codePointAt(end) > 0xffff ? 2 : 1;
      for (let j = i + 1; j < end; j++) posToLetter[j] = letters.length;
      letters += clusterLetters(text.slice(i, end));
      i = end;
    }
    posToLetter[n] = letters.length;
    return { letters, posToLetter };
  }

  // Scan a Markdown block's source text once -> { letters, posToLetter, hidden }.
  // Skips and marks as hidden: HTML comments <!--...-->, link/image destinations ](...), HTML tags <...> (not autolinks),
  // Pandoc attribute blocks {#...}/{....}, and code-fence marker lines.
  function stripSource(src) {
    const n = src.length, hidden = new Uint8Array(n), posToLetter = new Int32Array(n + 1);
    const markHidden = (a, b) => { for (let k = a; k < b && k < n; k++) hidden[k] = 1; };

    let i = 0, inFence = false, fenceChar = "", fenceLen = 0;
    while (i < n) {
      // Check line start for fenced code blocks
      if (i === 0 || src.charCodeAt(i - 1) === 10) {
        let j = i;
        while (j < n && (src[j] === " " || src[j] === "\t") && j - i < 3) j++;
        const ch = src[j];
        if (ch === "`" || ch === "~") {
          let k = j;
          while (k < n && src[k] === ch) k++;
          const len = k - j;
          if (len >= 3) {
            const nl = src.indexOf("\n", k), lineEnd = nl < 0 ? n : nl;
            if (!inFence) {
              inFence = true; fenceChar = ch; fenceLen = len;
              markHidden(i, lineEnd); i = lineEnd + 1; continue;
            } else if (ch === fenceChar && len >= fenceLen && !src.slice(k, lineEnd).trim()) {
              inFence = false;
              markHidden(i, lineEnd); i = lineEnd + 1; continue;
            }
          }
        }
      }
      if (inFence) { i++; continue; }

      const c = src[i];
      // Backslash escape: skip the backslash, keep the escaped character
      if (c === "\\" && i + 1 < n) { i += 2; continue; }
      // Inline code span: content is visible, skip markup scanning inside it
      if (c === "`") {
        let k = i;
        while (k < n && src[k] === "`") k++;
        const ticks = src.slice(i, k), close = src.indexOf(ticks, k);
        if (close >= 0) { i = close + ticks.length; continue; }
        i = k; continue;
      }
      // HTML comment <!-- ... -->
      if (c === "<" && src.startsWith("<!--", i)) {
        const end = src.indexOf("-->", i + 4);
        const to = end >= 0 ? end + 3 : n;
        markHidden(i, to); i = to; continue;
      }
      // HTML tag (not autolink <https://...> or <mailto:...>)
      if (c === "<" && i + 1 < n && /[A-Za-z/!]/.test(src[i + 1])) {
        const end = src.indexOf(">", i + 1);
        if (end > i + 1 && !src.slice(i, end).includes("\n")) {
          const inner = src.slice(i + 1, end);
          if (!/^(https?:\/\/|mailto:)/i.test(inner)) {
            markHidden(i, end + 1); i = end + 1; continue;
          }
        }
      }
      // Link / image destination ](...)
      if (c === "]" && i + 1 < n && src[i + 1] === "(") {
        let k = i + 2, depth = 1;
        while (k < n && depth > 0 && src[k] !== "\n") {
          if (src[k] === "\\" && k + 1 < n) { k += 2; continue; }
          if (src[k] === "(") depth++;
          else if (src[k] === ")") depth--;
          k++;
        }
        if (depth === 0) { markHidden(i + 1, k); i = k; continue; }
      }
      // Pandoc attribute block {#id ...} or {.class ...}
      if (c === "{" && i + 1 < n && (src[i + 1] === "#" || src[i + 1] === ".")) {
        const end = src.indexOf("}", i + 1);
        if (end > i + 1 && !src.slice(i, end).includes("\n")) {
          markHidden(i, end + 1); i = end + 1; continue;
        }
      }
      i++;
    }

    let letters = "";
    i = 0;
    while (i < n) {
      posToLetter[i] = letters.length;
      if (hidden[i]) { i++; continue; }
      const cp = src.codePointAt(i), w = cp > 0xffff ? 2 : 1;
      if (cp < 0x80 && (i + 1 >= n || src.charCodeAt(i + 1) < 0x300)) {
        if ((cp >= 48 && cp <= 57) || (cp >= 97 && cp <= 122)) letters += src[i];
        else if (cp >= 65 && cp <= 90) letters += String.fromCharCode(cp + 32);
        i++;
        continue;
      }
      let end = i + w;
      while (end < n && !hidden[end] && isMarkAt(src, end)) end += src.codePointAt(end) > 0xffff ? 2 : 1;
      for (let j = i + 1; j < end; j++) posToLetter[j] = letters.length;
      letters += clusterLetters(src.slice(i, end));
      i = end;
    }
    posToLetter[n] = letters.length;
    return { letters, posToLetter, hidden };
  }

  // Conservative similarity score for pairing a text match and a live match by their surrounding letters.
  // Returns 0 when incompatible, > 0 when compatible (higher = stronger match).
  function contextScore(tBefore, tAfter, lBefore, lAfter) {
    const preFull = tBefore === lBefore, postFull = tAfter === lAfter;
    let preMatch = 0;
    for (let i = tBefore.length - 1, j = lBefore.length - 1; i >= 0 && j >= 0 && tBefore[i] === lBefore[j]; i--, j--) preMatch++;
    let postMatch = 0;
    for (let i = 0; i < tAfter.length && i < lAfter.length && tAfter[i] === lAfter[i]; i++) postMatch++;

    if (preFull && postFull) return 200 + preMatch + postMatch;
    if (preFull && tBefore.length >= 2) return 100 + preMatch + postMatch;
    if (postFull && tAfter.length >= 2) return 100 + preMatch + postMatch;
    if (preMatch >= 3 && postMatch >= 3) return 50 + preMatch + postMatch;
    if (preFull && tBefore.length >= 1 && (tAfter.length === 0 || lAfter.length === 0 || postMatch > 0)) return 80 + preMatch + postMatch;
    if (postFull && tAfter.length >= 1 && (tBefore.length === 0 || lBefore.length === 0 || preMatch > 0)) return 80 + preMatch + postMatch;
    // Sub-block (e.g. a <tr> sharing its <table>'s lines): one side matches completely up to the sub-block boundary
    const preBound = Math.min(tBefore.length, lBefore.length), postBound = Math.min(tAfter.length, lAfter.length);
    if (preMatch >= 3 && preMatch === preBound && (postBound === 0 || postMatch > 0)) return 70 + preMatch + postMatch;
    if (postMatch >= 3 && postMatch === postBound && (preBound === 0 || preMatch > 0)) return 70 + preMatch + postMatch;
    return 0;
  }

  // Monotonic alignment of text candidates `T` and live candidates `L` within one block.
  // Uses exact DP for normal blocks and O(T + L) greedy lookahead when T * L is huge (e.g. 5,000 matches in one paragraph).
  function alignBlock(tCands, lCands) {
    const T = tCands.length, L = lCands.length, pairs = [];
    if (!T || !L) return pairs;
    if (T * L <= 4000) {
      const W = L + 1;
      const dp = new Int32Array((T + 1) * W);
      const take = new Uint8Array((T + 1) * W);
      for (let i = 1; i <= T; i++) {
        const tc = tCands[i - 1], row = i * W, prev = (i - 1) * W;
        for (let j = 1; j <= L; j++) {
          let best = dp[prev + j], dir = 1;
          if (dp[row + j - 1] > best) { best = dp[row + j - 1]; dir = 2; }
          const sc = contextScore(tc.before, tc.after, lCands[j - 1].before, lCands[j - 1].after);
          if (sc > 0 && dp[prev + j - 1] + sc > best) { best = dp[prev + j - 1] + sc; dir = 3; }
          dp[row + j] = best; take[row + j] = dir;
        }
      }
      for (let i = T, j = L; i > 0 && j > 0;) {
        const dir = take[i * W + j];
        if (dir === 3) { pairs.push([i - 1, j - 1]); i--; j--; }
        else if (dir === 1) i--;
        else j--;
      }
      pairs.reverse();
      return pairs;
    }
    // Fast linear greedy scan with small lookahead window for huge single-block match counts
    let j = 0;
    const WINDOW = 8;
    for (let i = 0; i < T && j < L; i++) {
      const tc = tCands[i];
      let bestJ = -1, bestSc = 0;
      const lim = Math.min(L, j + WINDOW);
      for (let k = j; k < lim; k++) {
        const sc = contextScore(tc.before, tc.after, lCands[k].before, lCands[k].after);
        if (sc > bestSc) { bestSc = sc; bestJ = k; if (sc >= 200) break; }
      }
      if (bestJ >= 0) { pairs.push([i, bestJ]); j = bestJ + 1; }
    }
    return pairs;
  }

  // Pair text matches with live view block matches and produce one combined list of places in text order.
  // `text`: full source string; `textPlaces`: flat [from0, to0, ...];
  // `blocks`: [{ lines: [first, last] | null, text: string, matches: [[from, to], ...] }].
  function pair({ text = "", textPlaces = [], blocks = [], contextLetters = CONTEXT_LETTERS }) {
    // 1. Line start offsets of `text` (1-based line i starts at starts[i - 1])
    const starts = [0];
    for (let at = 0; (at = text.indexOf("\n", at)) >= 0; at++) starts.push(at + 1);
    const totalLines = starts.length;
    const lineStart = l => starts[Math.max(0, Math.min(l - 1, totalLines - 1))];
    const lineEnd = l => (l < totalLines ? starts[l] - 1 : text.length);

    // 2. Compute 1-based line for each text match in one linear pass
    const nText = textPlaces.length / 2;
    const tLines = new Int32Array(nText);
    let curLine = 1, curAt = 0;
    for (let i = 0; i < nText; i++) {
      const p = textPlaces[2 * i];
      for (let nl; (nl = text.indexOf("\n", curAt)) >= 0 && nl < p; curAt = nl + 1) curLine++;
      tLines[i] = curLine;
    }

    const textPairedTo = new Int32Array(nText).fill(-1);  // blockIndex if paired
    const textPairedLive = new Int32Array(nText).fill(-1); // liveIndex inside block if paired
    const textOwnerBlock = new Int32Array(nText).fill(-1); // block covering line (even if unpaired)
    const livePaired = blocks.map(b => new Uint8Array((b.matches || []).length));
    const srcCache = new Map();

    // Binary search for first text match with tLines[idx] >= targetLine
    const firstTextAtLine = targetLine => {
      let lo = 0, hi = nText;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (tLines[mid] < targetLine) lo = mid + 1; else hi = mid; }
      return lo;
    };

    // 3. Pair each live block against unpaired text matches in its lines
    for (let bi = 0; bi < blocks.length; bi++) {
      const b = blocks[bi];
      if (!b.lines) continue;
      const [a, end] = b.lines;
      const lo = firstTextAtLine(a);
      let hi = lo;
      while (hi < nText && tLines[hi] <= end) {
        if (textOwnerBlock[hi] === -1) textOwnerBlock[hi] = bi;
        hi++;
      }
      const liveMatches = b.matches || [];
      if (lo === hi || !liveMatches.length) continue;

      const key = a + ":" + end;
      let srcInfo = srcCache.get(key);
      if (!srcInfo) {
        const bStart = lineStart(a), bEnd = lineEnd(end);
        srcInfo = { bStart, ...stripSource(text.slice(bStart, bEnd)) };
        srcCache.set(key, srcInfo);
      }
      const { bStart, letters: sLetters, posToLetter: sMap, hidden: sHidden } = srcInfo;

      const tCands = [];
      for (let ti = lo; ti < hi; ti++) {
        if (textPairedTo[ti] !== -1) continue;
        const relA = Math.max(0, textPlaces[2 * ti] - bStart);
        const relB = Math.min(sMap.length - 1, Math.max(relA, textPlaces[2 * ti + 1] - bStart));
        // A match strictly inside non-rendered markup (comment, link URL, tag, attribute) cannot pair with the live view
        let allHidden = relB > relA;
        for (let k = relA; k < relB; k++) if (!sHidden[k]) { allHidden = false; break; }
        if (allHidden) continue;
        const la = sMap[relA], lb = sMap[relB];
        tCands.push({
          ti,
          before: sLetters.slice(Math.max(0, la - contextLetters), la),
          after: sLetters.slice(lb, lb + contextLetters),
        });
      }
      if (!tCands.length) continue;

      const { letters: lLetters, posToLetter: lMap } = lettersOfLive(b.text || "");
      const lCands = liveMatches.map(([from, to], li) => {
        const la = lMap[Math.max(0, Math.min(from, lMap.length - 1))];
        const lb = lMap[Math.max(0, Math.min(to, lMap.length - 1))];
        return {
          li,
          before: lLetters.slice(Math.max(0, la - contextLetters), la),
          after: lLetters.slice(lb, lb + contextLetters),
        };
      });

      for (const [ci, lj] of alignBlock(tCands, lCands)) {
        const ti = tCands[ci].ti, li = lCands[lj].li;
        textPairedTo[ti] = bi;
        textPairedLive[ti] = li;
        livePaired[bi][li] = 1;
      }
    }

    // Index of blocks that have lines, for locating the block after a comment/front-matter match
    const linedBlocks = [];
    for (let bi = 0; bi < blocks.length; bi++) if (blocks[bi].lines) linedBlocks.push(bi);
    const blockAfterLine = line => {
      if (!linedBlocks.length) return -1;
      let lo = 0, hi = linedBlocks.length;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (blocks[linedBlocks[mid]].lines[0] <= line) lo = mid + 1; else hi = mid; }
      return lo < linedBlocks.length ? linedBlocks[lo] : linedBlocks[linedBlocks.length - 1];
    };

    // 4. Collect unpaired live-only places with their anchor line (end line of their block, or preceding block's end line)
    const liveOnly = [];
    let lastEndLine = 0;
    for (let bi = 0; bi < blocks.length; bi++) {
      const b = blocks[bi], matches = b.matches || [];
      if (b.lines) lastEndLine = Math.max(lastEndLine, b.lines[1]);
      const anchor = b.lines ? b.lines[1] : lastEndLine;
      const line = b.lines ? b.lines[0] : 0;
      for (let li = 0; li < matches.length; li++) {
        if (livePaired[bi][li]) continue;
        liveOnly.push({
          anchor,
          place: {
            kind: "live",
            textIndex: -1, textFrom: -1, textTo: -1,
            line,
            blockIndex: bi,
            liveIndex: li, liveFrom: matches[li][0], liveTo: matches[li][1],
            afterBlockIndex: -1,
          },
        });
      }
    }

    // 5. Interleave text places (in text order) and live-only places (each after those of its block)
    const out = [];
    let t = 0, l = 0;
    const emitText = ti => {
      const bi = textPairedTo[ti];
      if (bi !== -1) {
        const li = textPairedLive[ti], m = blocks[bi].matches[li];
        out.push({
          kind: "both",
          textIndex: ti, textFrom: textPlaces[2 * ti], textTo: textPlaces[2 * ti + 1],
          line: tLines[ti],
          blockIndex: bi,
          liveIndex: li, liveFrom: m[0], liveTo: m[1],
          afterBlockIndex: -1,
        });
      } else {
        const owner = textOwnerBlock[ti];
        out.push({
          kind: "text",
          textIndex: ti, textFrom: textPlaces[2 * ti], textTo: textPlaces[2 * ti + 1],
          line: tLines[ti],
          blockIndex: owner,
          liveIndex: -1, liveFrom: -1, liveTo: -1,
          afterBlockIndex: owner === -1 ? blockAfterLine(tLines[ti]) : -1,
        });
      }
    };

    while (t < nText && l < liveOnly.length) {
      if (tLines[t] <= liveOnly[l].anchor) { emitText(t++); }
      else { out.push(liveOnly[l++].place); }
    }
    while (t < nText) emitText(t++);
    while (l < liveOnly.length) out.push(liveOnly[l++].place);
    return out;
  }

  root.AppFindPairs = { CONTEXT_LETTERS, indexBlock, mapMatch, searchBlock, stripSource, lettersOfLive, pair };
})(typeof window === "undefined" ? globalThis : window);
