// node tests/convert-browser.cjs PYTHON --paste
const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path');
module.exports=async (page,project)=>{
  const editor=page.locator('#editor .cm-content');
  await editor.focus();await page.keyboard.press('Control+End');
  const before=await editor.innerText();
  const paste=()=>editor.evaluate(e=>{
    const dt=new DataTransfer(), png=Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=='), c=>c.charCodeAt(0));
    dt.items.add(new File([png],"image.png",{type:"image/png"}));
    e.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}));
  });
  await paste();
  await page.waitForFunction(()=>document.querySelector('#editor .cm-content').textContent.includes('![](images/report-1.png)'),null,{timeout:3500});
  assert.ok(fs.existsSync(path.join(project,'images','report-1.png')));
  await page.keyboard.press("Control+z");assert.equal(await editor.innerText(),before);
  await page.keyboard.press("Control+y");
  assert.match(await editor.innerText(),/report-1.png/);
  await page.route('**/api/paste-picture?*',async route=>{
    const response=await route.fetch();
    await page.keyboard.type("other");
    await route.fulfill({response});
  });
  await paste();await page.waitForFunction(()=>document.querySelector('#editor .cm-content').textContent.includes('other'));
  await page.getByText(/No link inserted/).waitFor();assert.doesNotMatch(await editor.innerText(),/report-2.png/);
};
