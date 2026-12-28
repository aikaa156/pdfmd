// node page_in_browser.js BROWSER URL [SCREENSHOT] < SCRIPT: opens URL in a browser without a window (PAGE_SIZE, 1280,800), with a profile of its own that is taken away again, runs SCRIPT in the
// page (the body of an async function; what it returns is printed as JSON) and ends the browser. Needs node 22 or newer (its WebSocket) and Chrome, Chromium or Edge.
const {spawn} = require("node:child_process"), fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const [browser, url, shot] = process.argv.slice(2), script = fs.readFileSync(0, "utf8"), LIMIT = +(process.env.PAGE_SECONDS || 60) * 1000;
const profile = fs.mkdtempSync(path.join(os.tmpdir(), "page-")), run = spawn(browser, ["--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check",
  "--disable-background-networking", "--disable-component-update", "--disable-sync", "--window-size=" + (process.env.PAGE_SIZE || "1280,800"), "about:blank"], {stdio: ["ignore", "ignore", "pipe"]});
const late = setTimeout(() => { console.error("no answer in time"); end(3); }, LIMIT);
function end(code) { clearTimeout(late); run.once("exit", () => { try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 10, retryDelay: 100}); } catch { /* a helper still writes in it: the system's temp folder */ } process.exit(code); }); run.kill(); }
let said = "";
run.stderr.on("data", async bytes => {
  said += bytes; const at = /ws:\/\/\S+(?=\s)/.exec(said); if (!at || run.found) return;
  run.found = true;
  const socket = new WebSocket(at[0]), waiting = new Map(), events = new Map(); let n = 0, session;
  const ask = (method, params = {}) => new Promise((ok, no) => { waiting.set(++n, [ok, no]); socket.send(JSON.stringify({id: n, method, params, ...(session ? {sessionId: session} : {})})); });
  socket.onmessage = m => {
    const d = JSON.parse(m.data), w = waiting.get(d.id);
    if (w) { waiting.delete(d.id); d.error ? w[1](new Error(d.error.message)) : w[0](d.result); } else events.get(d.method)?.();
  };
  try {
    await new Promise((r, no) => { socket.onopen = r; socket.onerror = () => no(new Error("the browser does not answer")); });
    const {targetInfos} = await ask("Target.getTargets"), page = targetInfos.find(t => t.type === "page");
    session = (await ask("Target.attachToTarget", {targetId: page.targetId, flatten: true})).sessionId;
    await ask("Page.enable"); const loaded = new Promise(r => events.set("Page.loadEventFired", r));
    await ask("Page.navigate", {url}); await loaded;
    const r = await ask("Runtime.evaluate", {expression: `(async () => {${script}\n})()`, awaitPromise: true, returnByValue: true});
    if (shot) fs.writeFileSync(shot, Buffer.from((await ask("Page.captureScreenshot", {format: "png"})).data, "base64"));
    if (r.exceptionDetails) { console.error(r.exceptionDetails.exception?.description || r.exceptionDetails.text); end(1); return; }
    console.log(JSON.stringify(r.result.value ?? null)); end(0);
  } catch (e) { console.error(e); end(1); }
});
run.on("error", e => { console.error(e.message); process.exit(2); });
