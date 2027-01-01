// node tests/convert-browser.cjs PYTHON [SCREENSHOTS] --copy-picture
const assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path");
module.exports = async (page, project, out) => {
  const strip = page.locator("#outsidePicture"), editor = page.locator("#editor .cm-content");
  const copy = strip.getByRole("button", {name:"Copy It In"});
  await page.locator("#live img, #live .outsideAlt").first().waitFor({state:"attached"});
  await copy.waitFor({timeout:2500});
  assert.match(await strip.innerText(), /D:\\Photos/);
  const before = await editor.innerText();
  assert.ok(!fs.existsSync(path.join(project,"images")));
  if (out) await page.locator("#liveView").screenshot({path:path.join(out,"14.png")});
  async function choose(buffer) {
    const pick = page.waitForEvent("filechooser");
    await copy.focus(); await page.keyboard.press("Enter");
    await (await pick).setFiles({name:"harbour.png",mimeType:"image/png",buffer});
  }
  await choose(Buffer.from("bad"));
  await strip.getByRole("alert").waitFor();
  assert.ok(!fs.existsSync(path.join(project,"images")));
  await choose(Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=","base64"));
  const undo = strip.getByRole("button", {name:"Undo"});
  await undo.waitFor();
  assert.ok(fs.existsSync(path.join(project,"images","harbour.png")));
  assert.equal(await editor.innerText(),before.replace("D:\\Photos\\harbour.png","images/harbour.png"));
  await page.waitForFunction(()=>document.querySelector("#live img")?.naturalWidth);
  if (out) await page.locator("#liveView").screenshot({path:path.join(out,"15.png")});
  await undo.click();
  assert.equal(await editor.innerText(),before);
  await copy.waitFor();
};
