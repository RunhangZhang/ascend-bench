'use strict';
const $ = id => document.getElementById(id);
let settings, ticket, job={}, historyItems=[], yamlMode=false, previewSeq=0;
const allOptions = {
 h2d:[['default:latency','时延'],['ubmem:bw','UBMEM 带宽'],['acl:bw','ACL 自动阶梯']],
 p2p:[['urma:latency','URMA 时延'],['ubmem:latency','UBMEM 时延'],['urma:bw','URMA 带宽'],['ubmem:bw','UBMEM 带宽']],
 flops:['fp16','bf16','fp32','hf32','int8'],
 hccl:[['aiv,ccu','AIV + CCU'],['aiv','AIV'],['ccu','CCU'],['default','Default'],['aicpu_ts','AICPU TS']]
};
const options={};
function list(id,items){
 $(id).replaceChildren(...items.map(item=>Array.isArray(item)?new Option(item[1],item[0]):new Option(item,item)));
}
function alertBox(msg=''){
 $('notice').hidden=!msg;
 $('notice').textContent=msg;
 if(msg) $('notice').scrollIntoView({block:'nearest'});
}
async function api(route,data){
 const resp=await fetch('/api/'+route,data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
 const result=await resp.json();
 if(!resp.ok){
  if(resp.status===401){$('gate').hidden=false;$('shell').hidden=true;}
  throw Error(result.error);
 }
 return result;
}
function run(fn){
 return async e=>{try{alertBox();await fn(e);}catch(err){alertBox(err.message);}};
}
function tab(id){
 for(const section of document.querySelectorAll('main>section')) section.hidden=section.id!==id;
 for(const b of document.querySelectorAll('nav button')) b.classList.toggle('selected',b.dataset.tab===id);
 if(id==='accept')return loadAcceptance();
 if(id==='hardware')return refreshHardware();
 if(id==='reports'||id==='compare')return refreshHistory();
}
for(const b of document.querySelectorAll('nav button')) b.onclick=run(()=>tab(b.dataset.tab));
function invalidate(){
 resetAccept();previewSeq++;ticket=null;plannedIds=[];
 $('commands').textContent='请预览并检查实际执行命令。';
 $('planned').textContent='';$('issues').textContent='';
 $('confirm').checked=false;$('confirm').disabled=true;$('start').disabled=true;
}
function switchMode(yaml){
 closeSuite();yamlMode=yaml;highlight();
 $('formPane').hidden=yaml;$('yamlPane').hidden=!yaml;
 $('formTab').classList.toggle('selected',!yaml);$('yamlTab').classList.toggle('selected',yaml);
 invalidate();
}
$('formTab').onclick=()=>switchMode(false);$('yamlTab').onclick=()=>switchMode(true);
let available=[],recommended=true,groups=[];
function defaults(){
 const k=$('kind').value,need=settings.counts[k]||1;
 const ids=available.slice(0,need);
 $('devices').value=ids.length===need?ids.join(','):'';
 $('devices').placeholder='需 '+need+' 张已授权空闲卡';
 recommended=true;highlight();invalidate();
}
function explain(resetSize=false){
 const k=$('kind').value,choice=$('metric').value,metric=choice.split(':')[1];
 const mode=$('execution').value,host=['h2d','d2h','flops'].includes(k);
 const cap=$('concurrency');
 cap.disabled=['native','serial'].includes(mode)||['hccl','p2p'].includes(k);
 $('capTitle').textContent=host&&mode==='auto'?'每组卡数上限':'最大同时命令数';
 cap.placeholder=cap.disabled?'此模式无需设置':k==='matrix'?'每对占用两张卡':'留空使用全部已选卡';
 $('modeTip').textContent=host?{
  auto:'多卡先用一条 -d 设备列表命令。仅当工具明确拒绝列表，才复查空闲并改用多进程。报告按实际方式分类。',
  native:'整个卡组使用一条命令。工具拒绝列表或结果缺卡时记为失败。',
  parallel:'每卡一个进程，同一批同时发令。进程重叠不代表设备内各档同步。',
  serial:'每次只测一张卡，可用作并发性能保持率的参考。'
 }[mode]:k==='matrix'&&mode!=='serial'?'同时运行不共享设备的卡对。':'';

 const hide=k==='flops'||choice==='acl:bw';
 $('sizeBox').hidden=hide;
 if(resetSize)$('size').value=hide?'':choice==='urma:bw'?'4MB':'4KB';
 $('tip').textContent=settings.descriptions[k]+' '+(settings.metrics[choice]||settings.metrics[metric]||'')+
  (k==='hccl'?' 当前算子 '+settings.operations[$('op').value]+'。按升序选择 2、4、8 或 16 卡。':
  ' 工具 '+(choice.startsWith('ubmem')?'ascend-dmi-ub':'ascend-dmi')+'。')+
  (choice==='urma:bw'?' 使用标准 P2P 带宽命令，实际通路以工具和环境为准。':'');
 invalidate();
}
function configure(){
 const k=$('kind').value;
 for(const option of $('execution').options){
  option.disabled=option.value==='parallel'&&['hccl','p2p'].includes(k)||
   option.value==='native'&&!['hccl','h2d','d2h','flops'].includes(k);
 }
 if($('execution').selectedOptions[0].disabled)$('execution').value='auto';
 list('metric',options[k]);$('metric').value=settings.defaults[k][0];
 $('opBox').hidden=$('dtypeBox').hidden=k!=='hccl';
 $('op').selectedIndex=$('dtype').selectedIndex=0;
 explain(true);if(recommended)defaults();
}
$('kind').onchange=configure;
$('execution').onchange=()=>explain();
$('metric').onchange=()=>explain(true);
$('op').onchange=()=>explain();
$('level').onchange=()=>{
 const [w,r]=settings.levels[$('level').value];
 $('warmup').value=w;$('repeat').value=r;invalidate();
};
$('reset').onclick=()=>{$('execution').value='auto';$('concurrency').value='';recommended=true;$('level').value='quick';$('level').onchange();configure();};
for(const el of document.querySelectorAll('#formPane input,#formPane select,#yaml')) el.addEventListener('input',invalidate);
$('template').onchange=()=>{closeSuite();$('matched').textContent='选择规格后点击按规格生成。';$('yaml').value=settings.templates[$('template').value];invalidate();};
$('upload').onchange=run(async()=>{
 const f=$('upload').files[0];if(!f)return;
 if(f.size>262144)throw Error('配置超过 256 KiB');
 $('yaml').value=await f.text();invalidate();
});
$('download').onclick=run(async()=>{
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([await effectiveYaml()],{type:'text/yaml'}));
 a.download='suite.yaml';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
});
function selected(){return $('devices').value.split(',').map(x=>x.trim()).filter(Boolean);}
let topology=[],groupSeq=0,plannedIds=[];
function selectCards(ids){
 recommended=false;
 $('devices').value=ids.join(',');
 invalidate();highlight();
}
function highlight(){
 const ids=selected(),bad=ids.filter(id=>!available.includes(id));
 for(const b of $('cards').children){
  const on=ids.includes(b.dataset.id);
  b.classList.toggle('chosen',on);b.setAttribute('aria-pressed',String(on));
  b.disabled=!on&&!available.includes(b.dataset.id);
 }
 $('picked').textContent='已选 '+ids.length+' 张'+(ids.length?' · '+ids.join(', '):'')+
  (bad.length?'　不可用或未授权：'+bad.join(', ')+'，请重新选卡。':'');
 $('picked').classList.toggle('stale',!!bad.length);
 $('allIdle').disabled=!available.length;
 $('clearCards').disabled=!ids.length;
 $('recommend').disabled=!available.length;
 const follow=$('reuse').checked;
 $('groupIds').disabled=follow;
 $('reuseHint').textContent=follow?'预览、执行和导出使用顶部卡号 '+(ids.join(', ')||'（未选）')+'。下方原配置保持不变。':'使用方案中保存的卡号。';
}
$('allIdle').onclick=()=>selectCards(available);
$('clearCards').onclick=()=>selectCards([]);
$('recommend').onclick=run(async()=>{
 const n=Number($('quantity').value);
 if(!Number.isInteger(n)||n<1||n>16)throw Error('数量应为 1 至 16 的整数');
 if(n>available.length)throw Error('只有 '+available.length+' 张已授权空闲卡，原选择未更改。');
 selectCards(available.slice(0,n));
});
function renderGroups(){
 const picker=$('pickGroup');
 picker.replaceChildren(new Option(topology.length?'选择完整卡组':'未配置分组',''));
 topology.forEach((ids,i)=>{
  const free=ids.filter(x=>available.includes(x)).length;
  const opt=new Option('组 '+(i+1)+' · '+ids.join(',')+' ('+free+'/'+ids.length+' 可用)',String(i));
  opt.disabled=free!==ids.length;picker.add(opt);
 });
 picker.disabled=!topology.length;
}
async function readGroups(){
 const seq=++groupSeq,name=$('groupSource').value;
 topology=[];renderGroups();
 if(!name)return;
 const data=await api('profiles',{name});
 if(seq!==groupSeq)return;
 topology=(data.profile.groups||'').split(';').filter(Boolean).map(g=>g.split(','));
 renderGroups();
}
$('groupSource').onchange=run(readGroups);
$('pickGroup').onchange=run(async()=>{
 const picker=$('pickGroup'),ids=topology[picker.value];picker.value='';
 if(!ids)return;
 if(ids.some(id=>!available.includes(id)))throw Error('该组含不可用设备，请刷新');
 selectCards(ids);
});
$('reuse').onchange=()=>{invalidate();highlight();};
function binding(){
 if(!$('reuse').checked)return {};
 const ids=selected();
 if(!ids.length||ids.some(id=>!available.includes(id)))throw Error('请先在顶部选择可用设备');
 return {selection:ids};
}
async function effectiveYaml(){
 if(!yamlMode||!$('reuse').checked)return build();
 return (await api('suite',{yaml:build(),...binding()})).yaml;
}
$('devices').oninput=()=>{recommended=false;highlight();};
function build(){
 if(yamlMode)return $('yaml').value;
 const ids=selected(), type=$('kind').value, metric=$('metric').value;
 if(!ids.length)throw Error('已授权空闲卡不足，请确认使用权并刷新设备。');
 if(ids.some(x=>!/^\d+$/.test(x))||new Set(ids).size!==ids.length)throw Error('请指定不重复的设备号');
 const test={type,execution:$('execution').value,repeat:Number($('repeat').value),warmup:Number($('warmup').value)};
 if(!$('concurrency').disabled&&$('concurrency').value)test.concurrency=Number($('concurrency').value);
 if(type==='hccl'){
  test.ranks=ids.length;
  if(ids.length===16&&ids.join(',')!==Array.from({length:16},(_,i)=>i).join(','))throw Error('16 卡模式需要 0–15 全部设备');
  if(ids.length!==16)test.devices=ids;
  Object.assign(test,{op:$('op').value,dtype:$('dtype').value,mode:metric,size:$('size').value});
 }else{
  test[type==='p2p'?'pair':'devices']=ids;
  if(type==='flops')test.precision=metric;
  else{
   [test.backend,test.metric]=metric.split(':');
   if(test.backend!=='acl')test.size=$('size').value;
  }
 }
 return JSON.stringify({name:type.toUpperCase()+' · '+ids.join(','),tests:[test]},null,2);
}
async function devices(){
 const d=await api('devices');
 available=d.cards.filter(c=>c.idle&&c.allowed).map(c=>c.id);
 $('updated').textContent='更新于 '+d.updated;
 $('count').textContent=d.cards.length+' 张 NPU · '+d.cards.filter(x=>x.idle).length+' 张健康空闲 · '+available.length+' 张可选';
 $('message').textContent=d.error||'仅可选择已授权且健康空闲的卡。空闲状态不代表已预约。';
 $('cards').replaceChildren(...d.cards.map(c=>{
  const b=document.createElement('button');b.className='card '+(c.idle&&c.allowed?'free':c.state.includes('占用')?'busy':'');
  b.textContent='NPU '+c.id;b.dataset.id=c.id;b.disabled=!(c.idle&&c.allowed);
  const s=document.createElement('span');s.textContent=c.idle&&!c.allowed?'空闲 · 未授权':c.state;b.append(s);
  b.onclick=()=>{
   const ids=selected();
   selectCards(ids.includes(c.id)?ids.filter(x=>x!==c.id):ids.concat(c.id));
  };
  return b;
 }));highlight();renderGroups();
 if(plannedIds.some(x=>!available.includes(x))){
  invalidate();$('issues').textContent='计划中的设备已不可用，请重新预览。';
 }
}
$('refresh').onclick=run(devices);
$('preview').onclick=run(async()=>{
 invalidate();const seq=previewSeq;
 const yaml=await effectiveYaml();if(seq!==previewSeq)return;
 const p=await api('preview',{yaml});if(seq!==previewSeq)return;
 const unavailable=p.devices.filter(id=>!available.includes(id));
 if(unavailable.length&&!p.issues.length)p.issues.push('设备 '+unavailable.join(', ')+' 不空闲或状态未知，请刷新后重试。');
 plannedIds=p.issues.length?[]:p.devices;
 $('commands').textContent=p.commands;
 $('planned').textContent=p.tasks+' 项 · '+p.total+' 个正式计划';
 $('issues').textContent=p.issues.join('\n');
 ticket=p.ticket;$('confirm').disabled=!!p.issues.length;
});
$('confirm').onchange=()=>{$('start').disabled=!ticket||!$('confirm').checked||job.active;};
$('start').onclick=run(async()=>{
 const code=ticket;invalidate();
 update(await api('start',{ticket:code,confirm:true}));await tab('jobs');
});
function update(s){
 job=s;
 $('badge').textContent=s.active?s.state:settings.allowed.length?'本机服务':'只读预览';
 $('state').textContent=s.state;
 $('task').textContent=s.name||'暂无网页任务';
 $('progress').max=s.total||1;$('progress').value=s.done||0;
 $('progressText').textContent=s.total?s.done+' / '+s.total+' 个计划已结束':'';
 $('info').textContent=s.id?'设备 '+s.devices.join(',')+' · '+s.id:'任务依次执行，任务内按所选模式调度多卡。关闭页面不会中止运行。';
 $('log').textContent=s.log||'暂无日志';
 if($('follow').checked)$('log').scrollTop=$('log').scrollHeight;
 $('pause').disabled=$('stop').disabled=!s.active||s.state==='等待停止';
 $('pause').textContent=s.state.includes('暂停')?'继续':'暂停';
 $('confirm').onchange();
}
async function poll(){update(await api('status'));}
$('pause').onclick=run(async()=>update(await api('control',{id:job.id,action:job.state.includes('暂停')?'resume':'pause'})));
$('stop').onclick=run(async()=>{if(confirm('当前命令结束后停止此批次？'))update(await api('control',{id:job.id,action:'stop'}));});
$('viewResults').onclick=run(()=>tab('reports'));
function link(path,name){
 const a=document.createElement('a');a.href='/files/'+path.split('/').map(encodeURIComponent).join('/');
 a.target='_blank';a.rel='noopener';a.textContent=name;return a;
}
function showHistory(){
 const items=historyItems.filter(t=>t.path.toLowerCase().includes($('search').value.trim().toLowerCase()));
 $('history').replaceChildren(...items.map(t=>{
  const r=document.createElement('div');r.className='record';
  const name=document.createElement('strong');name.textContent=t.path;
  const time=document.createElement('small');time.textContent=new Date(t.time*1000).toLocaleString();
  r.append(name,time,document.createElement('br'),link(t.path,'打开报告 ↗'));
  for(const file of t.files)r.append(link(file,file.split('/').pop()));
  return r;
 }));
 if(!items.length)$('history').textContent='暂无匹配报告。';
}
async function refreshHistory(){
 historyItems=await api('history');showHistory();
 const choices=historyItems.filter(t=>t.rows).map(t=>t.path);
 list('base',choices);list('current',choices);
 if(choices.length>1)$('base').selectedIndex=1;
 $('diff').disabled=choices.length<2;
 $('compared').textContent=choices.length<2?'至少需要两份含 rows.json 的单项报告。':'';
}
$('search').oninput=showHistory;$('reload').onclick=run(refreshHistory);
$('diff').onclick=run(async()=>{
 const base=$('base').value,current=$('current').value;
 if(base===current)throw Error('请选择不同批次');
 const data=await api('compare',{base,current,threshold:Number($('threshold').value)});
 $('compared').replaceChildren(link(data.path,'打开对比报告 ↗'),link(data.path.replace('.html','.csv'),'下载 CSV'));
});
let started=false;
async function init(){
 settings=await api('info');
 const enabled=settings.developer&&!settings.developerIssue;
 for(const k of ['h2d','p2p']){
  options[k]=allOptions[k].filter(x=>!x[0].startsWith('ubmem')||enabled);
 }
 options.d2h=options.h2d;options.matrix=options.p2p;options.flops=allOptions.flops;options.hccl=allOptions.hccl;
 $('mode').textContent=$('envMode').textContent=enabled?'开发者模式 · UBMEM 已启用':settings.developer?'开发者模式 · UBMEM 不可用':'标准模式';
 $('paths').textContent='CANN  '+settings.cann+'\nAscend-DMI  '+settings.dmi;
 $('devHint').textContent=settings.developerIssue||(enabled?'UBMEM 扩展已就绪。':'标准模式不需要 UBMEM 扩展。开发者请在 Ascend-DMI/bin 准备 ascend-dmi-ub 后，用 web --developer 启动。');
 $('gate').hidden=true;$('shell').hidden=false;
 $('version').textContent='v'+settings.version;
 $('scope').textContent=settings.allowed.length===16?'授权范围 · 0–15':settings.allowed.length?'授权卡号 · '+settings.allowed.join(', '):'只读模式 · 未授予执行权限';
 refreshProfiles(settings.profiles,settings.preferred);fillTemplates('quick');
 list('op',['all_reduce','reduce_scatter','reduce_scatterv','reduce','all_gather','all_gatherv','alltoall','alltoallv','alltoallvc','broadcast','scatter']);
 configure();await poll();
 if(!started){
  started=true;
  setInterval(()=>{if(!$('shell').hidden&&!document.hidden)poll().catch(e=>alertBox(e.message));},2000);
  setInterval(()=>{if(!$('home').hidden&&!$('shell').hidden&&!document.hidden)devices().catch(e=>alertBox(e.message));},7000);
 }
 await devices();defaults();
}
$('login').onsubmit=async e=>{
 e.preventDefault();
 try{await api('login',{token:$('secret').value.trim()});$('secret').value='';await init();}
 catch(err){$('loginError').textContent=err.message;}
};
init().catch(e=>{if(!$('shell').hidden)alertBox(e.message);});

$('openDoctor').onclick=run(()=>tab('doctor'));
$('target').onchange=()=>{$('skipUb').disabled=!['all','hccl'].includes($('target').value);};
let checks=[];
function showChecks(){
 const blocks=[];
 for(const group of groups){
  const rows=group.rows.filter(r=>!$('problems').checked||['FAIL','WARN'].includes(r[0]));
  if(!rows.length)continue;
  const box=document.createElement('details'),head=document.createElement('summary');
  head.textContent=group.status+'   '+group.name+' · '+group.count;
  head.className='result'+group.status;box.append(head);
  box.open=$('problems').checked;
  for(const row of rows){
   const el=document.createElement('div');el.className='envRow';
   for(const value of row){const span=document.createElement('span');span.textContent=value;el.append(span);}
   el.firstChild.className='result'+row[0];box.append(el);
  }
  blocks.push(box);
 }
 $('checks').replaceChildren(...blocks);
 if(!blocks.length)$('checks').textContent='未发现失败或警告。';
}
$('problems').onchange=showChecks;
$('checkEnv').onclick=run(async()=>{
 $('checkEnv').disabled=$('target').disabled=true;
 $('doctorLinks').replaceChildren();$('doctorResults').hidden=true;
 $('doctorState').textContent='正在检查本机环境，请稍候…';
 try{
  const result=await api('doctor',{target:$('target').value,skip_ub:$('skipUb').checked});
  checks=result.checks;groups=result.groups;
  $('ready').textContent=Object.entries(result.capabilities).map(([k,v])=>k+' · '+v).join('　');
  $('doctorState').textContent=['FAIL','WARN','PASS','INFO'].map(code=>code+' '+groups.filter(r=>r.status===code).length).join('  ·  ');
  $('doctorLinks').append(link(result.path,'打开 HTML 报告 ↗'),link(result.path.replace('.html','.json'),'下载 JSON'));
  $('doctorResults').hidden=false;showChecks();
 }catch(err){$('doctorState').textContent='诊断未完成';throw err;}
 finally{$('checkEnv').disabled=$('target').disabled=false;}
});

function closeSuite(){
 $('editor').hidden=true;$('groupIds').value='';
 $('generate').disabled=$('preview').disabled=$('excel').disabled=$('download').disabled=false;
}
for(const id of ['template','upload','yaml'])$(id).addEventListener(id==='yaml'?'input':'change',closeSuite);
function editSuite(data){
 invalidate();
 $('suiteRows').replaceChildren(...data.rows.map((task,i)=>{
  const row=document.createElement('div'),label=document.createElement('label');
  const check=document.createElement('input'),limit=document.createElement('input'),unit=document.createElement('select');
  check.type='checkbox';check.checked=true;check.value=i+1;
  label.append(check,document.createTextNode([task.name||task.type,task.backend,task.metric||task.op,task.size||task.precision,task.pair||task.devices].filter(Boolean).join(' · ')));
  limit.type='number';limit.step='any';limit.placeholder='目标值';limit.value=task.target??'';
  const units=task.type==='hccl'?['us','GB/s']:task.type==='flops'?['TFLOPS','TOPS']:task.metric==='latency'?['ns']:task.metric==='bw'?['GB/s']:['ns','GB/s'];
  units.forEach(u=>unit.add(new Option(u,u)));unit.value=task.unit||units[0];
  row.append(label,limit,unit);return row;
 }));
 $('editor').hidden=false;
 $('generate').disabled=$('preview').disabled=$('excel').disabled=$('download').disabled=true;
}
$('editSuite').onclick=run(async()=>editSuite(await api('suite',{yaml:$('yaml').value})));
$('applySuite').onclick=run(async()=>{
 const indices=[],limits=[];
 for(const row of $('suiteRows').children){
  const [check,limit]=row.querySelectorAll('input');
  if(!check.checked)continue;
  if(!limit.validity.valid)throw Error('请输入有效目标值');
  indices.push(+check.value);limits.push(limit.value?[Number(limit.value),row.lastChild.value]:null);
 }
 const data=await api('suite',{yaml:$('yaml').value,indices,limits,devices:$('reuse').checked?'':$('groupIds').value.trim()});
 $('yaml').value=data.yaml;closeSuite();invalidate();
});
$('sheet').onchange=run(async()=>{
 const file=$('sheet').files[0];if(!file)return;
 $('sheet').value='';invalidate();
 if(file.size>350000)throw Error('请选择小于 350 KB 的标准方案表');
 const bytes=new Uint8Array(await file.arrayBuffer());
 let s='';for(const byte of bytes)s+=String.fromCharCode(byte);
 const data=await api('suite',{file:btoa(s)});
 closeSuite();$('yaml').value=data.yaml;editSuite(data);
});
$('excel').onclick=run(async()=>{
 const data=await api('suite',{yaml:$('yaml').value,export:true,...binding()});
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(data.file),c=>c.charCodeAt(0))]));
 a.download='suite.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
});

function fillTemplates(key){
 const prefix=$('family').value.toLowerCase();
 const items=Object.entries(settings.templates).filter(([k])=>k.startsWith(prefix)).map(([k,v])=>[k,(v.match(/^name: *(.*)/m)?.[1]||k)+' · '+k]);
 list('template',items);
 if(key)$('template').value=key;
 $('template').onchange();
}
$('family').onchange=()=>fillTemplates();
function refreshProfiles(names,name){
 for(const id of ['library','profile','groupSource']){
  list(id,[['',id==='groupSource'?'选择硬件规格':'不使用规格 · 可下载示例'],...names]);
  $(id).value=name;
 }
 readGroups().catch(e=>alertBox(e.message));
}
async function refreshHardware(){
 const name=$('library').value;
 const data=await api('profiles',{name});
 $('setDefault').textContent=name?(data.preferred===name?'当前推荐规格':'设为推荐规格'):'清除推荐规格';
 $('editBase').disabled=!name;
 $('specInfo').textContent=name?'':'点击「新建指标基线」即可开始。';
 if(name){
  const table=document.createElement('table'),rules=data.profile.rules;
  for(const row of [['类型','方式','范围','档位','项目','验收线'],...rules.map(r=>[
   r.type+' '+(r.metric||''),r.backend||'全部',r.scope||'全部',r.size||'全部',r.item||r.metric||'全部',
   (['ns','us'].includes(r.unit)?'≤ ':'≥ ')+(r.expected*(r.percent??100)/100)+' '+r.unit])]){
   const tr=table.insertRow();for(const value of row)tr.insertCell().textContent=value;
  }
  $('specInfo').append(table);
 }
 const inv=await api('network',{name});
 $('inventory').replaceChildren();
 for(const [k,v] of Object.entries(inv.detected)){
  const d=document.createElement('details'),h=document.createElement('summary'),p=document.createElement('pre');
  h.textContent=k+(v.length<48?' · '+v:'');p.textContent=v;d.append(h,p);$('inventory').append(d);
 }
 $('declared').textContent='导入信息 · '+inv.declared+(inv.mismatch?' · 卡数与探测不一致，请复核':'')+'。同组与跨组仅依据导入分组。';
 const table=document.createElement('table');
 for(const [i,row] of inv.matrix.entries()){
  const tr=table.insertRow();
  row.forEach((x,j)=>{
   const cell=tr.insertCell();cell.textContent=x;
   if(!j&&i)cell.title=inv.cards[i-1][2];
   if(x==='同组')cell.className='same';
  });
 }
 $('fabric').replaceChildren(table);
}
$('setDefault').onclick=run(async()=>{
 const name=$('library').value;
 await api('profiles',{name,default:name});$('groupSource').value=name;await readGroups();$('profile').value=name;invalidate();await refreshHardware();
});
$('library').onchange=$('scan').onclick=run(refreshHardware);
$('manage').onclick=run(()=>{$('library').value=$('profile').value;return tab('hardware');});
$('useProfile').onclick=run(()=>{switchMode(true);$('profile').value=$('library').value;return tab('home');});
$('importProfile').onchange=run(async()=>{
 const file=$('importProfile').files[0];if(!file)return;
 $('importProfile').value='';
 if(file.size>300000)throw Error('规格文件不能超过 300 KB');
 let text='';for(const byte of new Uint8Array(await file.arrayBuffer()))text+=String.fromCharCode(byte);
 const body={file:btoa(text)};
 let result;
 try{result=await api('profiles',body);}
 catch(e){
  if(!e.message.includes('同名规格')||!confirm('替换规格库中的同名规格？'))throw e;
  result=await api('profiles',{...body,replace:true});
 }
 refreshProfiles(result.names,result.profile.name);invalidate();await refreshHardware();
});
$('specFile').onclick=run(async()=>{
 const data=await api('profiles',{name:$('library').value,export:true});
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(data.file),c=>c.charCodeAt(0))]));
 a.download='hardware.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
});
$('profile').onchange=()=>{invalidate();$('matched').textContent='尚未应用，请点击按规格生成。';};
$('generate').onclick=run(async()=>{
 invalidate();
 const data=await api('suite',{yaml:$('yaml').value,profile:$('profile').value});
 $('yaml').value=data.yaml;
 $('matched').textContent=$('profile').value?'已绑定 '+$('profile').value+'。按实际档位和卡组验收，未匹配仅采集。':'已移除嵌入的规格，保留手工目标。';
 await $('preview').onclick();
});

let baseDraft=null;
const metaFields={name:'baseName',chip:'baseChip',cards:'baseCards',nodes:'baseNodes',fabric:'baseFabric',groups:'baseGroups'};
function updateBaseline(){
 let count=0;
 for(const row of $('baseRows').children){
  const [check,value,percent]=row.querySelectorAll('input');
  value.disabled=percent.disabled=!check.checked;
  if(check.checked)count++;
  const threshold=value.valueAsNumber*percent.valueAsNumber/100;
  const unit=baseDraft.catalog[row.dataset.key].rule.unit;
  row.querySelector('output').textContent=check.checked&&threshold>0&&Number.isFinite(threshold)?
    (['ns','us'].includes(unit)?'≤ ':'≥ ')+Number(threshold.toPrecision(12))+' '+unit:'—';
 }
 $('baseCount').textContent='已选 '+count+' 项';
 $('saveBase').disabled=!count;
 $('baseError').textContent='';
}
async function openBaseline(name){
 const draft=await api('baselines',{name});
 baseDraft=draft;
 $('editorTitle').textContent=name?'编辑指标基线':'新建指标基线';
 const meta=draft.profile||{cards:$('cards').childElementCount||16,nodes:1};
 for(const [k,id] of Object.entries(metaFields))$(id).value=meta[k]??'';
 $('baseRows').replaceChildren();
 for(const [key,{label,rule}] of Object.entries(draft.catalog)){
  const old=draft.values[key],row=document.createElement('div');
  row.className='baseRow';row.dataset.key=key;
  const title=document.createElement('label'),check=document.createElement('input'),text=document.createElement('span'),note=document.createElement('small');
  check.type='checkbox';check.checked=!!old;title.className='check';
  text.textContent=label;note.textContent=rule.size+' · '+rule.unit;text.append(note);title.append(check,text);
  row.append(title);
  for(const [caption,max,val] of [['基线值',1e15,old?.expected??''],['比例 %',1000,old?.percent??100]]){
   const input=document.createElement('input');
   input.type='number';input.min='0.000000000001';input.max=max;input.step='any';input.required=true;
   input.placeholder=caption;input.value=val;input.setAttribute('aria-label',label+' '+rule.size+' '+caption);
   row.append(input);
  }
  row.append(document.createElement('output'));$('baseRows').append(row);
 }
 $('kept').textContent=(draft.preserved?'另有 '+draft.preserved+' 条自定义规则将原样保留。':'')+
   (name?'修改规格名称可另存。取消勾选会移除对应的常用规则。':'保存后可在「方案与验收」中按规格生成。');
 updateBaseline();$('baseEditor').showModal();$('baseEditor').scrollTop=0;
}
$('newBase').onclick=run(()=>openBaseline(''));
$('editBase').onclick=run(()=>openBaseline($('library').value));
$('cancelBase').onclick=()=>$('baseEditor').close();
$('baseForm').oninput=updateBaseline;
$('baseForm').onsubmit=async event=>{
 event.preventDefault();
 const body={save:true,original:baseDraft.profile,values:{}};
 for(const [k,id] of Object.entries(metaFields))body[k]=$(id).type==='number'?$(id).valueAsNumber:$(id).value.trim();
 for(const row of $('baseRows').children){
  const [check,value,percent]=row.querySelectorAll('input');
  if(check.checked)body.values[row.dataset.key]={expected:value.valueAsNumber,percent:percent.valueAsNumber};
 }
 if(body.name===body.original?.name){
  if(!confirm('更新规格「'+body.name+'」？未勾选的常用规则会被移除。'))return;
  body.replace=true;
 }
 $('saveBase').disabled=true;
 try{
  const data=await api('baselines',body);
  $('baseEditor').close();refreshProfiles(data.names,data.profile.name);invalidate();
  $('saveHint').textContent='已保存「'+data.profile.name+'」。点击「用于方案与验收」，再点「按规格生成」。';
  await refreshHardware();
 }catch(e){
  if($('baseEditor').open)$('baseError').textContent=e.message;
  else alertBox(e.message);
 }finally{$('saveBase').disabled=false;}
};

let acceptToken=null,acceptSeq=0;
function resetAccept(){
 acceptSeq++;acceptToken=null;
 $('acceptPreview').hidden=true;$('acceptOK').checked=false;$('acceptStart').disabled=true;
 $('delivered').replaceChildren();
}
function acceptOptions(){
 resetAccept();
 const merge=$('act').value==='merge',noPlan=!$('acceptSuite').value;
 $('runList').hidden=$('act').value==='test';
 $('acceptCards').disabled=noPlan;
 $('makeReport').textContent=merge?'生成验收报告':'预览验收命令';
 $('acceptHint').textContent=noPlan?'合并所有成功指标。选择目标方案可按设备和档位筛选。':
  '不勾选沿用选卡时，按方案中的设备号执行。当前方案请先在测试中心应用编辑。';
}
async function loadAcceptance(){
 const old=$('acceptSuite').value,profile=$('acceptProfile').value;
 list('acceptSuite',[['','仅历史 · 全部指标'],['current','测试中心当前 YAML / 已导入方案'],...Object.entries(settings.templates).map(([k,v])=>[k,v.match(/^name: *(.*)/m)?.[1]||k])]);
 $('acceptSuite').value=old;
 list('acceptProfile',[['','保留方案自带验收线'],...Array.from($('profile').options).slice(1).map(o=>o.value)]);
 $('acceptProfile').value=profile||$('profile').value;
 $('acceptIds').textContent=selected().join(', ')||'未选择';
 acceptOptions();
 await refreshLibrary();
 const rows=await api('sources');
 $('sourceList').replaceChildren(...rows.map(r=>{
  const line=document.createElement('label'),box=document.createElement('input');
  line.className='check';box.type='checkbox';box.value=r.path;
  line.append(box,document.createTextNode((r.path.endsWith('batch.json')?'批次 · ':'单项 · ')+r.path.split('/').slice(0,-1).join('/')));
  return line;
 }));
 if(!rows.length)$('sourceList').textContent='暂无原始数据，请核对 --results 目录。';
}
$('refreshRuns').onclick=run(loadAcceptance);
$('accept').onchange=e=>{
 if(e.target.id==='acceptOK')return;
 if(e.target.id==='act'&&$('act').value!=='merge'&&!$('acceptSuite').value)$('acceptSuite').value='acceptance';
 acceptOptions();
};
$('makeReport').onclick=run(async()=>{
 resetAccept();invalidate();const seq=acceptSeq;
 const action=$('act').value,key=$('acceptSuite').value;
 const body={action,history:action==='test'?[]:Array.from(document.querySelectorAll('#sourceList input:checked'),x=>x.value)};
 if(key)body.yaml=key==='current'?$('yaml').value:settings.templates[key];
 if($('acceptProfile').value)body.profile=$('acceptProfile').value;
 if(key&&$('acceptCards').checked){
  body.selection=selected();
  if(!body.selection.length)throw Error('请在测试中心顶部选卡');
 }
 const file=$('galaxy').files[0];
 if(!file)body.library=$('library').value;
 if(file||body.library){
  if(file)body.template=await templateBytes(file);
  body.overwrite=$('overwrite').checked;body.pair=$('fillPair').value.trim();
 }
 $('makeReport').disabled=true;
 try{
  const result=await api('accept',body);
  if(seq!==acceptSeq)return;
  $('delivered').textContent=result.note;
  if(result.files){
   $('delivered').append(document.createElement('br'),document.createTextNode(result.summary));
   for(const f of result.files)$('delivered').append(link(f,f.split('/').pop()));
   return;
  }
  const plan=result.plan;
  if(plan.devices.some(id=>!available.includes(id))&&!plan.issues.length)plan.issues.push('目标卡未显示为空闲，请刷新测试中心后重试。');
  $('acceptCommands').textContent=plan.total+' 个正式计划 · 使用设备 '+plan.devices.join(',')+'\n'+plan.commands;
  $('acceptIssues').textContent=plan.issues.join(' / ');
  $('acceptOK').disabled=!!plan.issues.length;
  $('acceptPreview').hidden=false;acceptToken=plan.ticket;
 }finally{$('makeReport').disabled=false;}
});
$('acceptOK').onchange=()=>{$('acceptStart').disabled=!acceptToken||!$('acceptOK').checked||job.active;};
$('acceptStart').onclick=run(async()=>{
 const ticket=acceptToken;resetAccept();
 update(await api('start',{ticket,confirm:true}));await tab('jobs');
});

const mapFields=['kind','backend','metric','group','device','size','item','unit','sheet','cell'];
const mapLabels=['类型 *','方式','指标 *','设备组','设备或卡对','字节或精度','项目','单位 *','工作表 *','单元格 *'];
let editSource='';
function templateBytes(file){
 if(file.size>8*1024*1024)throw Error('原表最大 8 MiB');
 return new Promise((resolve,reject)=>{
  const r=new FileReader();r.onload=()=>resolve(r.result.split(',')[1]);r.onerror=()=>reject(Error('读取失败'));r.readAsDataURL(file);
 });
}
async function refreshLibrary(req={},pick){
 const {items}=await api('report-templates',req);
 list('library',[['','不回填'],...items.map(t=>[t.name,(t.default?'默认 · ':'')+t.name+' · '+(t.count?t.count+' 条映射':'银河 PR')])]);
 $('library').value=pick??items.find(t=>t.default)?.name??'';
 resetAccept();
}
function addMap(rule={}){
 const row=document.createElement('fieldset');
 mapFields.forEach((key,i)=>{
  const label=document.createElement('label'),input=document.createElement('input');
  label.textContent=mapLabels[i];input.name=key;input.value=rule[key]??'';
  input.placeholder=['h2d','default','latency','8','8','4096','时延','ns','Sheet1','B2'][i];
  label.append(input);row.append(label);
 });
 const del=document.createElement('button');del.textContent='移除';del.className='light';
 del.onclick=()=>row.remove();row.append(del);$('mapRows').append(row);
}
$('metricFile').onchange=run(async()=>{
 const f=$('metricFile').files[0];if(!f)return;
 const rows=JSON.parse(await f.text()).tables['性能验收'].slice(1);
 list('metricPick',[['','手动填写'],...rows.map(r=>[JSON.stringify(r.slice(0,8)),r.slice(0,8).join(' / ')])]);
});
$('addMap').onclick=()=>{
 const values=JSON.parse($('metricPick').value||'[]');
 addMap(Object.fromEntries(values.map((v,i)=>[mapFields[i],v])));
};
$('tplMode').onchange=()=>{$('customRules').hidden=$('tplMode').value!=='custom';};
function clearEditor(){
 editSource='';$('tplName').value=$('tplFile').value=$('tplStatus').textContent='';
 $('tplDefault').checked=false;$('tplMode').value='auto';$('tplMode').onchange();$('mapRows').replaceChildren();
}
$('resetTpl').onclick=clearEditor;
$('editTpl').onclick=run(async()=>{
 const t=await api('report-templates',{op:'show',name:$('library').value});
 clearEditor();editSource=$('tplName').value=t.name;
 $('tplMode').value=t.rules?'custom':'auto';$('tplMode').onchange();
 (t.rules||[]).forEach(addMap);$('tplStatus').textContent='工作表 · '+t.sheets.join('、');
});
$('saveTpl').onclick=run(async()=>{
 const name=$('tplName').value.trim(),file=$('tplFile').files[0];
 if(!name||(!file&&!editSource))throw Error('请填写模板名称并上传文件或先编辑所选模板');
 const replace=Array.from($('library').options).some(o=>o.value===name);
 if(replace&&!confirm('替换已保存的模板「'+name+'」及映射？'))return;
 const rules=$('tplMode').value==='auto'?null:Array.from($('mapRows').children,
  row=>Object.fromEntries(Array.from(row.querySelectorAll('input'),x=>[x.name,x.value.trim()])));
 await refreshLibrary({op:'save',name,replace,rules,source:editSource,default:$('tplDefault').checked,file:file?await templateBytes(file):''},name);
 clearEditor();$('galaxy').value='';$('tplStatus').textContent='已保存并选用 '+name;
});
for(const op of ['default','clear','delete']){
 $(op+'Tpl').onclick=run(async()=>{
  const name=$('library').value;
  if(op!=='clear'&&!name)throw Error('请先选择已保存模板');
  if(op==='delete'&&!confirm('删除模板「'+name+'」及映射？'))return;
  await refreshLibrary({op,name});if(op==='delete')clearEditor();
  $('tplStatus').textContent=op==='delete'?'已删除':op==='clear'?'已取消默认':'默认模板 · '+name;
 });
}
