'use strict';
// Opt-in Playwright integration check. All tools, profiles and reports belong
// to the disposable fixture. No NPU or network service is required.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {once}=require('node:events');
const fs=require('node:fs'), path=require('node:path');

async function main(){
 const fixture=spawn(process.env.BENCH_PYTHON||'python3',[path.join(__dirname,'web_fixture.py')],{stdio:['pipe','pipe','inherit']});
 let browser,page;
 const shot=async(name,fullPage=false)=>{
  if(process.env.BENCH_SCREENSHOTS)await page.screenshot({path:path.join(process.env.BENCH_SCREENSHOTS,name+'.png'),fullPage});
 };
 try{
  const stdout=createInterface({input:fixture.stdout});
  const [line]=await Promise.race([once(stdout,'line'),once(fixture,'exit').then(()=>{throw Error('Fixture stopped');})]);
  const {url,token,root}=JSON.parse(line),errors=[];
  const ub=path.join(root,'ascend-dmi-ub');
  fs.renameSync(ub,ub+'.disabled');
  fs.writeFileSync(path.join(root,'busy-13'),'');
  browser=await chromium.launch({executablePath:process.env.PW_CHROME||undefined});
  page=await browser.newPage({viewport:{width:1366,height:768}});
  page.setDefaultTimeout(13000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',r=>new URL(r.request().url()).origin===url?r.continue():r.abort());
  const click=id=>page.click('#'+id);
  const ready=()=>page.waitForSelector('#confirm:enabled');
  const plan=()=>page.textContent('#commands');
  const pickHint=substr=>page.waitForFunction(s=>document.querySelector('#pickHint').textContent.includes(s),substr);
  const nav=id=>page.locator('nav [data-tab='+id+']').click();
  const chooseScene=async name=>{
   await page.click('[data-scene='+name+']');
   await ready();
   assert(await page.isDisabled('#start'));
  };
  await page.goto(url);
  await page.fill('#secret',token);await page.press('#secret','Enter');
  await ready();
  assert.match(await page.innerText('#health'),/商用/);
  assert.equal(await page.inputValue('#execution'),'serial');
  assert.equal(await page.locator('#metric option:disabled').count(),2);
  assert.equal(await page.locator('#execution option:disabled').count(),3);
  await page.click('#quantities button:nth-child(2)');await ready();
  assert.match(await plan(),/ascend-dmi --bw -t h2d -d 8 /);
  assert.match(await plan(),/ascend-dmi --bw -t h2d -d 9 /);
  assert.doesNotMatch(await plan(),/ascend-dmi-ub|-d 8,9/);
  await page.check('#confirm');
  await click('manualToggle');await page.fill('#devices','10,11');await ready();
  assert(!await page.isChecked('#confirm'));
  assert.match(await plan(),/-d 11 /);
  await click('manualToggle');
  console.log('PASS • automatic commercial detection, serial H2D, manual changes invalidate consent');

  await click('sceneTab');await ready();
  assert.equal(await page.locator('#scenes button').count(),7);
  assert(await page.isDisabled('[data-scene=concurrency]'));
  for(const name of ['basic','fabric','compute','hccl','acceptance','health']){
   await chooseScene(name);
   if(name==='hccl')assert.match(await plan(),/all_reduce/);
   else assert.doesNotMatch(await plan(),/ascend-dmi-ub/);
  }
  await shot('commercial');
  assert.match(await plan(),/ascend-dmi -f -t fp16/);
  await page.check('#confirm');await click('start');
  await page.waitForSelector('#jobResult .jr-facts');
  assert.match(await page.innerText('#jobResult'),/完成/);
  assert.match(await page.textContent('#jobResult .jr-facts'),/ascend-dmi/);
  assert(await page.locator('#jobResult a[href$="batch.xlsx"]').count());
  await nav('home');await ready();
  await click('saveProject');await page.waitForSelector('#pjSave:enabled');
  assert.match(await page.inputValue('#pjYaml'),/commercial/);
  await page.fill('#pjName','商用双卡');await click('pjSave');
  await page.waitForSelector('#pjSubmit');
  assert.match(await page.innerText('#pjMain'),/3 个测试任务/);
  await nav('home');await ready();
  page.once('dialog',d=>d.accept());await click('editScene');await ready();
  assert.match(await page.inputValue('#yaml'),/commercial/);
  assert.match(await page.inputValue('#yaml'),/type: flops/);
  console.log('PASS • six commercial scene previews, health run, Excel, project save and YAML editor');

  await click('sceneTab');await ready();
  fs.renameSync(ub+'.disabled',ub);
  await click('refresh');await page.waitForSelector('[data-scene=concurrency]:enabled');
  await chooseScene('concurrency');
  assert.match(await plan(),/ascend-dmi-ub --bw -t h2d -d 10,11/);
  await page.selectOption('#edition','commercial');
  await page.waitForSelector('#issues:visible');
  assert(await page.isDisabled('#start'));
  await chooseScene('health');assert.doesNotMatch(await plan(),/ascend-dmi-ub/);
  await page.selectOption('#edition','enhanced');await ready();
  await chooseScene('basic');await shot('scenes');
  assert.match(await plan(),/ascend-dmi-ub/);
  console.log('PASS • dual-tool environment refresh and explicit edition switch');

  const profiles=path.join(root,'profiles');
  fs.mkdirSync(profiles,{recursive:true});
  fs.writeFileSync(path.join(profiles,'demo.json'),JSON.stringify({name:'demo',nodes:1,cards:16,groups:'8,10;9,11',rules:[]}));
  fs.writeFileSync(path.join(profiles,'default'),'demo');
  await click('smartToggle');await page.fill('#quantity','2');
  await page.fill('#pool','8,9,10,11');await page.selectOption('#strategy','topology');
  await click('recommend');await pickHint('同组');await ready();
  assert.equal(await page.inputValue('#devices'),'8,10');
  await shot('picker',true);
  await page.fill('#pool','12,13');await page.fill('#pickWait','20');
  await page.check('#confirm');await click('recommend');await pickHint('等待 2 张卡');
  assert(await page.isDisabled('#start'));assert(!await page.isChecked('#confirm'));
  await click('cancelPick');await ready();
  assert.equal(await page.inputValue('#devices'),'8,10');
  await click('recommend');await pickHint('等待 2 张卡');
  fs.unlinkSync(path.join(root,'busy-13'));
  await pickHint('已匹配 12, 13');await ready();
  assert.equal(await page.inputValue('#devices'),'12,13');
  assert(await page.isDisabled('#start'));
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
  await shot('picker-mobile',true);
  console.log('PASS • topology, limited pool, waiting, cancellation, consent, mobile layout');

  await click('yamlTab');
  await page.fill('#yaml','scenario: health\nsettings: {devices: auto, count: 2, pool: [9, 10, 11], strategy: topology, edition: commercial}\n');
  await ready();assert.match(await page.textContent('#planDescription'),/9, 11/);
  assert.doesNotMatch(await plan(),/ascend-dmi-ub/);
  await page.check('#confirm');await click('start');
  await page.waitForFunction(()=>document.querySelector('#jobResult .jr-facts')?.textContent.includes('9,11') ||
     document.querySelector('#jobResult .jr-facts')?.textContent.includes('9, 11'));
  assert.match(await page.innerText('#jobResult'),/完成/);
  assert.deepEqual(errors,[]);
  console.log('PASS • YAML scenario auto-selection frozen at launch');
 }catch(e){
  if(page){
   console.error((await page.innerText('body')).slice(0,1250));
   await shot('error31',true);
  }
  throw e;
 }finally{
  fixture.stdin.end();
  if(browser)await browser.close();
 }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
