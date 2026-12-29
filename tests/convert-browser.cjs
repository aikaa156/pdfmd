// From the checkout, node tests/convert-browser.cjs PYTHON [SCREENSHOT_FOLDER]. Needs Playwright and Pandoc.
const {chromium}=require('playwright'), fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),rl=require('node:readline'),assert=require('node:assert/strict');
async function test(){
const py=process.argv[2]||'python',out=process.argv[3];
const scratch=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'convert-'));
const project=path.join(scratch,'project');fs.mkdirSync(project);
const file='report.md';
fs.writeFileSync(path.join(project,file),'# Hydrolysis\n\nRates of reaction.');
fs.writeFileSync(path.join(project,'report.txt'),'keep');
fs.writeFileSync(path.join(project,'report-2.txt'),'keep too');
const server=cp.spawn(py,['-B','-X','utf8',path.resolve('pdfmd.py'),'--serve',project],{windowsHide:true,stdio:['ignore','pipe','ignore'],env:{...process.env,TMP:scratch,TEMP:scratch,APPDATA:scratch,LOCALAPPDATA:scratch,XDG_CACHE_HOME:scratch,XDG_CONFIG_HOME:scratch,XDG_DATA_HOME:scratch,XDG_STATE_HOME:scratch,PDFMD_SERVE_PARENT:String(process.pid)}});
let browser;
try{
const u=new URL(await Promise.race([new Promise((resolve,reject)=>{
const lines=rl.createInterface({input:server.stdout});lines.on('line',s=>{if(s.startsWith('{'))resolve(JSON.parse(s).url)});server.on('exit',()=>reject(new Error('server stopped')));
}),new Promise((_,reject)=>setTimeout(()=>reject(new Error('server startup timed out')),25000).unref())]));
if(u.hostname!=='127.0.0.1'&&u.hostname!=='localhost')throw Error('unexpected host');
browser=await chromium.launch({executablePath:process.env.EDGE_EXE,headless:true,args:['--no-first-run','--disable-background-networking']});
const page=await browser.newPage({locale:'en-US',viewport:{width:1480,height:840},colorScheme:'light'});
page.setDefaultTimeout(12000);
await page.route('**/*',r=>new URL(r.request().url()).origin===u.origin?r.continue():r.abort());
const errors=[];
page.on('pageerror',e=>errors.push(e.stack));
await page.goto(u.href);
await page.locator('.tab.on').waitFor();
await page.locator('#menus').getByText('File',{exact:true}).click();
await page.getByText('Convert',{exact:true}).click({timeout:3000});
const tab=page.locator('.convertTab');
await tab.getByText('report.md',{exact:true}).waitFor();
assert.match(await tab.locator('.cvPaper').innerText(),/Hydrolysis/);
assert.equal(await tab.locator('.cvFormat').count(),5);
if(out)await page.screenshot({path:path.join(out,'convert-02.png')});
await tab.getByText('Plain text',{exact:true}).click();
await tab.locator('[role=status]').getByText('report-3.txt',{exact:true}).waitFor({timeout:30000});
assert.equal(fs.readFileSync(path.join(project,'report.txt'),'utf8'),'keep');
assert.match(fs.readFileSync(path.join(project,'report-3.txt'),'utf8'),/Rates of reaction/);
if(out)await page.screenshot({path:path.join(out,'convert-35.png')});
await tab.locator('[role=status] button').click();
await page.locator('.tab.on').getByText('report-3.txt').waitFor();
await page.locator('.tab').getByText('Convert').click();
assert.equal(await tab.locator('.cvPaper').count(),2);
assert.deepEqual(errors,[]);
console.log('Convert tab passed');
}finally{if(browser)await browser.close();server.kill()}
}
test().catch(e=>{console.error(e);process.exitCode=1});
