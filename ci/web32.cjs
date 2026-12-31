'use strict';
// Exercise the actual Web service, including frozen authorization and replay.
// Only the fake tool inside the disposable Web fixture is changed.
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
  const bin=path.join(root,'ascend-dmi-ub'),results=path.join(root,'results');
  const source=fs.readFileSync(bin,'utf8');
  const count=()=>fs.readdirSync(results).filter(s=>s.startsWith('web-')).length;
  browser=await chromium.launch({executablePath:process.env.PW_CHROME||undefined});
  page=await browser.newPage({viewport:{width:1366,height:820}});
  page.setDefaultTimeout(17000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',r=>new URL(r.request().url()).origin===url?r.continue():r.abort());
  const click=id=>page.click('#'+id);
  const ready=()=>page.waitForSelector('#confirm:enabled');
  const health=()=>page.waitForSelector('#performanceHealth .jr-health-counts');
  const submit=async()=>{
   await ready();await page.check('#confirm');await click('start');await health();
  };
  const navHome=()=>page.locator('nav [data-tab=home]').click();
  await page.goto(url);await page.fill('#secret',token);await page.press('#secret','Enter');
  await ready();await click('yamlTab');
  const yaml=[
   'name: 三卡带宽核验',
   'health: {peer_threshold: 12, history_threshold: 8, min_peers: 3}',
   'settings: {devices: [8, 9, 10], edition: enhanced, execution: native, repeat: 1}',
   'tests:',
   '  - {type: h2d, backend: acl, metric: bw, target: 20, unit: GB/s}',
   '  - {type: d2h, backend: acl, metric: bw, target: 20, unit: GB/s}'
  ].join('\n');
  await page.fill('#yaml',yaml);await submit();
  assert.equal(count(),1);
  assert.match(await page.innerText('#performanceHealth'),/100%/);
  assert.equal(await page.locator('#retestFindings').count(),0);
  await navHome();
  // Degrade two ladder sizes on card 9 and one size on card 8.
  const degraded=source.replace('echo "$((1 << i)) 5',[
   'if [ "$3-$d-$i" = h2d-9-1 ] || [ "$3-$d-$i" = h2d-9-2 ] || [ "$3-$d-$i" = d2h-8-3 ]; then',
   'echo "$((1 << i)) 5 16.7 128"; i=$((i+1)); continue; fi',
   'echo "$((1 << i)) 5'].join('\n'));
  assert.notEqual(degraded,source);
  fs.writeFileSync(bin,degraded);
  await submit();
  assert.equal(count(),2);
  const stats=await page.innerText('#performanceHealth');
  assert.match(stats,/98%/);assert.match(stats,/147 \/ 150/);
  assert.match(stats,/历史劣化/);assert.match(stats,/同组偏差/);
  assert.equal(await page.locator('.jr-finding').count(),3);
  assert(await page.locator('#performanceHealth a[href$="health.html"]').count());
  assert(await page.locator('#performanceHealth a[href$="health.xlsx"]').count());
  await shot('health32');
  await page.click('.jr-health-notes summary');
  assert.match(await page.innerText('.jr-health-notes'),/12%/);
  assert.match(await page.innerText('.jr-health-notes'),/缺样.*未评定.*不计入分母/);
  await page.click('.jr-health-notes summary');
  await page.click('[data-code=history]');
  const d2h=page.locator('.jr-finding').filter({hasText:'D2H'});
  await d2h.getByRole('button',{name:'定位指标'}).click();
  await page.waitForSelector('.jr-focus');
  assert.equal(await page.inputValue('[aria-label="选择子任务"]'),'1');
  assert.match(await page.innerText('.jr-focus'),/16.7/);
  assert.match(await page.innerText('.jr-chart p'),/8%/);
  await page.setViewportSize({width:390,height:844});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),390);
  await shot('health32-mobile',true);
  await page.setViewportSize({width:1366,height:820});
  console.log('PASS • 147/150, three deduplicated findings, history, peer and target, chart navigation and mobile layout');
  await page.click('[data-code=""]');await click('retestFindings');
  await page.waitForSelector('#retestConsent:enabled');
  const retest=page.locator('#retestDialog');
  assert.match(await retest.innerText(),/h2d -d 8,9,10/);
  assert.match(await retest.innerText(),/d2h -d 8,9,10/);
  assert.equal(await page.isDisabled('#startRetest'),true);
  await retest.getByRole('button',{name:'取消'}).click();
  assert.equal(count(),2);
  await d2h.locator('input').check();
  await click('retestFindings');await page.waitForSelector('#retestConsent:enabled');
  const commands=await retest.innerText();
  assert.match(commands,/重新采集全部档位/);
  assert.match(commands,/d2h -d 8,9,10/);assert.doesNotMatch(commands,/h2d -d /);
  await shot('retest32');
  const busy=path.join(root,'busy-10');
  fs.writeFileSync(busy,'');
  await page.check('#retestConsent');await click('startRetest');
  await page.waitForFunction(()=>document.querySelector('#retestDialog [role=alert]')?.textContent.includes('占用'));
  assert.equal(count(),2);
  await retest.getByRole('button',{name:'取消'}).click();
  fs.unlinkSync(busy);fs.writeFileSync(bin,source);
  await click('retestFindings');await page.waitForSelector('#retestConsent:enabled');
  assert.equal(await page.isChecked('#retestConsent'),false);
  await page.check('#retestConsent');await click('startRetest');
  await page.waitForSelector('#retestDialog',{state:'detached'});await health();
  assert.equal(count(),3);
  assert.match(await page.innerText('#performanceHealth'),/100%/);
  await navHome();assert.equal(await page.inputValue('#yaml'),yaml);
  assert.deepEqual(errors,[]);
  console.log('PASS • all or selected retests, full original group, busy-device rejection, renewed consent, new batch and preserved YAML');
 }catch(e){
  if(page){
   console.error((await page.innerText('body')).slice(0,1950));
   await shot('error32',true);
  }
  throw e;
 }finally{
  fixture.stdin.end();
  if(browser)await browser.close();
 }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
