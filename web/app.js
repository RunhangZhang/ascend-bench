'use strict';
const $ = id => document.getElementById(id);
let settings, job={}, yamlMode=false, sceneMode=false, scene, previewSeq=0;
const allOptions = {
 h2d:[['default:latency','时延'],['ubmem:bw','UBMEM 带宽'],['acl:bw','ACL 自动阶梯']],
 p2p:[['urma:latency','URMA 时延'],['ubmem:latency','UBMEM 时延'],['urma:bw','URMA 带宽'],['ubmem:bw','UBMEM 带宽']],
 flops:['fp16','bf16','fp32','hf32','int8','hif8','mxfp4','fp8','mxfp8']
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
let screen='home', lastWorkspace='home';
function mark(el,on){
 el.classList.toggle('selected',on);
 el.setAttribute('aria-pressed',String(on));
}
function updateTabs(){
 const group=['doctor','hardware'].includes(screen)?'hardware':screen==='jobs'?'jobs':'home';
 for(const b of document.querySelectorAll('nav button'))mark(b,b.dataset.tab===group);
 $('workspace').hidden=!['home','projects'].includes(screen);
 $('envTabs').hidden=group!=='hardware';
 for(const b of document.querySelectorAll('.tabs button')){
  mark(b,screen==='home'?b.id===(yamlMode?'yamlTab':sceneMode?'sceneTab':'formTab'):b.dataset.tab===screen);
 }
}
async function tab(id){
 if(['projects','home','accept'].includes(screen))lastWorkspace=screen;
 if(screen!==id){
  cancelPick();
  previewSeq++;clearTimeout(autoTimer);
  $('confirm').checked=false;$('start').disabled=true;
  $('acceptOK').checked=false;$('acceptStart').disabled=true;
 }
 screen=id;
 for(const section of document.querySelectorAll('main>section'))section.hidden=section.id!==id;
 updateTabs();
 window.scrollTo(0,0);
 if(id==='projects')return Projects.open();
 if(id==='accept')return loadAcceptance();
 if(id==='hardware')return Promise.all([settings.dual?Dual.refresh():devices(),refreshHardware()]);
 if(id==='jobs')return refreshHistory();
 if(id==='home'){
  invalidate();
  await Promise.all([Projects.recent(),refreshHistory()]);
 }
}
for(const b of document.querySelectorAll('[data-tab]'))b.onclick=run(()=>tab(b.dataset.tab));
$('backWork').onclick=run(()=>tab(lastWorkspace));
let autoTimer, currentPlan, submitting=false;
function invalidate(){
 cancelPick();
 resetAccept();previewSeq++;currentPlan=null;
 clearTimeout(autoTimer);
 $('commands').textContent='';
 $('showCommands').disabled=true;
 $('dualYaml').disabled=true;$('planTarget').hidden=true;
 $('planned').textContent='';$('issues').textContent='';
 $('confirm').checked=false;$('confirm').disabled=true;$('start').disabled=true;
 $('remedies').hidden=true;
 if(sceneMode)$('saveProject').disabled=$('editScene').disabled=true;
 if(!settings||!started||screen!=='home')return;
 describe();Dual.allocation();
 autoTimer=setTimeout(previewPlan,yamlMode?390:Dual.active()?240:125);
}
function switchMode(yaml,scenes=false){
 yamlMode=yaml;sceneMode=scenes;
 if(settings.dual){
  Dual.changeKind();
  showPicker(null);
  if(!yaml)$('reuse').checked=false;
  showEdition();
  if(!yaml&&!scenes)applyCapabilities();
 }
 $('editionBar').hidden=yaml;
 $('formPane').hidden=$('testChoice').hidden=yaml||scenes;
 $('scenePane').hidden=!scenes;
 $('yamlPane').hidden=!yaml;
 $('saveActions').hidden=!(yaml||scenes);
 $('editScene').hidden=!scenes;
 $('saveProject').hidden=scenes&&settings.dual;
 $('saveProject').disabled=yaml&&!$('editor').hidden;
 $('workGrid').classList.toggle('yaml',yaml);
 if(recommended&&!yaml)defaults();
 updateTabs();highlight();invalidate();
}
$('formTab').onclick=run(()=>{switchMode(false);return tab('home');});
$('sceneTab').onclick=run(()=>{switchMode(false,true);return tab('home');});
$('yamlTab').onclick=run(()=>editYaml());
async function editYaml(text){
 if(typeof text==='string'){
  closeSuite();$('reuse').checked=false;$('yaml').value=text;
  $('template').selectedIndex=-1;$('matched').textContent='已加载已有方案，保留原配置和卡号。';
 }
 switchMode(true);
 await tab('home');
}
$('saveProject').onclick=run(async()=>{
 if(yamlMode&&!$('editor').hidden)throw Error('请先应用任务与验收线');
 await tab('projects');await Projects.create();
});
$('editScene').onclick=run(async()=>{
 if(!currentPlan||!sceneMode)return;
 if($('yaml').value&&!confirm('用当前场景的完整计划替换 YAML 编辑器中的内容？'))return;
 await editYaml(currentPlan.yaml);
});
$('dualYaml').onclick=run(async()=>{
 if(!currentPlan||(!Dual.active()&&!HcclForm.active()))return;
 const source=currentPlan;
 const yaml=Dual.active()?source.yaml:(await api('suite',{yaml:source.yaml})).yaml;
 if(source!==currentPlan||screen!=='home')return;
 const draft=$('yaml').value;
 if(draft&&draft!==settings.templates[$('template').value]&&draft!==yaml&&
    !confirm('用本次测试计划替换 YAML 编辑器中的内容？'))return;
 await editYaml(yaml);
});
function fold(key,area,open,label){
 $(area).hidden=!open;
 $(key).setAttribute('aria-expanded',String(open));
 $(key).textContent=label;
}
$('moreKinds').onclick=()=>fold('moreKinds','otherKinds',$('otherKinds').hidden,$('otherKinds').hidden?'收起 −':'更多测试 ＋');
function showPicker(id){
 if(activePick)invalidate();
 for(const name of ['manual','smart']){
  const open=name===id&&$(name).hidden;
  fold(name+'Toggle',name,open,open?'收起选卡 ‹':name==='smart'?'智能选卡 ›':'手动选卡 ›');
 }
}
$('manualToggle').onclick=()=>showPicker('manual');
$('smartToggle').onclick=()=>showPicker('smart');
$('advancedToggle').onclick=()=>fold('advancedToggle','advanced',$('advanced').hidden,$('advanced').hidden?'收起参数 ‹':'高级参数 ›');
const types={h2d:'H2D',d2h:'D2H',matrix:'P2P 矩阵',p2p:'P2P 单卡对',hccl:'HCCL',flops:'算力'};
function supports(n){
 if(yamlMode)return true;
 if(sceneMode)return n>=scene.min_cards&&(scene.id!=='hccl'||[2,4,8,16].includes(n));
 const k=$('kind').value;
 return k==='p2p'?n===2:k==='matrix'?n>=2:k==='hccl'?[2,4,8,16].includes(n):true;
}
function choose(n){
 if(Dual.active())return Dual.choose(n);
 if(!supports(n)||n>available.length)return;
 if(!$('smart').hidden||$('pool').value.trim()||$('strategy').value==='topology'){
  if($('smart').hidden)showPicker('smart');
  $('quantity').value=n;
  return $('recommend').click();
 }
 selectCards(available.slice(0,n));
}
for(const button of $('quantities').children)button.onclick=()=>choose(parseInt(button.textContent));
for(const button of document.querySelectorAll('[data-kind]')){
 button.onclick=()=>{
  const k=button.dataset.kind;
  if(k==='hccl'&&HcclForm.active())return;
  $('kind').value=k;
  if(k==='hccl'){
   HcclForm.reset();
   fold('advancedToggle','advanced',false,'高级参数 ›');
  }
  if(k!=='p2p')fold('moreKinds','otherKinds',false,'更多测试 ＋');
  if(Dual.active())Dual.changeKind();
  if(!supports(selected().length))recommended=true;
  configure();
  if(['flops','p2p'].includes(k)&&!Dual.active()){
   fold('advancedToggle','advanced',true,'收起参数 ‹');
  }
 };
}
for(const button of $('levels').children)button.onclick=()=>{
 $('level').value=button.dataset.level;$('level').onchange();
};
function reflectCards(){
 if(Dual.active())return;
 const ids=selected();
 $('cardIds').textContent=ids.join(', ')||'暂无选择';
 if($('smart').hidden)$('quantity').value=ids.length||minimumCards();
 for(const btn of $('quantities').children){
  const n=parseInt(btn.textContent);
  btn.disabled=n>available.length||!supports(n);
  mark(btn,n===ids.length);
 }
}
function describe(){
 Dual.layout();
 reflectCards();
 const collective=HcclForm.layout();
 $('consent').textContent='正在核对计划…';
 if(sceneMode){
  $('planTitle').textContent=scene.name;
  $('planDescription').textContent=scene.description;
  const mode={hccl:'AIV + CCU',concurrency:'三种方式对照',fabric:commercial()?'逐对串行':'独立卡对并行'};
  $('dispatch').textContent=mode[scene.id]||(commercial()?'逐卡串行':(Dual.active()?Dual.count():selected().length)===1?'单卡':'自动 · 原生优先');
  $('samples').textContent=(scene.warmup?'预热 '+scene.warmup+' 次 · ':'')+'采样 '+scene.repeat+' 次';
  $('measurement').textContent='综合报告';
  return;
 }
 const ids=selected(),k=$('kind').value,choice=$('metric').value;
 const count=Dual.active()?Dual.count():ids.length,latency=choice.endsWith(':latency');
 const warm=Number($('warmup').value),rep=Number($('repeat').value);
 const sampling=(warm?'预热 '+warm+' 次 · ':'')+'采样 '+rep+' 次';
 for(const b of document.querySelectorAll('[data-kind]')){
  mark(b,b.dataset.kind===k&&!Dual.paired());
  if(['h2d','d2h'].includes(b.dataset.kind))b.querySelector('b').textContent=types[b.dataset.kind]+(b.dataset.kind===k&&latency?' 时延':' 带宽');
 }
 for(const b of $('levels').children){
  const [w,r]=settings.levels[b.dataset.level];mark(b,w===warm&&r===rep);
 }
 const name=Dual.paired()?'H2D + D2H 带宽':types[k]+(['h2d','d2h'].includes(k)?latency?' 时延':' 带宽':'');
 const mode=$('execution').value;
 let dispatch={auto:'自动 · 原生优先',serial:'逐卡串行',parallel:'多进程并发',native:'仅原生多卡'}[mode];
 if(k==='matrix')dispatch=mode==='serial'?'逐对串行':'独立卡对并行';
 else if(k==='p2p')dispatch=latency?'单卡对':'单卡对 · 单向及双向';
 else if(collective)dispatch=collective.dispatch;
 else if(count===1)dispatch='单卡';
 if(!$('concurrency').disabled&&$('concurrency').value)dispatch+=' · 上限 '+$('concurrency').value;
 const metric=$('metric').selectedOptions[0]?.textContent||'';
 $('sampling').textContent=sampling;
 $('summary').textContent=collective?collective.summary:
  [metric,$('sizeBox').hidden?'':$('size').value,dispatch].filter(Boolean).join(' · ');
 $('planTitle').textContent=yamlMode?'检查方案中…':count+' 卡 · '+name;
 $('planDescription').textContent=yamlMode?'卡号和执行方式以解析后的方案为准。':Dual.paired()?
  '在同一卡组依次测量主机到设备、设备到主机的阶梯带宽。':k==='matrix'?
  '测量 '+count*(count-1)+' 条有向链路，生成'+(latency?'时延':'带宽')+'矩阵。':collective?
  collective.description:settings.descriptions[k];
 $('dispatch').textContent=yamlMode?'按方案':dispatch;
 $('samples').textContent=yamlMode?'按各项配置':sampling;
 $('measurement').textContent=yamlMode?'综合报告':k==='hccl'?'时延 · 带宽':k==='flops'?(choice==='int8'?'TOPS':'TFLOPS'):
  latency?'时延 · ns':(count>1&&['h2d','d2h'].includes(k)?'分卡':'')+'带宽 · GB/s';
}

let available=[],recommended=true,groups=[];
function minimumCards(){
 return sceneMode?scene.min_cards:settings.counts[$('kind').value]||1;
}
function defaults(){
 const need=minimumCards();
 const ids=available.slice(0,need);
 $('devices').value=ids.length===need?ids.join(','):'';
 $('devices').placeholder='需 '+need+' 张已授权空闲卡';
 recommended=true;highlight();invalidate();
}
function commercial(){
 const choice=$('edition').value;
 return (choice==='auto'?capabilities().edition:choice)==='commercial';
}
function capabilities(){return Dual.active()?Dual.capabilities():settings.capabilities;}
function renderScenes(){
 const limited=commercial();
 const catalog=settings.scenarios;
 scene=catalog.find(s=>s.id===scene?.id)||catalog[0];
 $('scenes').replaceChildren(...catalog.map(s=>{
  const b=document.createElement('button');
  b.dataset.scene=s.id;b.textContent=s.name;b.title=s.description;
  b.disabled=s.enhanced_only&&limited;
  if(b.disabled){b.title='商用版仅支持串行，需选择增强版';b.textContent+=' · 仅增强版';}
  mark(b,scene.id===s.id);
  b.onclick=()=>{
   scene=s;
   if(Dual.active())Dual.changeKind();
   for(const option of $('scenes').children)mark(option,option===b);
   if(recommended)defaults();
   else invalidate();
  };
  return b;
 }));
}
function showEdition(){
 const c=capabilities();
 $('edition').options[0].textContent='自动 · '+(c.mixed?'按执行侧识别':!c.standard&&!c.ub?'未检测到工具':c.edition==='commercial'?'商用版':'增强版');
 $('editionHint').textContent=c.mixed&&$('edition').value==='auto'?'两侧工具不同，按实际执行侧选择命令。':commercial()?(c.standard?'逐卡串行 · URMA · 无 UBMEM 和独立时延':'需安装 ascend-dmi'):
  !c.ub?'需安装 ascend-dmi-ub':c.standard?'原生多卡优先 · URMA / UBMEM':'可用 UBMEM · URMA 需要 ascend-dmi';
 renderScenes();
}
$('edition').onchange=()=>{
 showTools();$('execution').value='auto';configure();
};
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

 const hide=k==='flops'||k==='hccl'||choice==='acl:bw';
 $('sizeBox').hidden=hide;
 if(resetSize)$('size').value=hide?'':choice==='urma:bw'?'4MB':'4KB';
 $('tip').textContent=settings.descriptions[k]+' '+(settings.metrics[choice]||settings.metrics[metric]||'')+
  (k==='hccl'?' 每个算子和展开方式的组合独立打流。阶梯在一次 MPI 作业内完成，外部预热不计入结果。':
  ' 工具 '+(commercial()||choice.startsWith('urma:')?'ascend-dmi':'ascend-dmi-ub')+'。')+
  (choice==='urma:bw'?' 使用标准 P2P 带宽命令，实际通路以工具和环境为准。':'');
 invalidate();
}
function configure(){
 const k=$('kind').value;
 list('metric',options[k]||[]);$('metric').value=settings.defaults[k][0];
 applyCapabilities();
 explain(true);if(recommended)defaults();
}
function applyCapabilities(){
 const k=$('kind').value,c=capabilities();
 const serial=commercial()&&k!=='hccl';
 const forced=$('execution').options[0].disabled;
 for(const option of $('execution').options){
  option.disabled=serial?option.value!=='serial':option.value==='parallel'&&['hccl','p2p'].includes(k)||
   option.value==='native'&&!['hccl','h2d','d2h','flops'].includes(k);
 }
 if(forced&&!serial||$('execution').selectedOptions[0].disabled)$('execution').value=serial?'serial':'auto';
 for(const option of $('metric').options){
  const needsUB=serial&&/ubmem|latency/.test(option.value);
  const needsDMI=!serial&&!c.standard&&c.ub&&option.value.startsWith('urma:');
  option.disabled=needsUB||needsDMI;
  option.dataset.label??=option.textContent;
  option.textContent=option.dataset.label;
  if(option.disabled)option.textContent+=needsUB?' · 仅增强版':' · 缺少商用工具';
 }
 if($('metric').selectedOptions[0]?.disabled)$('metric').value=serial?settings.defaults[k][0]:'ubmem:bw';
}
$('kind').onchange=configure;
$('execution').onchange=()=>explain();
$('metric').onchange=()=>explain(true);
$('level').onchange=()=>{
 const [w,r]=settings.levels[$('level').value];
 $('warmup').value=w;$('repeat').value=r;invalidate();
};
$('reset').onclick=()=>{
 if(Dual.active())Dual.reset();
 if(HcclForm.active())HcclForm.reset();
 $('execution').value='auto';$('concurrency').value='';recommended=true;$('level').value='quick';$('level').onchange();configure();
};
for(const el of document.querySelectorAll('#advanced input,#advanced select,#yaml')) el.addEventListener('input',invalidate);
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
// Project and acceptance forms only bind unqualified, local ids.
function localWorkIds(){return Dual.active()?[]:selected();}
let topology=[],groupSeq=0,deviceSeq=0;
function selectCards(ids){
 $('pickHint').textContent='';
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
 $('recommend').disabled=!settings.allowed.length;
 reflectCards();
 const follow=$('reuse').checked;
 $('bindingPanel').hidden=!yamlMode;
 $('cardChoice').hidden=yamlMode&&!follow;
 $('groupIds').disabled=follow;
 $('reuseHint').textContent=follow?'预览、执行和导出使用工作台卡号 '+(ids.join(', ')||'（未选）')+'。下方原配置保持不变。':'使用方案中保存的卡号。';
}
$('allIdle').onclick=()=>selectCards(available);
$('clearCards').onclick=()=>selectCards([]);
let activePick=null;
function cancelPick(){
 if(!activePick)return;
 clearTimeout(activePick.timer);
 activePick=null;
 $('recommend').hidden=false;$('cancelPick').hidden=true;
 $('pickHint').textContent='';
}
function finishPick(message){
 cancelPick();invalidate();
 $('pickHint').textContent=message;
}
$('cancelPick').onclick=()=>finishPick('已取消匹配，原选择未更改。');
for(const el of document.querySelectorAll('#smart input,#smart select')){
 el.oninput=()=>{invalidate();$('pickHint').textContent='尚未应用，点击「匹配空闲卡」更新已选卡号。';};
}
async function matchCards(request){
 const {params,deadline}=request;
 try{
  if(deadline&&Date.now()>=deadline)return finishPick('等待已超时，原选择未更改。');
  const result=await api('pick',params);
  if(activePick!==request)return;
  if(deadline&&Date.now()>=deadline)return finishPick('等待已超时，原选择未更改。');
  if(result.devices.length){
   await devices();
   if(activePick!==request)return;
   if(result.devices.every(id=>available.includes(id))){
    cancelPick();selectCards(result.devices);
    const group=params.strategy!=='topology'?'':result.same_group?'同组 · ':'无可用同组，按编号 · ';
    $('pickHint').textContent=group+'已匹配 '+result.devices.join(', ')+'，请核对计划并确认使用权。';
    return;
   }
  }
  if(!deadline)return finishPick('当前可用卡不足，原选择未更改。可增加等待时间。');
  const remaining=deadline-Date.now();
  if(remaining<=0)return finishPick('等待已超时，原选择未更改。');
  $('pickHint').textContent='等待 '+params.count+' 张卡 · 当前可用 '+result.available+' 张 · 剩余 '+Math.ceil(remaining/1000)+' 秒';
  request.timer=setTimeout(()=>matchCards(request),Math.min(5000,remaining));
 }catch(e){
  if(activePick===request)finishPick(e.message);
 }
}
$('recommend').onclick=()=>{
 const count=Number($('quantity').value),wait=Number($('pickWait').value);
 if(!Number.isInteger(count)||count<1||count>16)return finishPick('数量应为 1 至 16 的整数');
 if(!supports(count))return finishPick('所选数量不适合当前测试，请调整卡数。');
 if(!Number.isInteger(wait)||wait<0||wait>86400)return finishPick('等待时间应为 0 至 86400 秒的整数。');
 const params={count,strategy:$('strategy').value},pool=$('pool').value.trim();
 if(pool)params.pool=pool.split(',').map(x=>x.trim());
 invalidate();clearTimeout(autoTimer);
 activePick={params,deadline:wait?Date.now()+1000*wait:0};
 $('recommend').hidden=true;$('cancelPick').hidden=false;
 $('pickHint').textContent=$('consent').textContent='正在匹配授权范围内的空闲卡…';
 matchCards(activePick);
};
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
 if(!ids.length||ids.some(id=>!available.includes(id)))throw Error('请先在工作台选择可用设备');
 return {selection:ids};
}
async function effectiveYaml(){
 if(Dual.active())return build();
 if(sceneMode)return (await api('suite',{yaml:build()})).yaml;
 if(!yamlMode||!$('reuse').checked)return build();
 return (await api('suite',{yaml:build(),...binding()})).yaml;
}
$('devices').oninput=()=>{recommended=false;highlight();invalidate();};
function build(){
 if(yamlMode)return $('yaml').value;
 const ids=selected(), type=$('kind').value, metric=$('metric').value;
 const placed=Dual.active();
 if(!placed){
  if(!ids.length)throw Error('已授权空闲卡不足，请确认使用权并刷新设备。');
  if(ids.some(x=>!/^\d+$/.test(x))||new Set(ids).size!==ids.length)throw Error('请指定不重复的设备号');
 }
 const edition=$('edition').value;
 if(sceneMode){
  if(placed)return Dual.recipe();
  if(scene.enhanced_only&&commercial())throw Error('多卡并发对照仅限增强版，请选择其他场景或切换测试工具。');
  return JSON.stringify({scenario:scene.id,settings:{devices:ids,edition}});
 }
 const test={type,edition,execution:$('execution').value,repeat:Number($('repeat').value),warmup:Number($('warmup').value)};
 if(!$('concurrency').disabled&&$('concurrency').value)test.concurrency=Number($('concurrency').value);
 if(type==='hccl'){
  if(!placed){
   test.ranks=ids.length;
   if(ids.length===16&&ids.join(',')!==Array.from({length:16},(_,i)=>i).join(','))throw Error('16 卡模式需要 0–15 全部设备');
   if(ids.length!==16)test.devices=ids;
  }
  Object.assign(test,HcclForm.task());
 }else{
  if(!placed)test[type==='p2p'?'pair':'devices']=ids;
  if(type==='flops')test.precision=metric;
  else{
   [test.backend,test.metric]=metric.split(':');
   if(test.backend!=='acl')test.size=$('size').value;
  }
 }
 if(placed)return Dual.recipe(test);
 return JSON.stringify({name:type.toUpperCase()+' · '+ids.join(','),tests:[test]},null,2);
}
async function devices(){
 const seq=++deviceSeq,d=await api('devices');
 if(seq!==deviceSeq)return;
 available=d.cards.filter(c=>c.idle&&c.allowed).map(c=>c.id).sort((a,b)=>a-b);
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
 reportDevices(d);
 if(currentPlan)checkReady();
 if(acceptToken&&acceptDevices.some(id=>!available.includes(id)))resetAccept();
}

function reportDevices(d){
 const n=d.cards.length;
 $('machineCards').replaceChildren(...d.cards.map(c=>{
  const el=document.createElement('span');
  el.className='tag'+(!c.idle||!c.allowed?' attention':'');
  el.textContent=c.id+' · '+(c.idle&&!c.allowed?'未授权':c.state);
  return el;
 }));
 $('machineSummary').textContent=$('count').textContent+' · '+d.updated;
 $('machineHint').textContent=d.error||$('scope').textContent+'。空闲状态不代表已预约。';
 if(!settings.dual){
  $('fleet').textContent=n?n+' 张 NPU':'设备未就绪';
  const c=settings.capabilities,warning=d.error||!c.standard&&!c.ub;
  $('health').textContent=d.error?'设备异常':!settings.allowed.length?'只读预览':warning?'工具待检查':c.edition==='commercial'?'商用 DMI 就绪':c.standard?'双工具就绪':'DMI-UB 就绪';
  $('health').classList.toggle('attention',!!warning);
 }
 if(!Dual.active())$('freeCount').textContent=available.length+' / '+n+' 张可用';
 reflectCards();
 Projects.sync();
}
function checkReady(){
 const p=currentPlan?.plan,ids=p?.devices||selected();
 const busy=p?.distribution?[]:ids.filter(id=>!available.includes(id));
 const errors=p?[...p.issues,...(p.toolIssues||[])]:[];
 if(!p?.distribution&&!settings.allowed.length)errors.unshift('只读预览。执行测试需启动服务时指定 --allow-devices。');
 else if(busy.length)errors.push('设备 '+busy.join(', ')+' 占用、异常或未授权。');
 if(job.active)errors.push('当前已有任务运行，请在「任务与报告」查看进度。');
 if(!p&&!errors.length)return;
 const blocked=!!errors.length||!p;
 if(blocked)$('confirm').checked=false;
 $('issues').textContent=errors.join('\n');
 $('remedies').hidden=!errors.length;
 $('rematch').hidden=!busy.length||yamlMode||ids.length>available.length;
 $('rematch').textContent='重新匹配 '+ids.length+' 卡';
 $('confirm').disabled=blocked||submitting;
 $('confirm').onchange();
}
async function previewPlan(){
 const seq=previewSeq;
 if(screen!=='home')return;
 try{
  if(yamlMode&&!$('editor').hidden){
   $('planTitle').textContent='正在编辑测试方案';
   $('planDescription').textContent='勾选要保留的任务，按需填写验收线，点击「应用到方案」后自动检查计划。';
   $('consent').textContent='等待应用配置';
   return;
  }
  const yaml=sceneMode?build():await effectiveYaml();
  if(seq!==previewSeq)return;
  const plan=await api('plan',{yaml});
  if(seq!==previewSeq)return;
  currentPlan={yaml:plan.yaml||yaml,plan};
  $('dualYaml').disabled=false;
  if(sceneMode)$('saveProject').disabled=$('editScene').disabled=false;
  $('commands').textContent=plan.commands;$('showCommands').disabled=false;
  if(yamlMode){
   $('planTitle').textContent=plan.name;
   $('planDescription').textContent='实际设备 '+plan.devices.join(', ')+' · '+plan.tasks+' 项测试';
  }
  $('planned').textContent=HcclForm.active()?HcclForm.planned(plan):
   yamlMode||sceneMode||plan.total>1?plan.tasks+' 项测试 · '+plan.total+' 个正式计划':'';
  $('consent').textContent='我已获准使用这 '+plan.devices.length+' 张卡';
  Dual.present(plan);
  $('saveProject').hidden=!!plan.distribution;
  checkReady();
 }catch(e){
  if(seq!==previewSeq)return;
  $('consent').textContent='计划未就绪';
  if(yamlMode)$('planTitle').textContent='请检查方案';
  if(Dual.active())Dual.allocation(null,true);
  $('issues').textContent=!settings.dual&&!settings.allowed.length?'只读预览。请在服务启动时指定 --allow-devices 或在 YAML 中查看命令。':e.message;
  $('remedies').hidden=false;$('rematch').hidden=true;
 }
}
$('rematch').onclick=()=>choose(selected().length);
async function refreshPlacement(){
 // Revoke consent before awaiting SSH. The old plan must not stay actionable.
 invalidate();clearTimeout(autoTimer);
 $('refresh').disabled=true;
 try{await Dual.refresh();}
 finally{
  $('refresh').disabled=false;
  if(screen==='home'&&Dual.active())invalidate();
 }
}
$('preview').onclick=run(async()=>{
 if(Dual.active())return refreshPlacement();
 await devices();invalidate();
});
$('refresh').onclick=run(async()=>{
 if(Dual.active())return refreshPlacement();
 const info=await api('info');
 const before=JSON.stringify(settings.capabilities);
 Object.assign(settings,{toolIssues:info.toolIssues,dmi:info.dmi,dmiUB:info.dmiUB,cann:info.cann,capabilities:info.capabilities});
 showTools();
 if(before!==JSON.stringify(settings.capabilities)){$('execution').value='auto';configure();}
 await devices();
 if(screen==='home'&&recommended&&!selected().length)defaults();
 else invalidate();
});
$('showCommands').onclick=()=>$('cmdDialog').showModal();
$('closeCmd').onclick=()=>$('cmdDialog').close();
$('confirm').onchange=()=>{
 $('start').disabled=!currentPlan||!$('confirm').checked||$('confirm').disabled||job.active||submitting;
};
async function launch(ticket){
 const status=await api('start',{ticket,confirm:true});
 resultsStarted(status);
 await tab('jobs');
}
$('start').onclick=run(async()=>{
 if($('start').disabled||!currentPlan)return;
 const seq=previewSeq,{yaml,plan}=currentPlan;
 submitting=true;$('confirm').disabled=$('start').disabled=true;
 try{
  // Calculate previews without creating a ticket on every edit. Only submit
  // this exact, approved configuration if it is still the displayed one.
  const {ticket,...fresh}=await api('preview',{yaml});
  if(seq!==previewSeq||screen!=='home'||!$('confirm').checked||JSON.stringify(plan)!==JSON.stringify(fresh)){
   throw Error('配置或任务状态已变化，请核对更新后的计划再启动。');
  }
  await launch(ticket);
 }finally{
  submitting=false;invalidate();
  if(screen==='home')await (Dual.active()?Dual.refresh():devices());
 }
});
function showTools(){
 showEdition();
 const c=settings.capabilities;
 $('mode').textContent=c.standard&&c.ub?'商用与增强工具已就绪':c.ub?'增强工具已就绪':c.standard?'商用工具已就绪':'DMI 工具待检查';
 $('envMode').textContent='测试工具与环境';
 $('paths').textContent='CANN  '+settings.cann+'\nascend-dmi  '+settings.dmi+'\nascend-dmi-ub  '+settings.dmiUB;
 const hint=commercial()?'商用版使用 ascend-dmi 串行测试 H2D、D2H、P2P URMA 带宽与算力。HCCL 使用独立工具。':
  '增强版使用 ascend-dmi 测 P2P URMA，使用 ascend-dmi-ub 测其他 DMI 项目。HCCL 使用独立工具。';
 const tools=settings.capabilities.tools;
 $('toolHint').textContent=[hint,tools['ascend-dmi'].issue,!commercial()&&tools['ascend-dmi-ub'].issue].filter(Boolean).join(' ');
}
async function reuseConfig(text){
 if(settings.dual)return editYaml(text);
 // Only round-trip exact Quick form recipes. YAML extensions, targets, and
 // multi-task recipes stay intact in the editor.
 let cfg;
 try{cfg=JSON.parse(text);}catch{return editYaml(text);}
 const t=cfg?.tests?.[0],k=t?.type;
 if(!Object.prototype.hasOwnProperty.call(types,k)||cfg.tests.length!==1||Object.keys(cfg).some(x=>!['name','tests'].includes(x)))return editYaml(text);
 const ids=t.devices||t.pair||(t.ranks===16?Array.from({length:16},(_,i)=>String(i)):null);
 if(!Array.isArray(ids)||!ids.every(x=>typeof x==='string'))return editYaml(text);
 const required=['repeat','warmup','execution'];
 if(!required.every(x=>x in t)||Object.keys(t).some(x=>!['type','devices','pair','edition',...required,'concurrency','op','dtype','mode','ranks','size','backend','metric','precision'].includes(x)))return editYaml(text);
 switchMode(false);recommended=false;
 $('edition').value=t.edition||'auto';showTools();
 $('kind').value=k;$('execution').value=t.execution;
 $('devices').value=ids.join(',');configure();
 if(k==='hccl')HcclForm.restore(t);
 else{
  $('metric').value=t.precision||(t.backend+':'+t.metric);
  if($('metric').selectedOptions[0]?.disabled)return editYaml(text);
 }
 explain(true);
 $('size').value=t.size??'';$('concurrency').value=t.concurrency??'';
 $('repeat').value=t.repeat;$('warmup').value=t.warmup;
 if(k==='p2p')fold('moreKinds','otherKinds',true,'收起 −');
 let rebuilt;
 try{rebuilt=JSON.parse(build()).tests[0];}catch{return editYaml(text);}
 if(!t.edition)delete rebuilt.edition;
 if(JSON.stringify(rebuilt,Object.keys(rebuilt).sort())!==JSON.stringify(t,Object.keys(t).sort()))return editYaml(text);
 highlight();await tab('home');
}

let started=false;
async function init(){
 settings=await api('info');
 Object.assign(options,allOptions,{d2h:allOptions.h2d,matrix:allOptions.p2p});
 await Dual.init();
 showTools();
 $('gate').hidden=true;$('shell').hidden=false;
 $('version').textContent='v'+settings.version;
 if(settings.dual){
  $('remedyEnv').onclick=run(()=>tab('hardware'));
  $('remedyEnv').textContent='设备与环境';
  $('reuse').parentElement.lastChild.textContent='用本机选卡覆盖本机方案';
 }
 $('scope').textContent=settings.allowed.length===16?'授权范围 · 0–15':settings.allowed.length?'授权卡号 · '+settings.allowed.join(', '):'只读模式 · 未授予执行权限';
 refreshProfiles(settings.profiles,settings.preferred);fillTemplates('quick');
 HcclForm.init();
 configure();await poll();
 if(!started){
  started=true;
  setInterval(()=>{if(!$('shell').hidden&&!document.hidden)poll().then(()=>{Projects.sync();if(currentPlan)checkReady();$('acceptOK').onchange();}).catch(e=>alertBox(e.message));},2000);
  setInterval(()=>{if(screen!=='jobs'&&!(settings.dual&&(screen==='hardware'||screen==='home'&&Dual.active()))&&!$('shell').hidden&&!document.hidden)devices().catch(e=>alertBox(e.message));},7000);
  setInterval(Dual.tick,15000);
 }
 await devices();defaults();
 await Promise.all([Projects.recent(),refreshHistory()]);
 if(settings.dual&&!Dual.registered()&&!job.active)await tab('hardware');
}
$('login').onsubmit=async e=>{
 e.preventDefault();
 const enter=$('login').querySelector('button');
 if(enter.disabled)return;
 enter.disabled=true;enter.textContent='正在连接…';$('loginError').textContent='';
 try{await api('login',{token:$('secret').value.trim()});$('secret').value='';await init();}
 catch(err){if($('shell').hidden)$('loginError').textContent=err.message;else alertBox(err.message);}
 finally{enter.disabled=false;enter.textContent='进入控制台 →';}
};
init().catch(e=>{if(!$('shell').hidden)alertBox(e.message);});

$('openDoctor').onclick=run(()=>tab(settings.dual?'hardware':'doctor'));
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
  const result=await api('doctor',{target:$('target').value,skip_ub:$('skipUb').checked,edition:$('edition').value});
  checks=result.checks;groups=result.groups;
  $('ready').textContent=Object.entries(result.capabilities).map(([k,v])=>k+' · '+v).join('　');
  $('doctorState').textContent=['FAIL','WARN','PASS','INFO'].map(code=>code+' '+groups.filter(r=>r.status===code).length).join('  ·  ');
  $('doctorLinks').append(link(result.path,'打开 HTML 报告 ↗'),link(result.path.replace('.html','.json'),'下载 JSON'));
  $('doctorResults').hidden=false;showChecks();
 }catch(err){$('doctorState').textContent='诊断未完成';throw err;}
 finally{$('checkEnv').disabled=$('target').disabled=false;}
});

function closeSuite(){
 $('editor').hidden=true;$('saveProject').disabled=false;$('groupIds').value='';
 $('generate').disabled=$('preview').disabled=$('excel').disabled=$('download').disabled=false;
}
for(const id of ['template','upload','yaml'])$(id).addEventListener(id==='yaml'?'input':'change',closeSuite);
function editSuite(data){
 invalidate();
 $('suiteRows').replaceChildren(...data.rows.map((task,i)=>{
  const row=document.createElement('div'),label=document.createElement('label');
  const check=document.createElement('input'),limit=document.createElement('input'),unit=document.createElement('select');
  check.type='checkbox';check.checked=true;check.value=i+1;
  const group=task.pair||task.devices?'原卡号 '+(task.pair||task.devices):'';
  label.append(check,document.createTextNode([task.name||task.type,task.backend,task.metric||task.op,task.size||task.precision,group].filter(Boolean).join(' · ')));
  limit.type='number';limit.step='any';limit.placeholder='目标值';limit.value=task.target??'';
  const units=task.type==='hccl'?['us','GB/s']:task.type==='flops'?['TFLOPS','TOPS']:task.metric==='latency'?['ns']:task.metric==='bw'?['GB/s']:['ns','GB/s'];
  units.forEach(u=>unit.add(new Option(u,u)));unit.value=task.unit||units[0];
  row.append(label,limit,unit);return row;
 }));
 $('editor').hidden=false;$('saveProject').disabled=true;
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
 for(const id of ['hardwareLibrary','profile','groupSource']){
  list(id,[['',id==='groupSource'?'选择硬件规格':'不使用规格 · 可下载示例'],...names]);
  $(id).value=name;
 }
 readGroups().catch(e=>alertBox(e.message));
}
async function refreshHardware(){
 const name=$('hardwareLibrary').value;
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
 const name=$('hardwareLibrary').value;
 await api('profiles',{name,default:name});$('groupSource').value=name;await readGroups();$('profile').value=name;invalidate();await refreshHardware();
});
$('hardwareLibrary').onchange=run(refreshHardware);
$('scan').onclick=run(()=>Promise.all([devices(),refreshHardware()]));
$('manage').onclick=run(()=>{$('hardwareLibrary').value=$('profile').value;return tab('hardware');});
$('useProfile').onclick=run(()=>{switchMode(true);$('profile').value=$('hardwareLibrary').value;return tab('home');});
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
 const data=await api('profiles',{name:$('hardwareLibrary').value,export:true});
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
   (name?'修改规格名称可另存。取消勾选会移除对应的常用规则。':'保存后可在「方案与 YAML」中按规格生成。');
 updateBaseline();$('baseEditor').showModal();$('baseEditor').scrollTop=0;
}
$('newBase').onclick=run(()=>openBaseline(''));
$('editBase').onclick=run(()=>openBaseline($('hardwareLibrary').value));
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
  $('saveHint').textContent='已保存「'+data.profile.name+'」。点击「用于方案与 YAML」，再点「按规格生成」。';
  await refreshHardware();
 }catch(e){
  if($('baseEditor').open)$('baseError').textContent=e.message;
  else alertBox(e.message);
 }finally{$('saveBase').disabled=false;}
};

let acceptToken=null,acceptSeq=0,acceptDevices=[],sourcesSeq=0;
function resetAccept(){
 acceptSeq++;acceptToken=null;
 $('acceptPreview').hidden=true;$('acceptOK').checked=false;$('acceptStart').disabled=true;
 $('delivered').replaceChildren();
}
function acceptOptions(){
 resetAccept();
 const merge=$('act').value==='merge',noPlan=!$('acceptSuite').value;
 $('runList').hidden=$('act').value==='test';
 $('acceptCards').disabled=noPlan||Dual.active();
 $('makeReport').textContent=merge?'生成验收报告':'预览验收命令';
 $('acceptHint').textContent=noPlan?'合并所有成功指标。选择目标方案可按设备和档位筛选。':
  '不勾选沿用选卡时，按方案中的设备号执行。当前方案请先在工作台应用编辑。';
}
async function loadAcceptance(){
 const seq=++sourcesSeq;
 const old=$('acceptSuite').value,profile=$('acceptProfile').options.length?$('acceptProfile').value:$('profile').value;
 list('acceptSuite',[['','仅历史 · 全部指标'],['current','工作台当前 YAML / 已导入方案'],...Object.entries(settings.templates).map(([k,v])=>[k,v.match(/^name: *(.*)/m)?.[1]||k])]);
 $('acceptSuite').value=old;
 list('acceptProfile',[['','保留方案自带验收线'],...Array.from($('profile').options).slice(1).map(o=>o.value)]);
 $('acceptProfile').value=profile;
 $('acceptIds').textContent=localWorkIds().join(', ')||'未选择本机卡组';
 if(Dual.active())$('acceptCards').checked=false;
 acceptOptions();
 await refreshLibrary({},$('library').options.length?$('library').value:undefined);
 const rows=await api('sources');
 if(seq!==sourcesSeq)return;
 const chosen=new Set(Array.from(document.querySelectorAll('#sourceList input:checked'),x=>x.value));
 $('sourceList').replaceChildren(...rows.map(r=>{
  const line=document.createElement('label'),box=document.createElement('input');
  line.className='check';box.type='checkbox';box.value=r.path;box.checked=chosen.has(r.path);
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
  body.selection=localWorkIds();
  if(!body.selection.length)throw Error('请在工作台选卡');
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
  const plan=result.plan;acceptDevices=plan.devices;plan.issues.push(...(plan.toolIssues||[]));
  if(plan.devices.some(id=>!available.includes(id))&&!plan.issues.length)plan.issues.push('目标卡未显示为空闲，请刷新工作台后重试。');
  $('acceptCommands').textContent=plan.total+' 个正式计划 · 使用设备 '+plan.devices.join(',')+'\n'+plan.commands;
  $('acceptIssues').textContent=plan.issues.join(' / ');
  $('acceptOK').disabled=!!plan.issues.length;
  $('acceptPreview').hidden=false;acceptToken=plan.ticket;
 }finally{$('makeReport').disabled=false;}
});
$('acceptOK').onchange=()=>{$('acceptStart').disabled=!acceptToken||!$('acceptOK').checked||job.active;};
$('acceptStart').onclick=run(async()=>{
 const ticket=acceptToken;resetAccept();
 await launch(ticket);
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
