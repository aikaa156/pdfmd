// From the repository root, node tests/reader-browser.cjs PYTHON [SCREENSHOT_FOLDER].
// Needs Playwright and a Python with pypdf. EDGE_EXE may name an installed browser.
const {chromium}=require('playwright'), fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),rl=require('node:readline'),assert=require('node:assert/strict');
async function test(layout){
const py=process.argv[2]||'python',out=process.argv[3];
const scratch=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'reader-'));
const project=path.join(scratch,'project');fs.mkdirSync(project);
const file='Сынақ & 1.PDF', pdf=path.join(project,file);
if(layout) cp.execFileSync(py,['-c',"from pypdf import PdfReader,PdfWriter;import sys;d=PdfReader('gui/web/fixtures/report.pdf');w=PdfWriter();[w.append(d) for _ in range(5)];w.write(sys.argv[1])",pdf]);
else fs.copyFileSync('gui/web/fixtures/report.pdf',pdf);
fs.copyFileSync(pdf,path.join(project,'neighbour.pdf'));
fs.writeFileSync(path.join(project,'Other notes.md'),'# Other notes\n\nA separate document.');
const server=cp.spawn(py,['-B','-X','utf8',path.resolve('pdfmd.py'),'--serve',project],{windowsHide:true,stdio:['ignore','pipe','ignore'],env:{...process.env,TMP:scratch,TEMP:scratch,APPDATA:scratch,LOCALAPPDATA:scratch,XDG_CACHE_HOME:scratch,XDG_CONFIG_HOME:scratch,XDG_DATA_HOME:scratch,XDG_STATE_HOME:scratch,PDFMD_READER_FILE:file,PDFMD_SERVE_PARENT:String(process.pid)}});
let browser;
try{
const u=new URL(await Promise.race([new Promise((resolve,reject)=>{
const lines=rl.createInterface({input:server.stdout});lines.on('line',s=>{if(s.startsWith('{'))resolve(JSON.parse(s).url)});server.on('exit',()=>reject(new Error('server stopped')));
}),new Promise((_,reject)=>setTimeout(()=>reject(new Error('server startup timed out')),25000).unref())]));
if(u.hostname!=='127.0.0.1'&&u.hostname!=='localhost')throw Error('unexpected host');
browser=await chromium.launch({executablePath:process.env.EDGE_EXE,headless:true,args:['--no-first-run','--disable-background-networking']});
const page=await browser.newPage({locale:'en-US',viewport:{width:1440,height:900},colorScheme:'light'});
page.setDefaultTimeout(12000);
await page.route('**/*',r=>new URL(r.request().url()).origin===u.origin?r.continue():r.abort());
u.searchParams.set('open',file);u.searchParams.set('reader','1');
await page.goto(u.href);page.on('pageerror',e=>console.log(e.message));
if(layout){
  const original=fs.readFileSync(pdf);
  for(const [bytes,reason] of [['','The file is empty.'],['<!doctype html><html>','This is a web page'],['%PDF-1.7','The end of the file is missing'],['bad%%EOF','The file is damaged']]){
    fs.writeFileSync(pdf,bytes);await page.reload();
    await page.waitForFunction(()=>document.body.innerText.includes('cannot be shown')||document.body.innerText.includes("can't be opened"));
    assert.ok((await page.locator('body').innerText()).includes(reason),reason);
    const retry = page.getByText('Try Again',{exact:true});
    assert.equal(await retry.evaluate(b=>getComputedStyle(b).backgroundColor),'rgb(255, 255, 255)');
    assert.equal(await page.getByTitle('Undo the last mark').evaluate(b=>getComputedStyle(b).opacity),'0.34');
  }
  cp.execFileSync(py,['-c',"from pypdf import PdfWriter;import sys;w=PdfWriter();w.add_blank_page(300,400);w.encrypt('ключ ',algorithm='AES-256');w.write(sys.argv[1])",pdf]);
  await page.getByText('Try Again',{exact:true}).click();
  const password=page.getByLabel('Password',{exact:true});
  await password.waitFor();assert.ok(await password.evaluate(p=>p===document.activeElement && p.type==='password' && !p.spellcheck));
  await password.fill('ключ');await password.press('Enter');
  await page.getByText(/Check capital letters/).waitFor();
  assert.deepEqual(await password.evaluate(p=>[p.value,p.selectionStart,p.selectionEnd]),['ключ',0,4]);
  await password.fill('ключ ');await password.press('Enter');
  await page.locator('.pdfPage canvas').first().waitFor();
  assert.equal(await password.count(),0);
  assert.ok(await page.getByTitle('Pen',{exact:true}).isDisabled());
  await page.getByTitle('Contents',{exact:true}).click();
  assert.equal(await page.getByRole('button',{name:'Bookmarks'}).count(),0);
  // The original is valid apart from its missing trailer marker. Let pdf.js recover it.
  fs.writeFileSync(pdf,original.subarray(0,original.lastIndexOf('%%EOF')));
  await page.reload();await page.locator('.pdfPage canvas').first().waitFor();
  assert.equal(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage,decodeURIComponent(location.href)]).includes('ключ')),false);
  fs.writeFileSync(pdf,original);await page.reload();
}
if(layout){
  await page.locator('.pdfPage canvas').first().waitFor();
  await page.keyboard.press('Control+p');
  const sheets=page.getByRole('dialog',{name:'Print'});
  await sheets.locator('canvas').first().waitFor();
  assert.equal(await sheets.locator('figure').count(),5);
  assert.equal(await sheets.getByRole('button',{name:'Booklet'}).count(),1);
  for (const [button,sides,total] of [['2 per sheet',3,'3 sheets'],['4 per sheet',2,'2 sheets'],
    ['Booklet',4,'2 sheets'],['Cut up',5,'5 sheets'],['Poster',20,'20 sheets'],['Normal',5,'5 sheets']]) {
    await sheets.getByRole('button',{name:button,exact:true}).click();
    await sheets.locator('canvas').first().waitFor();
    assert.equal(await sheets.locator('figure').count(),sides);
    assert.ok((await sheets.locator('footer').innerText()).includes(total));
    if(button==='Booklet') assert.equal(await sheets.locator('figure').nth(1).innerText(),'Sheet 1, back');
    if(button==='Cut up') {
      await sheets.getByLabel('Copies per sheet').selectOption('3');
      await sheets.locator('canvas').first().waitFor();
    }
  }
  await sheets.getByText('This one',{exact:true}).click();
  await sheets.locator('canvas').first().waitFor();
  assert.equal(await sheets.locator('figure').count(),1);
  await sheets.getByText('With marks',{exact:true}).click();
  await sheets.getByRole('alert').waitFor();
  assert.ok(await sheets.getByRole('button',{name:'Save PDF'}).isDisabled());
  await sheets.getByText('Cancel',{exact:true}).click();
  await sheets.waitFor({state:'detached'});
  const scheme=()=>page.locator('body').evaluate(b=>getComputedStyle(b).colorScheme);
  await page.emulateMedia({colorScheme:'dark'});
  await page.waitForTimeout(100);assert.equal(await scheme(),'dark');
  await page.setViewportSize({width:720,height:580});
  await page.locator('.pdfBar .zoom').waitFor({state:'hidden'});
  await page.getByTitle('Reader settings').click();
  const menu=page.locator('.readerSettings');
  assert.ok((await page.getByTitle('Go to a page',{exact:true}).innerText()).includes('/'));
  await menu.getByRole('radio',{name:'Light',exact:true}).check();
  const languages=menu.locator('.readerLanguage select');
  assert.deepEqual(await languages.locator('option').evaluateAll(options=>options.map(o=>o.value)),['system','en','ru','kk']);
  for(const [code,settings,pen,print,save,empty] of [
    ['ru','Настройки чтения','Перо','Печать','Сохранить PDF','Нет страниц с пометками.'],
    ['kk','Оқу параметрлері','Қалам','Басып шығару','PDF сақтау','Белгілері бар беттер жоқ.']]){
    await languages.selectOption(code);
    assert.equal(await page.locator('html').getAttribute('lang'),code);
    assert.equal(await page.getByTitle(settings).count(),1);
    assert.equal(await page.getByTitle(pen,{exact:true}).count(),1);
    await page.getByTitle(print,{exact:true}).click();
    const dialog=page.getByRole('dialog',{name:print});
    await dialog.locator('canvas').first().waitFor();
    assert.ok(await dialog.getByRole('button',{name:save}).isEnabled());
    assert.ok(await dialog.evaluate(d=>[...d.querySelectorAll('button,select,footer')].every(b=>b.scrollWidth<=b.clientWidth+1)));
    if(code==='ru'){
      assert.match(await dialog.locator('footer').innerText(),/5 листов/);
      await dialog.getByRole('button',{name:'Брошюра'}).click();
      await dialog.locator('canvas').first().waitFor();
      assert.match(await dialog.locator('footer').innerText(),/2 листа/);
      await dialog.getByRole('button',{name:'Эта',exact:true}).click();
      await dialog.locator('canvas').first().waitFor();
      assert.match(await dialog.locator('footer').innerText(),/1 лист/);
    }
    await dialog.locator('.sheetModes button').nth(2).click();
    await dialog.getByRole('alert').waitFor();
    assert.equal(await dialog.getByRole('alert').innerText(),empty);
    await page.keyboard.press('Escape');
    await page.keyboard.press('Control+f');
    const find=page.locator('.pdfFind input');
    await find.fill('missing-xyz-abc');
    await page.waitForFunction(()=>document.querySelector('.pdfFind [role=status]').textContent && !document.querySelector('.pdfFind [role=status]').textContent.endsWith('…'));
    assert.equal(await page.locator('.pdfFind [role=status]').textContent(),code==='ru'?'Не найдено':'Табылмады');
    await page.keyboard.press('Escape');
    await page.getByTitle(settings).click();
  }
  await languages.selectOption('en');
  assert.equal(await scheme(),'light');
  const before=await menu.locator('.zoom').innerText();
  await menu.getByTitle('Larger').click();
  assert.notEqual(await menu.locator('.zoom').innerText(),before);
  await menu.getByTitle('Fit the width').click();
  await page.setViewportSize({width:1440,height:900});
  await page.reload();await page.locator('.pdfPage canvas').first().waitFor();
  assert.equal(await scheme(),'light');
  assert.ok((await page.getByTitle('Go to a page',{exact:true}).innerText()).includes('of'));
}
const scope=await page.evaluate(async()=>Promise.all(['/api/project','/api/raw?path=neighbour.pdf','/api/pdf?path=neighbour.pdf'].map(async p=>(await fetch(p)).status)));
console.log("Project and sibling access",scope);
await page.locator('.pdfPage canvas').first().waitFor();
console.log("Project sidebar visible",await page.locator('#sidebar').isVisible(),"Build visible",await page.locator('#buildBtn').isVisible());
assert.deepEqual(scope,[403,403,403]);
assert.equal(await page.locator('#sidebar').isVisible(),false);
assert.equal(await page.locator('#buildBtn').isVisible(),false);
assert.equal((await page.locator('.pdfBar').boundingBox()).height,46,'Toolbar height');
assert.equal((await page.locator('.seg button').first().boundingBox()).width,36);
await page.getByRole("button",{name:"Contents",exact:true}).click();
await page.getByText('Reagents',{exact:true}).first().waitFor();
await page.getByRole("button",{name:"Contents",exact:true}).click();
if(layout){
assert.equal(await page.locator('.pageNo b').innerText(),'1','initial vertical page');
assert.ok(await page.evaluate(()=>[...document.querySelectorAll('.pdfPage')].every((p,i,a)=>
  !i || p.offsetTop > a[i-1].offsetTop)),'vertical page offsets must increase for virtual rendering');
assert.equal(await page.locator('.pdfPage').last().locator('canvas').count(),0);
const zoom = page.locator('.zooms .zoom');
assert.equal(await zoom.innerText(), '100 %', 'Open at natural size on a wide screen');
const desk = page.locator('.pdfPages');
const sheet = page.locator('.pdfPage').first();
assert.equal(Math.round((await sheet.boundingBox()).y - (await desk.boundingBox()).y), 20);
const last=await page.locator('.pdfPage').count();
for (const target of [last,1]) {
  await page.getByTitle('Go to a page',{exact:true}).click();
  await page.locator('input.pageNo').fill(String(target));
  await page.keyboard.press('Enter');
  const active=page.locator('.pdfPage').nth(target-1);
  await active.locator('canvas').waitFor();
  assert.ok(await active.evaluate(el=>el.getBoundingClientRect().top < innerHeight && el.getBoundingClientRect().bottom > 0));
  assert.equal(await page.locator('.pdfPage').nth(target===1?last-1:0).locator('canvas').count(),0);
}
await page.getByTitle('Larger',{exact:true}).click();
await page.reload();
await page.locator('.readerSpread canvas').first().waitFor();
assert.equal(await zoom.innerText(), '110 %', 'Remember manual zoom on reopen');
await page.getByRole('button',{name:'Reader settings'}).click();
await page.getByRole('button',{name:'Page layout'}).click({timeout:5000});
const fit=page.getByLabel('Page fitting',{exact:true}),flow=page.getByLabel('Scrolling',{exact:true}),spread=page.getByLabel('Pages per view',{exact:true});
await fit.selectOption('page'); await spread.selectOption('2'); await flow.selectOption('paged');
assert.equal(await page.locator('.pdfPage:visible').count(),2);
await page.keyboard.press('Escape');
await page.keyboard.press('PageDown'); await page.waitForTimeout(350);
assert.equal(await page.locator('.pageNo b').innerText(),'3');
await page.keyboard.press('PageDown');assert.equal(await page.locator('.pdfPage:visible').count(),1);
await page.getByRole('button',{name:'Reader settings'}).click();
await page.getByRole('button',{name:'Rotate clockwise',exact:true}).click();
const rect=await page.locator('.pdfPage:visible').boundingBox();assert.ok(rect.width>rect.height);
await page.getByRole('button',{name:'Reader settings'}).click();
await page.getByRole('button',{name:'Page layout'}).click();
await flow.selectOption('horizontal'); await spread.selectOption('1');
await page.waitForTimeout(400);
assert.ok(await page.locator('.pdfPages').evaluate(el=>el.scrollLeft>0));
console.log('Paging, spread, rotation, fitting and horizontal scrolling passed');
return;
}
await page.locator('button[title="Pen"]').click();
assert.equal(await page.locator('.readerQuick .dot').count(),4);
assert.equal(await page.locator('.readerQuick .wid').count(),3);
for (const width of [1252, 1200, 1000, 900, 720, 1440]) {
  await page.setViewportSize({width, height:900});
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const collision = await page.locator('.pdfBar').evaluate(bar => {
    const items = [...bar.children].filter(n => n.offsetWidth);
    return items.some((a, i) => items.slice(i+1).some(b => {
      const x = a.getBoundingClientRect(), y = b.getBoundingClientRect();
      return x.left < y.right && x.right > y.left;
    }));
  });
  assert.equal(collision, false, 'Toolbar overlap at ' + width);
}
await page.getByTitle('Pen 4.4 pt').click();
await page.getByTitle('Pen 2.6 pt').click();
await page.locator('.readerQuick .dot[aria-pressed=true]').click();
await page.getByLabel('Pen colour',{exact:true}).fill('#a632c9');
await page.getByLabel('Pen opacity',{exact:true}).fill('65');
assert.equal(await page.locator('.readerQuick .dot[aria-pressed=true]').getAttribute('title'), '#a632c9');
assert.equal(await page.locator('.readerQuick .dot').count(),5,'Keep preset colours alongside the custom colour');
await page.keyboard.press('Escape');
const r=await page.locator('.pdfPage canvas').first().boundingBox();
await page.mouse.move(r.x+131,r.y+194);await page.mouse.down();await page.mouse.move(r.x+244,r.y+199,{steps:14});await page.mouse.up();
await page.waitForFunction(()=>window.appDirty());
// A hidden reader drops page bitmaps without losing history or drawing again on resize.
await page.evaluate(()=>window.readerVisible?.(false));
assert.equal(await page.locator('.pdfPage canvas').count(),0,'inactive reader retained canvases');
const originalSize=page.viewportSize();
await page.setViewportSize({width:1100,height:760});
await page.waitForTimeout(250);
assert.equal(await page.locator('.pdfPage canvas').count(),0,'hidden resize rendered a page');
await page.setViewportSize(originalSize);
await page.evaluate(()=>{
  window.readerVisible(true);
  window.readerVisible(false);
  window.readerVisible(true);
});
await page.waitForSelector('.pdfPage canvas');
assert.ok(await page.evaluate(()=>window.appDirty()));
await page.keyboard.press('Control+z');assert.equal(await page.evaluate(()=>window.appDirty()),false);
await page.keyboard.press('Control+y');assert.equal(await page.evaluate(()=>window.appDirty()),true);
await page.keyboard.press('Control+s');await page.waitForFunction(()=>!window.appDirty());
assert.ok(fs.statSync(pdf).size>fs.statSync(path.join(project,'neighbour.pdf')).size);
await page.getByRole('button',{name:'Text box',exact:true}).click({timeout:2000});
await page.locator('.readerQuick .dot[aria-pressed=true]').click();
const sizes = page.getByRole('combobox',{name:'Font size',exact:true});
assert.equal(await sizes.count(),1,'Inline text size dropdown');
assert.equal(await sizes.locator('option').count(),27);
assert.notEqual(await sizes.evaluate(e=>getComputedStyle(e).backgroundImage),'none','Size dropdown shows the chevron');
await sizes.selectOption('16');
await sizes.selectOption('14');
await page.getByLabel('Text colour',{exact:true}).fill('#bf203a');
await page.getByLabel('Text opacity',{exact:true}).fill('75');
await page.getByLabel('Font family',{exact:true}).selectOption('Georgia');
await page.getByLabel('Other installed font').fill('Cambria');
await page.getByLabel('Other installed font').press('Tab');
await page.keyboard.press('Escape');await page.mouse.click(r.x+94,r.y+98);
await page.getByLabel('Annotation text').fill('Қазақша мәтін\nТест');
const note = page.locator('.pdfPage .textEditor');
assert.equal(await note.count(),1,'Text is edited directly on the page');
assert.equal(await note.locator('.noteHandle').count(),2);
const start = await note.boundingBox();
assert.ok(Math.abs(start.x-r.x-94)<2 && Math.abs(start.y-r.y-98)<2);
const handle = await note.locator('.noteHandle').last().boundingBox();
await page.mouse.move(handle.x+5,handle.y+5);await page.mouse.down();
await page.mouse.move(handle.x+45,handle.y+5,{steps:5});await page.mouse.up();
assert.ok((await note.boundingBox()).width > start.width+35);
await page.keyboard.press('Control+Enter');
assert.equal(await note.count(),0);
const prior=fs.readFileSync(pdf);
await page.getByRole('button',{name:'Print',exact:true}).click();
const panel=page.getByRole('dialog',{name:'Print'});
assert.equal(await panel.count(),1,'Print opens the sheet preview');
assert.equal((await panel.boundingBox()).width,960);
await panel.locator('canvas').waitFor();
assert.equal(await panel.getByText('Sheet 1',{exact:true}).count(),1);
const saveSheets=panel.getByRole('button',{name:'Save PDF'});
await panel.getByText('Numbers…',{exact:true}).click();
const range=panel.getByRole('textbox');
await range.fill('all');
await panel.locator('canvas,[role=alert]:not(:empty)').first().waitFor();
assert.ok(await saveSheets.isDisabled(),'Range input must reject the internal all-pages keyword');
await range.fill('2-1');
await panel.getByRole('alert').waitFor();
assert.ok(await saveSheets.isDisabled());
await range.fill('1');
await panel.locator('canvas').waitFor();
const nextPdf=page.waitForResponse(r=>r.request().method()==='PUT' && r.url().includes('/api/pdf'));
await panel.getByLabel('Paper').selectOption('Letter');
const previewBytes=Buffer.from((await (await nextPdf).json()).copy,'base64');
await panel.locator('canvas').waitFor();
const printed=page.waitForEvent('download');
await saveSheets.click();
const savedSheet=await (await printed).path();
assert.ok(previewBytes.equals(fs.readFileSync(savedSheet)),'Saved sheets differ from preview');
cp.execFileSync(py,['-c',"import sys;from pypdf import PdfReader;p=PdfReader(sys.argv[1]).pages[0];assert list(p.mediabox)==[0,0,612,792];assert any(a.get_object().get('/Subtype')=='/FreeText' for a in p['/Annots'])",savedSheet]);
await page.keyboard.press('Control+p');
await panel.locator('canvas').waitFor();
assert.equal(await panel.getByLabel('Paper').inputValue(),'Letter');
await page.keyboard.press('Escape');
await panel.waitFor({state:'detached'});
assert.ok(prior.equals(fs.readFileSync(pdf)),'Print changed the original');
assert.ok(await page.evaluate(()=>window.appDirty()),'Print cleared pending edits');
await page.getByTitle('Save menu').click();
assert.equal(await page.locator('.readerSave [data-action=save-as] kbd').innerText(), 'Ctrl+Shift+S');
const copied=page.waitForEvent('download',{timeout:6000}); await page.getByRole('button',{name:'Save a copy'}).click();
const copy=await copied;assert.ok(prior.equals(fs.readFileSync(pdf)),'Save a copy changed the original');assert.ok(fs.statSync(await copy.path()).size>prior.length);
await page.keyboard.press('Control+s');await page.waitForFunction(()=>!window.appDirty());
await page.reload();await page.locator('.pdfPage canvas').first().waitFor();
const top=await page.locator('.pdfPages').boundingBox();
await page.keyboard.press('Control+f');
assert.deepEqual(await page.locator('.pdfPages').boundingBox(),top);await page.locator('.pdfFind input').fill('acid');
await page.waitForFunction(()=>document.querySelector('.pdfFind').textContent.includes('1 of 4'));
await page.waitForSelector('.readerTicks i.now');
await page.keyboard.press('Enter');assert.match(await page.locator('.pdfFind').innerText(),/2 of 4/);
await page.keyboard.press('Shift+Enter');assert.match(await page.locator('.pdfFind').innerText(),/1 of 4/);
await page.keyboard.press('Escape');await page.getByRole("button",{name:"Contents",exact:true}).click();
await page.getByRole('button',{name:'Pages',exact:true}).click({timeout:5000});
await page.locator('.readerSide canvas').first().waitFor({timeout:3000});
assert.equal(await page.locator('.readerThumb[aria-current=page]').count(),1);
assert.equal(await page.locator('.readerTicks i').count(),0);
assert.equal((await page.locator('.readerSide').boundingBox()).width,196);
await page.getByRole('button',{name:'Bookmarks'}).click();
await page.setViewportSize({width:900,height:740});
const height=await page.locator('.pdfBar').evaluate(b=>b.offsetHeight);
await page.locator('button[title^="Highlighter"]').click();
await page.getByTitle('Tool options').click();
await page.getByLabel("Highlighter colour",{exact:true}).fill("#55cc33");await page.getByLabel("Highlighter opacity",{exact:true}).fill("28");
assert.equal(await page.locator('.pdfBar').evaluate(b=>b.offsetHeight),height);
await page.keyboard.press('Escape');
await page.setViewportSize({width:1440,height:900});await page.waitForTimeout(450);
const word=await page.evaluate(()=>{let s=[...document.querySelectorAll('.pdfPage .textLayer span')].find(s=>s.textContent.includes('pseudo-first-order'));const r=document.createRange(),a=s.textContent.indexOf('pseudo-');r.setStart(s.firstChild,a);r.setEnd(s.firstChild,a+'pseudo-first-order kinetics'.length);return r.getBoundingClientRect().toJSON()});
await page.mouse.move(word.left+1,word.top+word.height/2);await page.mouse.down();await page.mouse.move(word.right-1,word.top+word.height/2,{steps:12});await page.mouse.up();await page.waitForFunction(()=>window.appDirty());
await page.keyboard.press('Control+s');await page.waitForFunction(()=>!window.appDirty());
await page.reload();await page.locator('.pdfPage canvas').first().waitFor();
await page.getByRole("button",{name:"Contents",exact:true}).click();
await page.waitForTimeout(500);if(out)await page.screenshot({path:path.join(out,'Reader-saved.png')});

cp.execFileSync(py,['-c',"import sys;from pypdf import PdfReader;d=PdfReader(sys.argv[1]);marks=[m.get_object() for m in d.pages[0]['/Annots']];assert [a.get('/Subtype') for a in marks]==['/Ink','/FreeText','/Highlight']; assert marks[1]['/ColophonFont']=='Cambria';assert abs(marks[-1]['/CA']-.28)<.01",pdf]);
const after=await page.locator('.pdfPage canvas').first().boundingBox();
const hit = {x:after.x+112*after.width/r.width,y:after.y+112*after.height/r.height};
await page.mouse.click(hit.x,hit.y);
const left = page.locator('.pdfPage .noteGrip').first();
assert.equal(await page.locator('.pdfPage .noteGrip').count(),2,'Selecting a saved note exposes width handles');
const grip = await left.boundingBox();
await page.mouse.move(grip.x+5,grip.y+5);await page.mouse.down();
await page.mouse.move(grip.x-25,grip.y+5,{steps:6});await page.mouse.up();
assert.ok((await note.boundingBox()).x < grip.x-12);
await page.keyboard.press('Escape');
assert.equal(await page.evaluate(()=>window.appDirty()),false);
await page.mouse.click(hit.x,hit.y);
await page.keyboard.press('Delete');
assert.equal(await page.evaluate(()=>window.appDirty()),true);
await page.keyboard.press('Control+z');
assert.equal(await page.evaluate(()=>window.appDirty()),false);
await page.mouse.dblclick(after.x+112*after.width/r.width,after.y+112*after.height/r.height);
assert.equal(await page.getByLabel('Annotation text').inputValue(),'Қазақша мәтін\nТест')
assert.equal(await note.locator('textarea').evaluate(e=>e.style.fontFamily),'Cambria');
await page.getByLabel('Annotation text').fill('Әғқңөұүһі\nЕкінші жол');
await page.keyboard.press('Control+s');
await page.waitForFunction(()=>!window.appDirty());
cp.execFileSync(py,['-c',"import sys;from pypdf import PdfReader;d=PdfReader(sys.argv[1]);notes=[a.get_object() for a in d.pages[0]['/Annots'] if a.get_object()['/Subtype']=='/FreeText'];assert len(notes)==1 and notes[0]['/Contents']=='Әғқңөұүһі\\nЕкінші жол'",pdf]);
if(out)fs.copyFileSync(pdf,path.join(out,'Reader-annotations.pdf'));
await page.keyboard.press('Escape');
await page.keyboard.press('Escape');
assert.equal(await page.locator('.pdfPages').getAttribute('data-tool'), 'select');
await page.getByTitle('Pen',{exact:true}).click();
await page.getByTitle('Pen',{exact:true}).click();
assert.equal(await page.locator('.pdfPages').getAttribute('data-tool'), 'select');
if(!layout){
  // The Windows host's own script: what it tells the window about the colours beside its buttons, and the window with nothing open.
  const source=fs.readFileSync('gui/win/Sources/Window/MainWindow.Page.cs','utf8').split('NativeScriptTemplate = """')[1].split('""";')[0];
  const script=source.replace('@@CHORD@@','{}').replace('@@LABEL@@','""').replace('@@ROOM@@','{right:138,height:40}').replace('@@KEEP@@','false').replace(/@@[A-Z]+@@/g,'null');
  const native=await browser.newPage({locale:'ru-RU',viewport:{width:1000,height:700},colorScheme:'dark'});
  await native.addInitScript({content:'window.said=[];window.chrome=window.chrome||{};window.chrome.webview={postMessage:m=>said.push(m),addEventListener(){}};'+script});
  const frame=()=>native.evaluate(()=>said.filter(m=>m.type==='frame').at(-1));
  await native.goto(u.href);await native.locator('.pdfPage canvas').first().waitFor();
  assert.ok(await native.evaluate(()=>said.some(m=>m.type==='command'&&m.command==='opened')));
  assert.deepEqual(await frame(),{type:'frame',framed:true,look:{dark:true,back:'#1d1d1e',text:'#e8e8ea'}});
  await native.getByTitle('Настройки чтения').click();
  await native.getByLabel('Язык').selectOption('en');
  await native.getByRole('radio',{name:'Light',exact:true}).check();
  await native.waitForFunction(()=>said.filter(m=>m.type==='frame').at(-1).look.back==='#e9e9ec');
  assert.equal((await frame()).look.dark,false);
  // A simulated WebView host, with no access to the Windows spooler.
  await native.keyboard.press('Escape');
  await native.keyboard.press('Control+p');
  const printing=native.getByRole('dialog',{name:'Print'});
  await printing.locator('canvas').first().waitFor();
  assert.ok(await native.evaluate(()=>said.some(m=>m.command==='printers')),'Reader must discover devices');
  const devices=async rows=>native.evaluate(rows=>window.readerDevices?.list(rows),rows);
  await devices([]);
  assert.ok(await printing.getByText('No printer found').count());
  assert.ok(await printing.getByLabel('Copies',{exact:true}).isDisabled());
  await devices([{name:'Mock rear',paper:['A4','Letter'],duplex:false},{name:'Mock duplex',paper:['Letter'],duplex:true}]);
  assert.ok(await printing.locator("footer").evaluate(f=>f.offsetHeight<=36),"The print actions fit on one line");
  assert.ok(await printing.locator('.copyStepper').evaluate(e=>{
    const center=b=>b.getBoundingClientRect().top+b.offsetHeight/2;
    return Math.abs(center(e.querySelector('button'))-center(e.querySelector('input')))<2;
  }),'Copy buttons are centred on the field');
  await printing.getByRole('button',{name:'More copies'}).click();
  assert.equal(await printing.getByLabel('Copies',{exact:true}).inputValue(),'2');
  await printing.getByRole('button',{name:'Fewer copies'}).click();
  const sendJob=async()=>{
    await printing.getByRole('button',{name:'Print',exact:true}).click();
    return native.evaluate(()=>said.filter(m=>m.command==='printSheets').at(-1));
  };
  const complete=job=>native.evaluate(id=>window.readerDevices.complete(id,true),job.id);
  await printing.getByLabel('Printer',{exact:true}).selectOption('Mock duplex');
  await printing.getByLabel('Copies',{exact:true}).fill('2');
  await printing.getByLabel('Both sides').check();
  const job=await sendJob();
  assert.deepEqual([job.name,job.paper,job.duplex,job.count],['Mock duplex','Letter',true,4]);
  const pixels=await native.evaluate(async id=>{
    const device=window.readerDevices;
    device.prepare(id,0);
    let part=null;
    while(part===null){await new Promise(resolve=>setTimeout(resolve,30));part=device.read(id);}
    return part.slice(0,8);
  },job.id);
  assert.equal(pixels,'iVBORw0K');
  await complete(job);
  await printing.waitFor({state:'detached'});
  await native.keyboard.press('Control+p');
  await printing.locator('canvas').first().waitFor();
  await devices([{name:'Mock rear',paper:['A4'],duplex:false}]);
  await printing.getByRole('button',{name:'Booklet'}).click();
  await printing.locator('canvas').first().waitFor();
  const trial=await sendJob();
  assert.equal(trial.count,1);
  await complete(trial);
  assert.equal(await printing.locator('.printPicture svg').count(),1);
  await printing.getByText('Paper drawer').click();
  assert.ok(await printing.getByText(/printed side up/).count());
  await printing.getByText('Rear feed').click();
  await printing.getByRole('button',{name:'Continue'}).click();
  const second=await native.evaluate(()=>said.filter(m=>m.command==='printSheets').at(-1));
  assert.notEqual(second.id,trial.id);
  await complete(second);
  const done=printing.getByRole('button',{name:'Done'});
  assert.ok(await done.isDisabled());
  await printing.getByText('Arrows point one way').click();
  await done.click();
  const front=await sendJob();
  await complete(front);
  await printing.getByText('Put the stack back',{exact:true}).waitFor();
  await printing.getByRole('button',{name:'Cancel'}).click();
  await printing.waitFor({state:'detached'});
  assert.equal(await native.evaluate(()=>said.filter(m=>m.command==='printSheets').length),4,'Cancel must not start backs');
  await native.waitForTimeout(400); // On a Mac a key pressed right after the dialog went is lost.
  await native.keyboard.press('Control+p');
  await printing.locator('canvas').first().waitFor();
  await devices([{name:'Mock rear',paper:['A4'],duplex:false}]);
  await printing.getByRole('button',{name:'Booklet'}).click();
  await printing.locator('canvas').first().waitFor();
  const calibrated=await sendJob();
  await complete(calibrated);
  await printing.getByRole('button',{name:'Continue'}).click();
  const back=await native.evaluate(()=>said.filter(m=>m.command==='printSheets').at(-1));
  await complete(back);
  await printing.waitFor({state:'detached'});
  assert.equal(await native.evaluate(()=>said.filter(m=>m.command==='printSheets').length),6);
  await native.keyboard.press('Escape');await native.keyboard.press('Control+w');
  assert.equal(await native.evaluate(()=>said.at(-1).command),'lastTab');
  const none=new URL(u);none.searchParams.delete('open');
  await native.goto(none.href);await native.getByText('Drop a PDF here').waitFor();
  assert.equal(await native.locator('.seg,.readerTab,.readerRecent button').count(),0);
  await native.evaluate(()=>window.readerTabs({tabs:[],active:-1,preferTabs:true,recent:[{name:'<b>1.pdf',folder:'Files'},{name:'2.pdf',folder:'Files'}]}));
  assert.ok((await native.locator('.readerRecent').innerText()).includes('<b>1.pdf'));
  if(out)await native.screenshot({path:path.join(out,'empty.png')});
  await native.locator('.readerRecent button').nth(1).click();
  assert.deepEqual(await native.evaluate(()=>{const m=said.at(-1);return [m.command,m.index]}),['recent',1]);
  await native.close();
}
console.log('Reader controls passed');
}finally{if(browser)await browser.close();server.kill()}
}
test(true).then(()=>test(false)).catch(e=>{console.error(e.stack.split('http')[0].slice(0,500));process.exitCode=1})
