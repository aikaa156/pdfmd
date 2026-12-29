// The print window with a PDF whose picture is JPEG 2000, and with one that the server cannot lay out.
// node tests/reader-print.cjs PYTHON, as tests/reader-browser.cjs: Playwright, a Python with pypdf, EDGE_EXE.
const { chromium } = require("playwright"), cp = require("node:child_process"), fs = require("node:fs"), os = require("node:os");
const path = require("node:path"), rl = require("node:readline"), assert = require("node:assert/strict");
const BLACK = "AAAADGpQICANCocKAAAAFGZ0eXBqcDIgAAAAAGpwMiAAAAAtanAyaAAAABZpaGRyAAAAIAAAACAAAwcHAAAAAAAPY29scgEAAAAAABAAAACTanAyY/9P/1EALwAAAAAAIAAAACAAAAAAAAAAAAAAACAAAAAgAAAAAAAAAAAAAwcBAQcBAQcBAf9SAAwAAAABAQAEBAAB/1wABEBA/2QAJQABQ3JlYXRlZCBieSBPcGVuSlBFRyB2ZXJzaW9uIDIuNS40/5AACgAAAAAAGwAB/5PfgEARUFSv/2+PjYCA/9k=";        // 32 x 32 black points
const MAKE = `
import base64, sys
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject as N, NumberObject as I, StreamObject
w = PdfWriter(); page = w.add_blank_page(300, 400); picture = StreamObject(); picture._data = base64.b64decode(sys.argv[2])
picture.update({N("/Type"): N("/XObject"), N("/Subtype"): N("/Image"), N("/Width"): I(32), N("/Height"): I(32),
                N("/BitsPerComponent"): I(8), N("/ColorSpace"): N("/DeviceRGB"), N("/Filter"): N("/JPXDecode")})
draw = DecodedStreamObject(); draw.set_data(b"q 300 0 0 400 0 0 cm /P Do Q")
page[N("/Resources")] = DictionaryObject({N("/XObject"): DictionaryObject({N("/P"): w._add_object(picture)})})
page[N("/Contents")] = w._add_object(draw); w.write(sys.argv[1] + "/scan.pdf")
w = PdfWriter(); w.add_blank_page(300, 400); w.encrypt("key", algorithm="RC4-128"); w.write(sys.argv[1] + "/locked.pdf")
`;
// The script that the Windows window puts into the page, read from its source.
const SHELL = fs.readFileSync(path.resolve(__dirname, "../gui/win/Sources/Window/MainWindow.Page.cs"), "utf8").split('NativeScriptTemplate = """')[1].split('""";')[0]
  .replace("@@CHORD@@", "{}").replace("@@LABEL@@", '""').replace("@@ROOM@@", "{right:138,height:40}").replace("@@KEEP@@", "false").replace(/@@[A-Z]+@@/g, "null");
(async () => {
  const py = process.argv[2] || "python3", project = fs.mkdtempSync(path.join(os.tmpdir(), "reader-print-"));
  cp.execFileSync(py, ["-c", MAKE, project, BLACK]);
  const server = cp.spawn(py, ["-B", "-X", "utf8", path.resolve(__dirname, "../pdfmd.py"), "--serve", project], { stdio: ["ignore", "pipe", "ignore"], windowsHide: true });
  let browser;
  try {
    const address = await new Promise((yes, no) => {
      rl.createInterface({ input: server.stdout }).on("line", s => { if (s.startsWith("{")) yes(JSON.parse(s).url); });
      server.on("exit", () => no(new Error("the server stopped")));
    });
    browser = await chromium.launch({ executablePath: process.env.EDGE_EXE, headless: true, args: ["--no-first-run", "--disable-background-networking"] });
    const open = async (file, native) => {
      const page = await browser.newPage({ locale: "en-US" }), u = new URL(address);
      if (native) await page.addInitScript({ content: "window.chrome = window.chrome || {}; window.chrome.webview = { postMessage() {}, addEventListener() {} };" + SHELL });
      u.searchParams.set("open", file); u.searchParams.set("reader", "1"); await page.goto(u.href);
      return page;
    };
    const scan = await open("scan.pdf");
    await scan.locator(".pdfPage canvas").first().waitFor(); await scan.keyboard.press("Control+p");
    await scan.locator(".sheetPreview canvas").first().waitFor();
    const dark = () => scan.evaluate(() => { const c = document.querySelector(".sheetPreview canvas"), d = c.getContext("2d").getImageData(c.width / 2, c.height / 2, 1, 1).data; return d[0]; });
    assert.ok(await dark() < 60, "a JPEG 2000 picture must be in the preview, which is what gets printed");
    for (const native of [false, true]) {
      const page = await open("locked.pdf", native);
      await page.getByLabel("Password", { exact: true }).fill("key"); await page.keyboard.press("Enter");
      await page.locator(".pdfPage canvas").first().waitFor(); await page.keyboard.press("Control+p");
      await page.getByText("The system can print it as it is.").waitFor();
      assert.ok(await page.getByRole("button", { name: "Save PDF" }).isDisabled());
      const system = page.getByRole("button", { name: "System print…" });
      assert.ok(await system.isEnabled()); await system.click();
      await page.locator("iframe#readerPrint").waitFor({ state: "attached" });
      await page.locator("dialog.readerPrint").waitFor({ state: "detached" });
    }
    console.log("Scans and PDFs that cannot be laid out can be printed");
  } finally { if (browser) await browser.close(); server.kill(); fs.rmSync(project, { recursive: true, force: true }); }
})().catch(e => { console.error(e.stack.slice(0, 600)); process.exitCode = 1; });
