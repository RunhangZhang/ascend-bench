'use strict';
// No SSH addresses, commands or credentials come from a test recipe.
window.Dual=(()=>{
 let site, data, mode='auto', manual={}, seq=0, pending=null, current=null, submitting=false, timer, refreshing=false, lastKind='h2d';
 const nodes=['os1','os2'];
 const names={auto:'智能单侧',os1:'OS1',os2:'OS2',both:'两侧分测',joint:'32P 联合'};
 const request=(action,extra={})=>api('site',{action,...extra});
 const elem=(name,text,cls)=>{
  const el=document.createElement(name);
  if(text!=null)el.textContent=text;
  if(cls)el.className=cls;
  return el;
 };
 const compact=ids=>ids.length===16?'0–15':ids.join(', ');
 const ceiling=ids=>ids.length===16?'all':ids.join(',');
 function enable(){
  $('dualConsent').disabled=!current||job.active||submitting;
  $('dualStart').disabled=$('dualConsent').disabled||!$('dualConsent').checked;
 }
 function clear(){
  seq++;clearTimeout(pending);current=null;
  $('dualConsent').checked=false;enable();
  $('dualAlloc').replaceChildren();$('dualTitle').textContent='正在匹配…';
  $('dualDescription').textContent=$('dualIssue').textContent=$('dualCommand').textContent='';
  $('dualCommands').hidden=true;$('dualYaml').disabled=true;
 }
 function leave(){
  clearInterval(timer);clear();
 }
 function configure(show){
  $('siteForm').hidden=!show;
  $('siteBody').hidden=show;
  $('siteEdit').hidden=show;
  $('siteCancel').hidden=!site.config;
  $('siteRefresh').hidden=show;
  if(!show)return;
  const c=site.config||{};
  $('siteName').value=c.name||'双 OS 服务器';$('siteNic').value=c.nic||'enp';
  $('siteEndpoint').textContent=site.ssh?'OS1 · 当前主机　 /　 OS2 · '+site.ssh+'　 /　 '+site.directory:
   '先使用 web --dual --os2-ssh 主机别名 --os2-dir 安装目录 启动，或导入已注册的 --site 文件。';
  $('siteSave').disabled=!site.ssh||job.active;
  $('siteAccess').textContent='授权上限　OS1 '+(compact(site.ceilings.os1)||'只读')+'　/　OS2 '+(compact(site.ceilings.os2)||'只读')+'。可填 all 或逗号分隔的卡号。';
  for(const [i,k] of nodes.entries()){
   $('siteAllow'+(i+1)).value=ceiling(c['allow_'+k]||site.ceilings[k]);
   $('siteIP'+(i+1)).value=c[k+'_ip']||'';
  }
 }
 function setup(){
  $('siteForm').onsubmit=run(async e=>{
   e.preventDefault();
   const config={name:$('siteName').value.trim(),nic:$('siteNic').value.trim()};
   for(const [i,k] of nodes.entries()){
    config['allow_'+k]=$('siteAllow'+(i+1)).value.replace(/\s/g,'');
    const ip=$('siteIP'+(i+1)).value.trim();
    if(ip)config[k+'_ip']=ip;
   }
   $('siteSave').disabled=true;
   try{
    await request('register',{config,replace:!!site.config});
    manual={};await open();
   }finally{$('siteSave').disabled=false;}
  });
  $('siteEdit').onclick=()=>{leave();configure(true);};
  $('siteCancel').onclick=run(open);
  $('siteRefresh').onclick=run(()=>refresh(false));
  $('dualDoctor').onclick=run(()=>refresh(true));
  $('dualPreview').onclick=run(()=>refresh(false));
  $('dualReset').onclick=()=>{manual={};schedule();};
  for(const b of $('dualModes').children)b.onclick=()=>{
   if(mode==='joint')$('dualKind').value=lastKind;
   mode=b.dataset.os;
   if(mode==='joint'){lastKind=$('dualKind').value;$('dualKind').value='hccl';}
   manual={};schedule();
  };
  for(const k of ['dualKind','dualSamples','dualMode','dualCount'])$(k).onchange=()=>{
   if(k==='dualKind'||k==='dualCount')manual={};
   schedule();
  };
  $('dualConsent').onchange=enable;
  $('dualYaml').onclick=run(()=>editYaml(current.yaml));
  $('dualStart').onclick=run(async()=>{
   if($('dualStart').disabled||!current)return;
   const planned=current,serial=seq;
   submitting=true;enable();
   try{
    const {ticket,...fresh}=await api('preview',{yaml:planned.yaml});
    if(seq!==serial||screen!=='dual'||!$('dualConsent').checked||JSON.stringify(planned)!==JSON.stringify(fresh)){
     throw Error('目标卡组或环境发生变化，请核对新计划。');
    }
    await launch(ticket);
   }finally{
    submitting=false;
    if(screen==='dual'){schedule();enable();}
   }
  });
 }
 function draw(){
  const target=current?.distribution||manual;
  const cards=$('nodeCards');cards.replaceChildren();
  let available=0,errors=0;
  for(const n of nodes){
   const r=data.nodes[n],group=elem('div',null,'du-node'),head=elem('div',null,'row');
   const usable=r.cards.filter(c=>c.allowed&&c.idle);
   available+=usable.length;
   if(r.error)errors++;
   const env=r.environment||{};
   head.append(elem('b',n.toUpperCase()+' · '+(r.host||'未连接')),
    elem('small',r.error?'状态未知':usable.length+' / 16 可选　·　'+(env['CANN 版本']?'CANN '+env['CANN 版本']:'CANN 待核实')
      +'　·　'+({enhanced:'增强版',commercial:'商用版'}[env['DMI 模式']]||'未找到 DMI')));
   group.append(head);
   const chips=elem('div',null,'du-chips');
   for(const c of r.cards){
    const on=target[n]?.includes(c.id),ok=c.allowed&&c.idle;
    const state=ok?'空闲':c.state.includes('占用')?'占用':!c.allowed?'未授权':c.state;
    const b=elem('button',c.id,'du-chip '+(ok?'idle':state==='占用'?'busy':''));
    b.title=n.toUpperCase()+' · '+c.id+'　'+state;
    b.setAttribute('aria-label',b.title);b.setAttribute('aria-pressed',String(!!on));
    b.dataset.card=n+'-'+c.id;
    b.disabled=!ok||mode==='joint'||(nodes.includes(mode)&&mode!==n)||submitting;
    b.onclick=()=>{
     if(mode==='auto')mode=n;
     const ids=manual[n]||[];
     manual[n]=ids.includes(c.id)?ids.filter(x=>x!==c.id):[...ids,c.id];
     if(!manual[n].length)delete manual[n];
     schedule();
    };
    chips.append(b);
   }
   group.append(chips);
   if(r.error)group.append(elem('p',r.error,'warn'));
   if(manual[n])group.append(elem('small','手动选择 · '+compact(manual[n])));
   cards.append(group);
  }
  $('siteSummary').textContent=(errors?'已确认可选 '+available+' 卡 · '+errors+' 侧状态未知':available+' / 32 卡可选')+'　·　更新于 '+data.updated;
 }
 function consistency(detailed){
  const checks=data.checks;
  const diffs=checks.filter(c=>['有差异','缺项','发现 DOWN'].includes(c.status)).map(c=>c.label);
  const unknown=checks.filter(c=>c.status==='未确认').length;
  $('dualTable').replaceChildren(...checks.map(c=>{
   const row=elem('tr');
   for(const key of ['label','os1','os2','status'])row.append(elem('td',c[key],key==='status'&&c.status!=='一致'?'warn':''));
   return row;
  }));
  const offline=nodes.some(n=>data.nodes[n].error);
  $('dualVerdict').textContent=offline?'有节点状态未知，暂时不能完成对照':(diffs.length?'需核对 · '+diffs.join('、'):'已识别项一致')+'　·　'+unknown+' 项未确认';
  if(detailed)$('dualDetails').open=true;
 }
 function recipe(){
  const n=Number($('dualCount').value), kind=$('dualKind').value;
  const [warmup,repeat]=$('dualSamples').value.split(',').map(Number);
  const selected=Object.keys(manual).length>0;
  const placement={os:mode};
  const settings={warmup,repeat};
  if(selected){
   if(mode==='both'&&nodes.some(k=>!manual[k]?.length))throw Error('两侧分测需要分别选卡，或恢复自动选卡。');
   placement.devices=manual;
  }
  const cfg={placement,settings};
  const options={devices:'auto',count:n};
  if(kind==='hccl'){
   const ranks=mode==='joint'?32:n;
   if(ranks===16&&selected)throw Error('本地 16P 使用整侧卡组，请恢复自动选卡。');
   cfg.tests=[{type:'hccl',op:'all_reduce',mode:$('dualMode').value.split(','),size:'4KB',ranks,
               ...(ranks<16?{devices:'auto'}:{})}];
  }else if(kind==='p2p'){
   cfg.tests=[{type:'p2p',backend:'urma',metric:'bw',pair:'auto',size:'32MB'}];
  }else{
   if(!selected)Object.assign(settings,options);
   if(['fabric','health','basic','concurrency'].includes(kind))cfg.scenario=kind;
   else if(kind==='flops')cfg.tests=[{type:'flops',precision:'fp16'}];
   else cfg.tests=(kind==='transfer'?['h2d','d2h']:[kind]).map(type=>({type,backend:'acl',metric:'bw'}));
  }
  return JSON.stringify(cfg);
 }
 function schedule(){
  clear();
  if(!data||screen!=='dual')return;
  for(const b of $('dualModes').children)mark(b,b.dataset.os===mode);
  const kind=$('dualKind').value,hccl=kind==='hccl',joint=mode==='joint';
  const count=$('dualCount'),fixed=Object.keys(manual).length>0;
  $('dualKind').disabled=joint;
  $('dualKind').querySelector('[value="hccl"]').textContent=joint?'跨 OS AllReduce · 4 KiB':'本地 AllReduce · 4 KiB';
  $('dualModeLabel').hidden=!hccl;
  $('dualCountLabel').hidden=joint||kind==='p2p'||(fixed&&!hccl);
  count.options[0].disabled=hccl||['basic','fabric','concurrency'].includes(kind);
  if(count.options[0].disabled&&count.value==='1')count.value='2';
  $('dualReset').hidden=!fixed;$('dualGuide').textContent=joint?'两侧各 16 卡，整机统一检查':'点击空闲卡可切换为手动选择';
  $('dualHint').textContent=joint?'仅由 OS1 发起，需授权对端地址并通过双侧环境检查。':
    mode==='both'?'按 OS1、OS2 顺序执行，两侧保留独立报告。':
    kind==='p2p'?'手动选择时按源卡、目的卡依次点击。':'8 卡自动选择完整半组，16 卡必须在同一 OS。';
  draw();
  const serial=seq;
  pending=setTimeout(async()=>{
   try{
    const yaml=recipe(),plan=await api('plan',{yaml});
    if(seq!==serial||screen!=='dual')return;
    current=plan;
    $('dualTitle').textContent=names[mode]+' · '+plan.devices.length+' 卡';
    for(const [node,ids] of Object.entries(plan.distribution)){
     const line=elem('div',null,'du-alloc');
     line.append(elem('span',node.toUpperCase()),elem('b',compact(ids)));$('dualAlloc').append(line);
    }
    $('dualDescription').textContent=plan.tasks+' 项测试 · '+plan.total+' 个正式计划 · '+(mode==='both'?'两份独立结果':mode==='joint'?'一份联合结果':plan.distribution.os2?'回传 OS2 结果':'一份本地结果');
    $('dualCommand').textContent=plan.commands;
    $('dualCommands').hidden=false;$('dualYaml').disabled=false;
    if(plan.commands.startsWith('两侧环境有差异'))$('dualIssue').textContent=plan.commands.split('\n')[0];
    enable();draw();
   }catch(e){
    if(seq!==serial)return;
    $('dualTitle').textContent='暂不可执行';$('dualIssue').textContent=e.message;
   }
  },200);
 }
 function changedSince(previous,latest){
  // A detailed diagnostic contains additional keys. Keep it until a shared field changes.
  return nodes.some(n=>{
   const before=previous?.nodes[n],after=latest.nodes[n];
   if(!before)return true;
   for(const key of ['identity','host_id','host','cards','error']){
    if(JSON.stringify(before[key])!==JSON.stringify(after[key]))return true;
   }
   return Object.entries(after.environment||{}).some(([k,v])=>before.environment?.[k]!==v);
  });
 }
 async function refresh(detailed){
  clear();const serial=seq;
  $('siteRefresh').disabled=$('dualDoctor').disabled=true;
  try{
   const latest=await request(detailed?'doctor':'status');
   if(seq!==serial||screen!=='dual')return;
   data=latest;consistency(detailed);schedule();
  }finally{
   $('siteRefresh').disabled=$('dualDoctor').disabled=false;
  }
 }
 async function open(){
  setup();leave();data=null;
  const serial=seq;
  const fresh=await request('show');
  if(screen!=='dual'||seq!==serial)return;
  site=fresh;
  $('siteTitle').textContent=site.config?.name||'双 OS 工作台';
  $('siteSummary').textContent=site.config?'正在读取资源…':'首次使用，请确认站点与两侧授权范围';
  configure(!site.config);
  if(site.config)await refresh(false);
  if(screen!=='dual'||!$('siteForm').hidden)return;
  clearInterval(timer);
  timer=setInterval(async()=>{
   if(document.hidden||screen!=='dual'||!site.config||!$('siteForm').hidden||$('siteRefresh').disabled||submitting||refreshing)return;
   const serial=seq;
   refreshing=true;
   try{
    const latest=await request('status');
    if(serial!==seq||screen!=='dual')return;
    const changed=changedSince(data,latest);
    data=latest;draw();
    if(changed)consistency(false);
    if(changed||!current)schedule();
    enable();
   }catch(err){
    if(serial===seq){clear();$('dualIssue').textContent=err.message;}
   }finally{refreshing=false;}
  },15000);
 }
 return {open,leave};
})();
