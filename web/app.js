'use strict';
const $ = id => document.getElementById(id);
let settings, ticket, job={}, historyItems=[], yamlMode=false, previewSeq=0;
const options = {
 h2d:[['default:latency','时延'],['ubmem:bw','UBMEM 带宽'],['acl:bw','ACL 自动阶梯']],
 p2p:[['urma:latency','URMA 时延'],['ubmem:latency','UBMEM 时延'],['urma:bw','URMA 带宽'],['ubmem:bw','UBMEM 带宽']],
 flops:['fp16','bf16','fp32','hf32','int8'],
 hccl:[['aiv,ccu','AIV + CCU'],['aiv','AIV'],['ccu','CCU'],['default','Default'],['aicpu_ts','AICPU TS']]
};
options.d2h=options.h2d;options.matrix=options.p2p;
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
 if(id==='reports'||id==='compare')return refreshHistory();
}
for(const b of document.querySelectorAll('nav button')) b.onclick=run(()=>tab(b.dataset.tab));
function invalidate(){
 previewSeq++;ticket=null;
 $('commands').textContent='请预览并检查实际执行命令。';
 $('planned').textContent='';$('issues').textContent='';
 $('confirm').checked=false;$('confirm').disabled=true;$('start').disabled=true;
}
function switchMode(yaml){
 yamlMode=yaml;highlight();
 $('formPane').hidden=yaml;$('yamlPane').hidden=!yaml;
 $('formTab').classList.toggle('selected',!yaml);$('yamlTab').classList.toggle('selected',yaml);
 invalidate();
}
$('formTab').onclick=()=>switchMode(false);$('yamlTab').onclick=()=>switchMode(true);
function configure(){
 const k=$('kind').value;
 list('metric',options[k]);
 $('sizeBox').hidden=k==='flops';
 $('opBox').hidden=$('dtypeBox').hidden=k!=='hccl';
 $('tip').textContent=k==='hccl'?'单机 2、4、8、16 卡。按升序输入卡号，双机请使用 YAML。更多参数可在模板中编辑。':
  k==='p2p'?'按源卡、目的卡顺序输入两个卡号。':k==='matrix'?'选择至少两张卡，测试所有有向卡对。':'使用明确的物理卡号，多卡用逗号分隔。';
 invalidate();
}
$('kind').onchange=configure;
$('metric').onchange=()=>{$('sizeBox').hidden=$('metric').value==='acl:bw'||$('kind').value==='flops';invalidate();};
for(const el of document.querySelectorAll('#formPane input,#formPane select,#yaml')) el.addEventListener('input',invalidate);
$('template').onchange=()=>{$('yaml').value=settings.templates[$('template').value];invalidate();};
$('upload').onchange=run(async()=>{
 const f=$('upload').files[0];if(!f)return;
 if(f.size>262144)throw Error('配置超过 256 KiB');
 $('yaml').value=await f.text();invalidate();
});
$('download').onclick=()=>{
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([$('yaml').value],{type:'text/yaml'}));
 a.download='suite.yaml';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
};
function selected(){return $('devices').value.split(',').map(x=>x.trim()).filter(Boolean);}
function highlight(){
 for(const b of $('cards').children)b.classList.toggle('chosen',!yamlMode&&selected().includes(b.dataset.id));
}
$('devices').oninput=highlight;
function build(){
 if(yamlMode)return $('yaml').value;
 const ids=selected(), type=$('kind').value, metric=$('metric').value;
 if(!ids.length||ids.some(x=>!/^\d+$/.test(x))||new Set(ids).size!==ids.length)throw Error('请指定不重复的设备号');
 const test={type,repeat:Number($('repeat').value),warmup:Number($('warmup').value)};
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
 $('updated').textContent='更新于 '+d.updated;
 $('count').textContent=d.cards.length+' 张 NPU · '+d.cards.filter(x=>x.idle).length+' 张健康空闲';
 $('message').textContent=d.error||'仅可选择已授权且健康空闲的卡。空闲状态不代表已预约。';
 $('cards').replaceChildren(...d.cards.map(c=>{
  const b=document.createElement('button');b.className='card '+(c.idle&&c.allowed?'free':c.state.includes('占用')?'busy':'');
  b.textContent='NPU '+c.id;b.dataset.id=c.id;b.disabled=!(c.idle&&c.allowed);
  const s=document.createElement('span');s.textContent=c.idle&&!c.allowed?'空闲 · 未授权':c.state;b.append(s);
  b.onclick=()=>{if(yamlMode)switchMode(false);let ids=selected();ids=ids.includes(c.id)?ids.filter(x=>x!==c.id):ids.concat(c.id);
   $('devices').value=ids.join(',');highlight();invalidate();};
  return b;
 }));highlight();
}
$('refresh').onclick=run(devices);
$('preview').onclick=run(async()=>{
 invalidate();const seq=previewSeq;
 const p=await api('preview',{yaml:build()});if(seq!==previewSeq)return;
 $('commands').textContent=p.commands;
 $('planned').textContent=p.tasks+' 项 · '+p.total+' 条正式命令';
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
 $('progressText').textContent=s.total?s.done+' / '+s.total+' 条已结束':'';
 $('info').textContent=s.id?'设备 '+s.devices.join(',')+' · '+s.id:'网页任务串行执行，关闭页面不会中止运行。';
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
 settings=await api('info');$('gate').hidden=true;$('shell').hidden=false;
 $('version').textContent='v'+settings.version;
 $('scope').textContent=settings.allowed.length?'授权卡号 · '+settings.allowed.join(', '):'只读模式 · 未授予执行权限';
 list('template',Object.keys(settings.templates));$('template').value='quick';$('template').onchange();
 list('op',['all_reduce','reduce_scatter','reduce_scatterv','reduce','all_gather','all_gatherv','alltoall','alltoallv','alltoallvc','broadcast','scatter']);
 configure();await poll();
 if(!started){
  started=true;
  setInterval(()=>{if(!$('shell').hidden&&!document.hidden)poll().catch(e=>alertBox(e.message));},2000);
  setInterval(()=>{if(!$('home').hidden&&!$('shell').hidden&&!document.hidden)devices().catch(e=>alertBox(e.message));},7000);
 }
 await devices();
}
$('login').onsubmit=async e=>{
 e.preventDefault();
 try{await api('login',{token:$('secret').value.trim()});$('secret').value='';await init();}
 catch(err){$('loginError').textContent=err.message;}
};
init().catch(e=>{if(!$('shell').hidden)alertBox(e.message);});
