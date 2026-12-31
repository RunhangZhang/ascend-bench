'use strict';
// Dual sites use the same form, preview ticket and launch gate as local tests.
// Only placement and inventory live here. An OS-local id is never a global id.
window.Dual=(()=>{
 const nodes=['os1','os2'];
 const request=(action,extra={})=>api('site',{action,...extra});
 const active=()=>Boolean(settings?.dual&&!yamlMode);
 const collective=()=>active()&&!sceneMode&&$('kind').value==='hccl';
 const joint=()=>collective()&&ranks===32;
 const target=()=>joint()?'joint':$('osTarget').value;
 const sides=()=>nodes.includes(target())?[target()]:nodes;
 const paired=()=>active()&&!sceneMode&&$('kind').value==='h2d'&&transfer;
 const elem=(name,text,cls)=>{
  const el=document.createElement(name);
  el.textContent=text;
  if(cls)el.className=cls;
  return el;
 };
 const compact=ids=>ids.length>3&&ids.every((d,i)=>+d===+ids[0]+i)?
  ids[0]+'–'+ids[ids.length-1]:ids.join(', ');
 const mask=ids=>ids.length===16?'all':ids.join(',');
 let site,data,refreshing,manual=null,quantity=16,ranks=16,transfer=false;
 function count(){
  if(collective())return ranks;
  if(manual&&sides().every(n=>manual[n]?.length))return Math.max(...sides().map(n=>manual[n].length));
  return quantity;
 }
 function info(n){
  const node=data?.nodes[n];
  return site?.config?.[n+'_ip']||node?.host||'';
 }
 function capabilities(){
  if(!data)return settings.capabilities;
  // An automatic request can use either eligible host. The planner checks
  // the actual tool and edition on each selected OS before issuing a ticket.
  const visible=sides().map(n=>data.nodes[n]).filter(x=>!x.error);
  const candidates=visible.filter(x=>x.available);
  const envs=(candidates.length?candidates:visible).map(x=>x.environment);
  if(!envs.length)return settings.capabilities;
  const standard=envs.some(e=>e['ascend-dmi']);
  const ub=envs.some(e=>e['ascend-dmi-ub']);
  const mixed=envs.some(e=>e['DMI 模式']==='commercial')&&ub;
  return {standard,ub,mixed,edition:!ub&&standard?'commercial':'enhanced'};
 }
 function closeManual(){
  manual=null;
  fold('dualManualToggle','dualManual',false,'手动选卡 ›');
 }
 function changeKind(combined=false){
  closeManual();transfer=combined;ranks=16;
  if(!sceneMode&&$('kind').value==='p2p')quantity=2;
  if(!supports(quantity))quantity=minimumCards();
 }
 function choose(n){
  if(collective()){
   if(![2,4,8,16,32].includes(n))return;
   ranks=n;
  }else{
   if(!supports(n)||n>16)return;
   quantity=n;
  }
  closeManual();invalidate();
 }
 function reset(){
  $('osTarget').value='auto';
  quantity=initialCount();changeKind();
 }
 function initialCount(){
  // Only the first render recommends a size. Never shrink a requested run.
  const free=nodes.map(n=>data?.nodes[n].cards.filter(c=>c.allowed&&c.idle).map(c=>Number(c.id))||[]);
  return [16,8,4,2,1].find(size=>free.some(ids=>size===8?
   [0,8].some(k=>ids.filter(id=>id>=k&&id<k+8).length===8):ids.length>=size))||16;
 }
 function select(n,id){
  if(joint()||!sides().includes(n))return;
  const pin=target()==='auto';
  if(pin)$('osTarget').value=n;
  manual??={};
  const ids=manual[n]||[];
  manual[n]=ids.includes(id)?ids.filter(d=>d!==id):[...ids,id];
  if(collective())manual[n].sort((a,b)=>a-b);
  if(pin)scopeChanged();else invalidate();
 }
 function drawCards(id,editable){
  const container=$(id);
  container.replaceChildren();
  if(!data)return;
  for(const n of editable?sides():nodes){
   const node=data.nodes[n],env=node.environment||{};
   const box=elem('div','','du-node'),head=elem('div','','row');
   const chipList=elem('div','','du-chips');
   const title=n.toUpperCase()+' · '+(node.host||info(n)||'未连接');
   head.append(elem('b',title),elem('small',node.error?'状态未知':
    node.available+' / 16 可选'+(editable?'':' · CANN '+(env['CANN 版本']||'未知')+' · '+
     ({enhanced:'增强版',commercial:'商用版'}[env['DMI 模式']]||'DMI 待检查'))));
   box.append(head);
   for(const card of node.cards){
    const on=Boolean(editable&&manual?.[n]?.includes(card.id));
    const ok=card.allowed&&card.idle&&!node.error;
    const busy=card.state.includes('占用');
    const state=ok?'空闲':busy?'占用':!card.allowed?'未授权':card.state;
    const chip=elem(editable?'button':'span',card.id,'du-chip '+(ok?'idle':busy?'busy':''));
    chip.title=n.toUpperCase()+' · '+card.id+'　'+state;
    chip.setAttribute('aria-label',chip.title);
    if(editable){
     chip.dataset.card=n+'-'+card.id;
     chip.setAttribute('aria-pressed',String(on));
     chip.disabled=(!ok&&!on)||submitting;
     chip.onclick=()=>select(n,card.id);
    }
    chipList.append(chip);
   }
   box.append(chipList);
   if(node.error)box.append(elem('p',node.error,'warn'));
   container.append(box);
  }
 }
 function setupForm(show){
  $('siteForm').hidden=!show;
  $('siteBody').hidden=show;
  $('siteEdit').hidden=$('siteRefresh').hidden=show;
  $('siteCancel').hidden=!site.config;
  if(!show)return;
  const c=site.config||{};
  $('siteName').value=c.name||'双 OS 服务器';$('siteNic').value=c.nic||'enp';
  $('siteEndpoint').textContent=site.ssh?'OS1 · 当前主机　 /　 OS2 · '+site.ssh+'　 /　 '+site.directory:
   '先使用 web --dual --os2-ssh 主机别名 --os2-dir 安装目录 启动，或使用已注册的 --site 文件。';
  $('siteSave').disabled=!site.ssh||job.active;
  $('siteAccess').textContent='本次服务上限　OS1 '+(compact(site.ceilings.os1)||'只读')+'　/　OS2 '+
   (compact(site.ceilings.os2)||'只读')+'。卡号栏显示站点配置，未修改的范围会保留。填写 all 或逗号分隔的卡号，留空只读。';
  for(const [i,k] of nodes.entries()){
   $('siteAllow'+(i+1)).value=mask(site.saved_masks[k]||site.ceilings[k]);
   $('siteIP'+(i+1)).value=c[k+'_ip']||'';
  }
 }
 function consistency(detailed){
  const checks=data.checks;
  const diffs=checks.filter(c=>['有差异','缺项','发现 DOWN'].includes(c.status)).map(c=>c.label);
  const unknown=checks.filter(c=>c.status==='未确认').length;
  $('dualTable').replaceChildren(...checks.map(c=>{
   const row=elem('tr','');
   for(const key of ['label','os1','os2','status'])row.append(elem('td',c[key],key==='status'&&c.status!=='一致'?'warn':''));
   return row;
  }));
  const offline=nodes.some(n=>data.nodes[n].error);
  $('dualVerdict').textContent=offline?'有节点状态未知，暂时不能完成对照':(diffs.length?'需核对 · '+diffs.join('、'):'已识别项一致')+'　·　'+unknown+' 项未确认';
  if(detailed)$('dualDetails').open=true;
 }
 function inventory(){
  $('siteTitle').textContent=site?.config?.name||'双 OS 资源';
  $('siteSummary').textContent=site?.config?'正在读取资源…':'首次使用，请确认站点与两侧授权范围';
  if(!data){
   $('fleet').textContent='双 OS';
   $('health').textContent=site?.config?'状态未知':'待注册';
   $('health').classList.add('attention');
   return;
  }
  const status=nodes.map(n=>data.nodes[n].error?'离线或异常':data.nodes[n].available+'/16 可选');
  const offline=nodes.some(n=>data.nodes[n].error);
  const readonly=nodes.every(n=>!site.config['allow_'+n].length);
  $('siteSummary').textContent='OS1 '+(info('os1')||'本机')+' · OS2 '+(info('os2')||site.ssh)+' · 更新于 '+data.updated;
  $('fleet').textContent='OS1 '+status[0]+'　OS2 '+status[1];
  $('health').textContent=offline?'连接异常':readonly?'只读预览':'设备与环境';
  $('health').classList.toggle('attention',offline||readonly);
  drawCards('nodeCards',false);
 }
 // Keep detailed diagnostic rows when a lightweight refresh has the same facts.
 function changed(previous,latest,n){
  const a=previous?.nodes[n],b=latest.nodes[n];
  return !a||['identity','host_id','host','cards','error'].some(k=>JSON.stringify(a[k])!==JSON.stringify(b[k]))||
   Object.entries(b.environment||{}).some(([k,v])=>a.environment?.[k]!==v);
 }
 async function refresh(detailed=false){
  if(!site?.config)return;
  if(refreshing){
   await refreshing;
   if(!detailed)return;
  }
  $('siteRefresh').disabled=$('dualDoctor').disabled=true;
  refreshing=request(detailed?'doctor':'status');
  try{
   const latest=await refreshing;
   const changes=nodes.filter(n=>changed(data,latest,n));
   data=latest;inventory();
   if(changes.length||detailed)consistency(detailed);
   if(active()&&started&&screen==='home'&&!submitting){
    if(changes.some(n=>sides().includes(n)))scopeChanged();
    else if(!$('dualManual').hidden)drawCards('manualCards',true);
   }
  }catch(e){
   data=null;inventory();
   $('siteSummary').textContent=e.message;
   $('nodeCards').replaceChildren();$('dualTable').replaceChildren();
   $('dualVerdict').textContent='检查未完成';
   if(active()&&screen==='home')invalidate();
   throw e;
  }finally{
   refreshing=null;
   $('siteRefresh').disabled=$('dualDoctor').disabled=false;
  }
 }
 function bind(){
  $('siteForm').onsubmit=run(async e=>{
   e.preventDefault();
   const config={name:$('siteName').value.trim(),nic:$('siteNic').value.trim()};
   for(const [i,k] of nodes.entries()){
    const value=$('siteAllow'+(i+1)).value.replace(/\s/g,'');
    if(!site.config||value!==mask(site.saved_masks[k]))config['allow_'+k]=value;
    const ip=$('siteIP'+(i+1)).value.trim();
    if(ip)config[k+'_ip']=ip;
   }
   $('siteSave').disabled=true;
   try{
    site=await request('register',{config,replace:!!site.config});
    data=null;setupForm(false);await refresh();
    reset();switchMode(false);await tab('home');
   }finally{$('siteSave').disabled=!site.ssh||job.active;}
  });
  $('siteEdit').onclick=()=>setupForm(true);
  $('siteCancel').onclick=()=>setupForm(false);
  $('siteRefresh').onclick=run(()=>refresh());
  $('dualDoctor').onclick=run(()=>refresh(true));
  $('osTarget').onchange=()=>{closeManual();scopeChanged();};
  $('dualManualToggle').onclick=()=>{
   const open=$('dualManual').hidden;
   fold('dualManualToggle','dualManual',open,open?'收起选卡 ‹':'手动选卡 ›');
   if(open)drawCards('manualCards',true);
  };
  $('dualReset').onclick=()=>{manual=null;invalidate();};
  for(const b of document.querySelectorAll('[data-ranks]'))b.onclick=()=>choose(+b.dataset.ranks);
  $('smallGroup').onclick=()=>choose(2);
  for(const b of $('hcclModes').children)b.onclick=()=>{
   $('metric').value=b.dataset.mode;explain();
  };
  $('transfer').onclick=()=>{
   $('kind').value='h2d';changeKind(true);configure();
  };
  $('dualYaml').onclick=run(async()=>{
   if(!currentPlan||!active())return;
   const draft=$('yaml').value;
   if(draft&&draft!==settings.templates[$('template').value]&&draft!==currentPlan.yaml&&
      !confirm('用本次测试计划替换 YAML 编辑器中的内容？'))return;
   await editYaml(currentPlan.yaml);
  });
 }
 async function init(){
  $('sitePanel').hidden=!settings.dual;
  $('machine').hidden=!!settings.dual;
  $('transfer').hidden=!settings.dual;
  if(!settings.dual)return;
  bind();
  site=await request('show');data=null;
  inventory();setupForm(!site.config);
  if(site.config)await refresh();
  reset();
 }
 function tick(){
  if(!site?.config||screen==='hardware'&&!$('siteForm').hidden||refreshing||submitting||document.hidden||!$('gate').hidden)return;
  if(screen==='hardware'||screen==='home'&&active())refresh().catch(err=>alertBox(err.message));
 }
 function scopeChanged(){
  showEdition();
  if(sceneMode||collective())return invalidate();
  const metric=$('metric').value;
  applyCapabilities();explain(metric!==$('metric').value);
 }
 // These controls describe a request. Only the server's plan names the OS and cards
 // actually selected; never infer an allocation from a local device number.
 function layout(){
  const on=active(),hccl=collective(),whole=joint();
  $('placement').hidden=!on;
  $('localSelection').hidden=on;
  $('dualYaml').hidden=!on||sceneMode;
  $('hcclScale').hidden=$('collectiveMode').hidden=!hccl;
  $('countTitle').textContent=hccl?'通信规模':on&&target()==='both'?'每侧用几张卡':'用几张卡';
  $('quantities').hidden=hccl&&ranks>=16;
  $('executionBox').hidden=$('capBox').hidden=hccl;
  $('editionBar').hidden=yamlMode||hccl;
  const editionParent=on&&!sceneMode?$('advanced'):$('workGrid').querySelector('.sheet');
  if($('editionBar').parentNode!==editionParent)editionParent.prepend($('editionBar'));
  $('metricBox').hidden=paired();
  for(const btn of $('quantities').children){
   const n=parseInt(btn.textContent);
   btn.hidden=on&&(!supports(n)||hccl&&n===16);
  }
  if(!on)return;
  $('freeCount').textContent=whole?'两侧各 16 卡':target()==='both'?'按 OS1、OS2 顺序分测':manual?'手动选卡':'';
  $('osTarget').hidden=whole;
  $('targetLabel').textContent=whole?'整机资源':'执行设备';
  $('dualManualToggle').hidden=hccl&&ranks>=16||!data;
  $('dualGuide').textContent=!sceneMode&&$('kind').value==='p2p'?'按源卡、目的卡顺序点击同一侧两张卡。':
   target()==='both'?'每侧分别选卡。两份报告独立统计。':'点击空闲卡以固定 OS 和卡号。';
  if(!$('dualManual').hidden)drawCards('manualCards',true);
  for(const btn of $('quantities').children){
   const n=parseInt(btn.textContent);
   btn.disabled=btn.hidden;mark(btn,n===count()&&!manual);
  }
  for(const b of document.querySelectorAll('[data-ranks]')){
   mark(b,+b.dataset.ranks===ranks);
   if(+b.dataset.ranks===16)b.textContent=target()==='both'?'每侧 · 16 卡':'单 OS · 16 卡';
  }
  mark($('smallGroup'),ranks<16);
  $('smallGroup').textContent=ranks<16?'小卡组':'小卡组 ›';
  $('smallGroup').setAttribute('aria-expanded',String(ranks<16));
  $('collectiveOp').textContent=[$('op').value,$('dtype').value,$('size').value].join(' · ');
  for(const b of $('hcclModes').children)mark(b,b.dataset.mode===$('metric').value);
  mark($('transfer'),paired());
 }
 function allocation(plan,failed=false){
  const out=$('dualAlloc');
  out.replaceChildren();
  if(!active())return;
  const groups=plan?.distribution||manual;
  out.classList.toggle('unmatched',failed);
  if(!groups&&!joint()){
   out.textContent=failed?'未匹配到可执行的卡组':target()==='auto'?'正在匹配同一 OS 内的空闲卡…':'正在匹配指定设备…';
   return;
  }
  for(const n of nodes){
   const ids=groups?.[n];
   if(!ids&&!joint()&&!(manual&&sides().includes(n)))continue;
   const row=elem('div','','du-alloc');
   const label=n.toUpperCase()+(info(n)?' · '+info(n):'');
   const pair=!sceneMode&&$('kind').value==='p2p';
   const shown=manual?.[n]||ids;
   row.append(elem('b',label),elem('span',shown?.length?
    (pair?shown.join(' → '):compact(shown)+' 号卡'):joint()?'0–15 号卡'+(failed?'':' · 待检查'):'待选卡'));
   out.append(row);
  }
 }
 function present(plan){
  const distribution=plan.distribution;
  if(!distribution)return;
  const side=Object.keys(distribution)[0];
  const both=plan.mode==='both',whole=plan.mode==='joint';
  const report=both?'两份独立报告':whole?'一份整机报告':side==='os2'?'结果回传 OS1':'本机报告';
  const where=both?'OS1 → OS2 分测':whole?'OS1 + OS2 联合':side.toUpperCase();
  if(active()){
   allocation(plan);
   if(both&&!sceneMode){
    const counts=nodes.map(n=>distribution[n].length);
    const prefix=counts[0]===counts[1]?'每侧 '+counts[0]+' 卡':counts.join(' / ')+' 卡';
    $('planTitle').textContent=prefix+' · '+$('planTitle').textContent.split(' · ').slice(1).join(' · ');
    if($('kind').value==='matrix')$('planDescription').textContent=counts.map((n,i)=>
     nodes[i].toUpperCase()+' '+n*(n-1)+' 条有向链路').join(' · ')+'，分别生成矩阵。';
   }
  }
  $('planTarget').hidden=false;
  $('planTarget').textContent=where+' · '+report;
  if(both&&plan.commands.startsWith('两侧环境有差异'))$('planTarget').textContent+='\n'+plan.commands.split('\n')[0];
  if(yamlMode)$('planDescription').textContent=Object.entries(distribution).map(([k,v])=>k.toUpperCase()+' · '+compact(v)+' 号卡').join(' / ');
  else if(!sceneMode){
   const editions=Object.entries(plan.parts).map(([n,p])=>[n,p.recipe.tests[0].edition]);
   if(!collective()&&editions.some(([,e])=>e==='commercial')){
    const modes=editions.map(([n,e])=>n.toUpperCase()+' '+(e==='commercial'?'商用串行':$('dispatch').textContent));
    $('dispatch').textContent=modes.join(' / ');
   }
  }
  $('consent').textContent='我已获准使用'+(whole?'两侧全部 32 张卡':both?'两侧所选卡组':' '+side.toUpperCase()+' 的 '+distribution[side].length+' 张卡');
 }
 function recipe(task){
  if(!site?.config)throw Error('请先到「设备与环境」注册站点。');
  if(!data)throw Error('设备状态未知，请重新检查。');
  const denied=sides().filter(n=>!site.config['allow_'+n].length);
  if(denied.length&&(target()!=='auto'||denied.length===nodes.length)){
   const flags=denied.map(n=>n==='os1'?'--allow-devices':'--allow-os2-devices');
   throw Error(denied.join('、').toUpperCase()+' 为只读，请检查站点授权及启动参数 '+flags.join('、')+'。');
  }
  const placement={os:target()};
  if(manual){
   const missing=sides().filter(n=>!manual[n]?.length);
   if(missing.length)throw Error('请为 '+missing.join('、').toUpperCase()+' 选择卡号，或恢复自动选卡。');
   placement.devices=manual;
  }
  if(sceneMode){
   const opts={edition:$('edition').value};
   if(!manual)Object.assign(opts,{devices:'auto',count:quantity});
   return JSON.stringify({placement,scenario:scene.id,settings:opts});
  }
  if(task.type==='hccl'){
   task.ranks=ranks;
   task.execution='auto';
   if(ranks<16&&!manual)task.devices='auto';
   if(joint()&&(!site.peer||site.peer!==site.config.os2_ip))
    throw Error('整机 32 卡需要配置两侧 IP，并用 --peer 授权 OS2 地址。');
  }else if(!manual){
   if(task.type==='p2p')task.pair='auto';
   else Object.assign(task,{devices:'auto',count:quantity});
  }
  const tests=paired()?[task,{...task,type:'d2h'}]:[task];
  const name=paired()?'H2D + D2H':types[task.type];
  return JSON.stringify({name,placement,tests});
 }
 return {init,active,collective,joint,paired,count,choose,changeKind,reset,layout,allocation,
  capabilities,present,recipe,refresh,tick,registered:()=>!!site?.config};
})();
