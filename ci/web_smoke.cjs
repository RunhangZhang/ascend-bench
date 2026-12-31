'use strict';
// Optional, offline Chromium integration test. No requests to external hosts.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {once}=require('node:events');
const fs=require('node:fs'), path=require('node:path');

async function main(){
 const fixture=spawn(process.env.BENCH_PYTHON||'python3',[path.join(__dirname,'web_fixture.py')],{stdio:['pipe','pipe','inherit']});
 let browser, page;
 const shot=async(name,fullPage=false)=>{
  if(process.env.BENCH_SCREENSHOTS){
   await page.screenshot({path:path.join(process.env.BENCH_SCREENSHOTS,name+'.png'),fullPage});
  }
 };
 try{
  const stdout=createInterface({input:fixture.stdout});
  const [line]=await Promise.race([once(stdout,'line'),once(fixture,'exit').then(()=>{throw Error('Fixture stopped');})]);
  const {url,token,root}=JSON.parse(line), errors=[];
  browser=await chromium.launch({executablePath:process.env.PW_CHROME||undefined});
  page=await browser.newPage({viewport:{width:1366,height:768}});
  page.setDefaultTimeout(9000);
  page.on('pageerror',e=>errors.push(e.message));
  page.on('console',m=>{if(m.type()==='error'&&m.text().includes('Content Security Policy'))errors.push(m.text());});
  await page.route('**/*',r=>new URL(r.request().url()).origin===url?r.continue():r.abort());
  const click=id=>page.click('#'+id);
  const see=selector=>page.locator(selector).first().waitFor({state:'visible'});
  const ready=()=>see('#confirm:enabled');
  const four=()=>page.locator('#quantities button').nth(2).click();
  const nav=id=>page.locator('nav [data-tab='+id+']').click();
  const start=async()=>{
   await page.check('#confirm');
   await click('start');
   await see('#jobs #jobResult .jr-facts');
  };
  await page.goto(url);
  await page.fill('#secret',token);await page.press('#secret','Enter');
  await ready();
  await four();await ready();
  const button=await page.locator('#start').boundingBox();
  assert(button.y+button.height<=768);
  assert.equal(await page.inputValue('#devices'),'8,9,10,11');
  await click('showCommands');
  assert.match(await page.innerText('#commands'),/ascend-dmi-ub --bw -t h2d -d 8,9,10,11 -q/);
  await click('closeCmd');
  await page.check('#confirm');
  await page.click('[data-kind=d2h]');
  await ready();assert.equal(await page.isChecked('#confirm'),false);
  await page.click('[data-kind=h2d]');await ready();
  await start();
  assert.match(await page.innerText('#jobResult'),/原生/);
  assert.match(await page.innerText('#jobResult'),/GB\/s/);
  console.log('PASS • automatic selection, preview, submission, native result');
  await page.locator('#jobResult button').filter({hasText:'复用配置'}).click();
  await ready();assert.equal(await page.inputValue('#devices'),'8,9,10,11');
  assert(await page.isDisabled('#start'));
  await start();
  assert.match(await page.innerText('#jobResult'),/与近期同条件基线对比/);
  await shot('result',true);
  await click('showCompare');await click('diff');await see('#compared a');
  await nav('home');await ready();
  await page.click('#workspace [data-tab=projects]');await click('pjFirst');
  await page.fill('#pjName','银河 PR');
  await click('pjSave');await see('#pjSubmit');

  assert.match(await page.innerText('#pjMain'),/100 \/ 100/);
  await click('pjSubmit');await see('#pjDelivery a[href$=".xlsx"]');
  const download=await page.locator('#pjDelivery a[href$=".xlsx"]').first().getAttribute('href');
  const workbook=await page.request.get(url+download);
  assert(workbook.ok());assert.equal((await workbook.body()).toString('ascii',0,2),'PK');
  await shot('project',true);
  // Remove one device's sample from a single size in each disposable fixture.
  // A valid grouped supplement must schedule the original four-card command.
  const records=fs.readdirSync(path.join(root,'results'),{recursive:true}).filter(x=>x.endsWith('rows.json'));
  assert.equal(records.length,2);
  for(const file of records){
   const dest=path.join(root,'results',file), rows=JSON.parse(fs.readFileSync(dest));
   const remaining=rows.filter(r=>!(r[6]==='10'&&Number(r[7])===65536));
   assert.equal(remaining.length,rows.length-1);
   fs.writeFileSync(dest,JSON.stringify(remaining));
  }
  await click('pjRefresh');await see('#pjConsent:enabled');
  assert.match(await page.innerText('#pjMain'),/96 \/ 100/);
  assert.match(await page.textContent('#pjMain'),/-d 8,9,10,11 /);
  await shot('missing',true);
  await page.check('#pjConsent');await click('pjSubmit');
  await see('#jobResult a[href$="acceptance.xlsx"]');
  await nav('home');await page.click('#workspace [data-tab=projects]');await see('#pjSubmit:enabled');
  assert.match(await page.innerText('#pjMain'),/100 \/ 100/);
  console.log('PASS • 96/100 to 100/100 with a full-group supplement and downloadable Excel');
  await click('pjManual');await see('#sourceList input');
  const first=page.locator('#sourceList input').first();
  await first.check();
  await nav('hardware');await click('newBase');await see('#baseEditor[open]');
  await page.fill('#baseName','950PR 示例规格');
  await page.locator('#baseRows input[type=checkbox]').first().check();
  await page.locator('#baseRows input[type=number]').first().fill('60');
  await click('saveBase');await see('#editBase:enabled');
  assert.equal(await page.inputValue('#hardwareLibrary'),'950PR 示例规格');
  assert.equal(await page.inputValue('#library'),'');
  await click('backWork');
  await page.waitForFunction(()=>document.querySelector('#sourceList input')?.checked);
  await nav('home');await ready();await see('#recentProject .record');
  await shot('workbench');
  console.log('PASS • reuse, automatic and manual baseline, coverage, Excel, history retention');
  await page.check('#confirm');
  fs.writeFileSync(path.join(root,'busy-8'),'');
  // A 7 s poll can hit the 4 s device cache. Allow a second poll to see the busy card.
  await page.waitForFunction(()=>document.querySelector('#rematch').offsetWidth>0,null,{timeout:16000});
  assert(await page.isDisabled('#start'));assert(!await page.isChecked('#confirm'));
  await click('rematch');await ready();
  assert.equal(await page.inputValue('#devices'),'9,10,11,12');
  await page.click('[data-kind=matrix]');await ready();
  await click('showCommands');
  assert.match(await page.innerText('#commands'),/ascend-dmi --bw -t p2p --ds 9 --dd 10/);
  await click('closeCmd');
  await start();await see('#jobResult .jr-chart table');
  assert.match(await page.innerText('#jobResult'),/目标/);
  await nav('home');await click('moreKinds');await page.click('[data-kind=hccl]');
  await ready();await click('showCommands');assert.match(await page.innerText('#commands'),/all_reduce/);
  await click('closeCmd');
  assert(await page.isVisible('#hcclModes')&&await page.isHidden('#hcclScale'));
  assert.equal(await page.locator('[data-ranks="32"]:visible').count(),0);
  assert.equal(await page.locator('#hcclModes input').count(),4);
  await click('hcclFull');await ready();
  assert.equal(await page.inputValue('#devices'),'9,10,11,12');
  assert.equal((await page.textContent('#commands')).split('-n 4 ').length-1,44);
  assert.match(await page.innerText('#planned'),/924 个测量点/);
  await click('hcclSingle');await click('hcclAllSizes');await click('hcclPair');await ready();
  assert.equal((await page.textContent('#commands')).split('-b 1024 -e 1073741824').length-1,2);
  await click('hcclFixed');await page.selectOption('#hcclFrom','1GB');await ready();
  assert.equal((await page.textContent('#commands')).split('-b 1073741824 -e 1073741824').length-1,2);
  await click('hcclRange');await ready();
  assert.equal(await page.inputValue('#hcclFrom'),'1KB');
  assert.equal(await page.inputValue('#hcclTo'),'1GB');
  await click('hcclOpToggle');await page.check('#hcclOps [value=reduce]');await ready();
  await page.click('[data-level=standard]');await ready();
  assert.match(await page.innerText('#planned'),/20 次正式打流 × 21 档 · 420 个测量点/);
  assert.equal((await page.textContent('#commands')).split('-r 0').length-1,2);
  const preview=await page.textContent('#commands');
  const originalTemplate=await page.inputValue('#template');
  page.once('dialog',dialog=>dialog.accept());
  await click('dualYaml');await see('#yaml');await ready();
  assert.match(await page.inputValue('#yaml'),/size: 1KB:1GB/);
  assert.equal(await page.textContent('#commands'),preview);
  await page.selectOption('#template',originalTemplate);
  console.log('PASS • local HCCL multi-select, fixed and stepped sizes, repeat counts and card group preservation');
  await click('yamlTab');await page.check('#reuse');await ready();await click('showCommands');
  assert.match(await page.innerText('#commands'),/-d 9,10,11,12 /);await click('closeCmd');
  await click('editSuite');await see('#editor');
  await click('applySuite');await ready();
  assert.match(await page.innerText('#planDescription'),/9, 10, 11, 12/);
  await page.evaluate(()=>window.scrollTo(0,0));
  await shot('yaml',true);
  await click('formTab');await page.click('[data-kind=h2d]');await ready();
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
  await shot('mobile',true);
  assert.deepEqual(errors,[]);
  console.log('PASS • busy revoke, rematch, P2P/HCCL and YAML plans, mobile layout');
 }catch(e){
  if(page){
   console.error((await page.innerText('body')).slice(0,950));
   await shot('error',true);
  }
  throw e;
 }finally{
  fixture.stdin.end();
  if(browser)await browser.close();
 }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
