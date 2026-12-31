'use strict';

// The server owns projects, history matching and plans. The browser holds only
// the current view and unsaved edits. Coverage checks never dispatch a task.
window.Projects = (() => {
 const request=(action,opts={})=>api('projects',{action,...opts});
 const esc=value=>String(value??'').replace(/[&<>"]/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[ch]));
 let current='',revision=0,recentRevision=0,project=null,report=null,draft=false,submitting=false;
 let lastScan=null;
 function remember(name){
  current=name;
  try{sessionStorage.setItem('ascend-bench.project',name);}catch{}
 }
 function pick(items){
  if(!current)try{current=sessionStorage.getItem('ascend-bench.project');}catch{}
  return items.find(item=>item.name===current)||items[0];
 }
 async function recent(){
  const seq=++recentRevision;
  const item=pick((await request('list')).items);
  if(seq!==recentRevision)return;
  const scan=item&&item.name===lastScan?.name&&item.updated===lastScan.updated?lastScan:null;
  const progress=scan?('上次核对 '+scan.covered+' / '+scan.total):item?(item.tasks+' 个测试任务'):'创建第一个项目';
  const state=draft?'草稿待保存':scan?(scan.missing?'缺 '+scan.missing+' 项':
    scan.rates.rate==null?'无可判定项':'达标率 '+scan.rates.rate+'%'):item?'已保存配置':'可复用历史';
  $('recentProject').innerHTML=`<div class="record">
   <div><span class="symbol" aria-hidden="true"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 4h4v4H3zM3 10h4v4H3zM3 16h4v4H3zM10 6h11M10 12h11M10 18h11"/></svg></span>
    <div><b>${esc(item?.name||'项目验收')}</b><small>${item?'项目验收 · '+item.devices.length+' 卡':'关联方案与历史数据'}</small></div></div>
   <div>${esc(progress)}</div>
   <div><span class="tag">${esc(state)}</span></div>
   <div class="actions"><button class="light">${item||draft?'继续验收':'新建项目'} →</button></div></div>`;
  $('recentProject').querySelector('button').onclick=run(async()=>{
   await tab('projects');
   if(!item&&!draft)await create();
  });
 }

 function shell(items){
  const area=$('projectArea');
  area.innerHTML=`<div class="pj-tools row">
   <select id="pjSelect" aria-label="切换项目"></select>
   <div class="line"><button class="link" id="pjRefresh">刷新数据</button><button class="light" id="pjEdit">项目设置</button><button class="light" id="pjNew">＋ 新建项目</button></div>
  </div><div id="pjMain" role="status">正在核对项目数据…</div>
  <div class="pj-extra line"><button class="link" id="pjManual">手动验收与模板管理</button></div>`;
  list('pjSelect',items.map(item=>item.name));
  $('pjSelect').value=current;
  $('pjSelect').onchange=run(()=>open($('pjSelect').value));
  $('pjRefresh').onclick=run(()=>open());
  $('pjEdit').disabled=true;
  $('pjNew').onclick=run(()=>create());
  $('pjManual').onclick=run(()=>tab('accept'));
  if(!items.length){
   area.querySelector('.pj-tools').hidden=true;
   $('pjMain').innerHTML=`<div class="panel pj-card pj-empty">
    <h1>创建第一个验收项目</h1><p>保存测试方案、设备组和报告模板。下次打开时自动核对历史数据，只补测缺失项。</p>
    <button id="pjFirst" class="primary">新建项目</button></div>`;
   $('pjFirst').onclick=run(()=>create());
  }
 }
 async function open(name,full=false){
  if(draft)return refreshEditor();
  const seq=++revision;
  project=report=null;
  const {items}=await request('list');
  if(seq!==revision)return;
  if(name)current=name;
  remember(pick(items)?.name||'');
  shell(items);
  if(!current)return;
  try{
   const data=await request('load',{name:current});
   if(seq!==revision)return;
   project=data.project;
   $('pjEdit').disabled=false;
   $('pjEdit').onclick=run(()=>edit(project));
   const result=await request('coverage',{name:current,full,updated:project.updated});
   if(seq!==revision)return;
   if(project.updated!==result.updated)throw Error('项目已发生变化，请刷新后重试。');
   if(!full){
    const {name,updated,covered,total,missing,rates}=result;
    lastScan={name,updated,covered,total,missing,rates};
   }
   report=result;
   dashboard(result,full);
  }catch(e){
   if(seq===revision)$('pjMain').textContent='无法核对数据，请检查项目配置。'+e.message;
  }
 }
 function sizeLabel(value){
  if(!/^\d+$/.test(value))return value;
  let n=Number(value),i=0;
  while(n&&n%1024===0&&i<3){n/=1024;i++;}
  return n+' '+['B','KB','MB','GB'][i];
 }
 function metricLabel(metric){
  const [kind,backend,op,item]=metric.split(' · ');
  if(!item)return metric;
  return [kind,backend!=='default'&&backend.toUpperCase(),kind==='HCCL'&&op,item].filter(Boolean).join(' ');
 }
 function failedValues(g){
  const num=value=>Number(value.toPrecision(6));
  const pct=Math.abs(g.deviation);
  const deviation=pct<.01?'不足 0.01':String(Number(pct.toFixed(2)));
  const lower=['ns','us'].includes(g.unit);
  return `<td>${num(g.mean)} / ${num(g.limit)}<small>${esc(g.unit)} · ${esc(g.source)}</small>
    <strong class="pj-bad">${lower?'超出上限':'低于下限'} ${deviation}%</strong></td>`;
 }
 function issues(rows,failed){
  const title=failed?'未达标':'缺失';
  $('pjGaps').innerHTML=`<div class="row pj-filter" ${rows.length<=8?'hidden':''}>
    <input id="pjFind" type="search" aria-label="筛选${title}项" placeholder="筛选${title}项 · 指标、设备或档位">
    <small id="pjMatch"></small></div>
   <div class="pj-scroll" tabindex="0" role="region" aria-label="${title}指标明细">
    <table class="${failed?'pj-failed':''}"><thead><tr><th>${title}指标</th><th>设备 / 卡组</th><th>档位</th><th>${failed?'实测均值 / 验收线':'采样进度'}</th></tr></thead>
    <tbody id="pjRows"></tbody></table>
    <button id="pjMore" class="link">显示更多</button>
   </div>`;
  const points=rows.map(g=>{
   const label=metricLabel(g.metric),size=sizeLabel(g.size);
   const group=g.group.replace(/^native:/,'原生 ').replace(/^parallel:/,'多进程 ');
   return {g,label,size,group,
    terms:[label,g.metric,g.device,group,size,g.size].join(' ').toLowerCase().replace(/\s+/g,'')};
  });
  const render=()=>{
   const q=$('pjFind').value.toLowerCase().replace(/\s+/g,'');
   const matched=q?points.filter(({g,terms,size})=>{
    if(/^\d+[kmg]?b$/.test(q))return size.toLowerCase().replace(' ','')===q;
    if(/^\d+$/.test(q))return g.device.split(',').includes(q)||String(g.size)===q;
    return terms.includes(q);
   }):points;
   $('pjMatch').textContent=matched.length+' / '+rows.length+' 项';
   $('pjRows').replaceChildren();
   $('pjRows').closest('.pj-scroll').scrollTop=0;
   let cursor=0;
   function more(){
    const chunk=matched.slice(cursor,cursor+100);
    $('pjRows').insertAdjacentHTML('beforeend',chunk.map(({g,label,size,group})=>
     `<tr><td>${esc(label)}</td><td>${esc(g.device)}${g.device===g.group?'':'<small>'+esc(group)+'</small>'}</td>
      <td>${esc(size)}</td>${failed?failedValues(g):'<td><span class="tag pj-warn">'+g.have+' / '+g.required+'</span></td>'}</tr>`).join(''));
    cursor+=chunk.length;
    $('pjMore').hidden=cursor===matched.length;
   }
   $('pjMore').onclick=more;
   more();
  };
  $('pjFind').oninput=render;
  render();
 }
 function dashboard(c,full){
  const {plan,missing,total,covered,sources,pending,rates}=c;
  const rated=rates.passed+rates.failed;
  const percent=value=>value==null?'—':value+'%';
  const used=sources.filter(r=>r.used).length;
  const partial=used>0;
  const label=full?'全部重测':!plan?'生成验收报告':partial?'补测缺失项':'开始验收';
  const title=plan?(partial?'补测 ':'执行 ')+pending+' 个任务':'生成 Excel 与 HTML';
  const grouped=c.gaps.some(g=>/^(native|parallel):/.test(g.group));
  const ladder=c.gaps.some(g=>g.metric.includes(' · acl · '));
  const message=full?'本次不合并历史，保留原始数据。':!plan?'复用已有样本，无需占用设备。':
   partial?'按原方案补足样本。'+(grouped?'为保持并发条件，将重新调度整个卡组。':'')+(ladder?'ACL 自动阶梯会重测整个档位序列。':''):
   '按项目固定的设备和采样计划执行，完成后生成验收报告。';
  $('pjMain').innerHTML=`<div class="dash">
   <div class="panel pj-card">
    <div class="row"><h2>${esc(project.tasks)} 个测试任务 · ${c.devices.length} 卡</h2><span class="tag">${full?'仅本轮数据':project.auto?'自动匹配历史':'指定历史来源'}</span></div>
    <div class="sub pj-info">${esc(project.profile||'沿用方案验收线')}　·　${esc(project.library||'标准验收报告')}</div>
    <div class="pj-rates" id="pjRates">
     <div><small>数据覆盖率</small><div class="pj-big">${percent(rates.coverage)}</div>
      <small>${covered} / ${total} 项已采齐</small>
      <progress aria-label="验收覆盖率" value="${covered}" max="${total||1}"></progress></div>
     <div class="${rates.failed?'pj-bad':''}"><small>验收达标率</small><div class="pj-big">${percent(rates.rate)}</div>
      <small>${rated?rates.passed+' / '+rated+' 项达标':'暂无可判定项'}</small>
      <progress aria-label="验收达标率" value="${rates.passed}" max="${rated||1}" ${rated?'':'hidden'}></progress></div>
    </div>
    <div class="pj-counts"><b>达标 ${rates.passed}</b>
     <b class="${rates.failed?'pj-bad':''}">未达标 ${rates.failed}</b>
     <span>无有效验收线 ${rates.unrated}</span><span>缺样 ${missing}</span></div>
    <p>达标率只统计样本采齐且有有效验收线的指标。${rates.failed&&missing?'补测缺失项仅补足样本。':''}</p>
    <div class="row pj-jumps">
     <div class="switch" ${rates.failed&&missing?'':'hidden'}>
      <button id="pjViewFailed">未达标 ${rates.failed}</button><button id="pjViewMissing">缺样 ${missing}</button>
     </div><button id="pjSourcesBtn" class="link">查看数据来源 →</button></div>
    <div id="pjGaps"></div>
    <details id="pjSources"><summary>采用 ${used} 个来源，排除 ${sources.length-used} 个</summary>
     <div class="pj-list">${sources.map(r=>`<p><b>${r.used?'采用':'排除'}</b> ${esc(r.path)}<small>${esc(r.reason)}</small></p>`).join('')||'<p>尚未使用历史样本。</p>'}</div>
    </details>
    <details><summary>已保存的方案与卡号</summary><pre>${esc(project.yaml)}</pre></details>
   </div>
   <aside class="panel pj-card pj-plan">
    <div class="row"><h2>${full?'全部重测':plan?'建议执行':'验收报告'}</h2><span class="tag ${missing||rates.failed?'pj-warn':''}">${missing?'缺 '+missing+' 项':rates.failed?rates.failed+' 项未达标':'数据齐全'}</span></div>
    <div class="pj-big">${title}</div><p>${message}</p>
    ${plan?`<div class="row"><span class="sub">本次卡号</span><b>${esc(plan.devices.join(', '))}</b></div>
     <details><summary>查看命令 · ${plan.total} 个正式计划</summary><pre>${esc(plan.commands)}</pre></details>`:''}
    <div class="pj-foot">
     <div class="pj-warn" id="pjIssues" role="alert"></div>
     ${plan?`<label class="check"><input type="checkbox" id="pjConsent">我已核对计划并获准使用所选设备</label>`:''}
     <button class="primary" id="pjSubmit" disabled>${label} →</button>
     <small>${plan?'启动前复查设备状态，目标卡不可用时停止提交。':'回填仅写入副本，不修改原始模板。'}</small>
     <div id="pjDelivery"></div>
     ${full||used?`<button class="link" id="pjFull">${full?'返回自动补测':'改为全部重测'}</button>`:''}
    </div>
   </aside></div>`;
  function showIssues(failed){
   for(const id of ['pjViewFailed','pjViewMissing']){
    const selected=(id==='pjViewFailed')===failed;
    $(id).classList.toggle('selected',selected);
    $(id).setAttribute('aria-pressed',String(selected));
   }
   issues(failed?c.failures:c.gaps,failed);
  }
  $('pjViewFailed').onclick=()=>showIssues(true);
  $('pjViewMissing').onclick=()=>showIssues(false);
  if(rates.failed||missing)showIssues(!!rates.failed);
  else $('pjGaps').hidden=true;
  $('pjSourcesBtn').onclick=()=>{
   $('pjSources').open=true;
   $('pjSources').scrollIntoView({block:'nearest'});
  };
  if($('pjFull'))$('pjFull').onclick=run(()=>open(current,!full));
  if(plan)$('pjConsent').onchange=sync;
  $('pjSubmit').onclick=run(()=>submit(c,full));
  sync();
 }
 function sync(){
  if(!report||!$('pjSubmit'))return;
  const plan=report.plan,consent=$('pjConsent');
  const issues=new Set(report.issues||[]);
  if(plan){
   for(const issue of [...plan.issues,...(plan.toolIssues||[])])issues.add(issue);
   const busy=plan.devices.filter(id=>settings.allowed.includes(id)&&!available.includes(id));
   if(busy.length)issues.add('NPU '+busy.join(', ')+' 不可用。请等待原卡组空闲后刷新。');
   if(job.active)issues.add('已有任务正在执行，请等待完成。');
   if(issues.size)consent.checked=false;
   consent.disabled=!!issues.size||submitting;
  }
  const message=[...issues].join('\n');
  if($('pjIssues').textContent!==message)$('pjIssues').textContent=message;
  $('pjSubmit').disabled=submitting||!!issues.size||!!plan&&!consent.checked;
 }
 async function submit(c,full){
  if(c!==report||submitting||$('pjSubmit').disabled)return;
  submitting=true;sync();
  try{
   const data=await request('prepare',{name:current,full,signature:c.signature});
   if(c!==report||$('projectArea').closest('[hidden]'))return;
   if(data.plan){
    sync();
    if(!c.plan||!$('pjConsent')?.checked||data.plan.issues.length||
       data.plan.commands!==c.plan.commands||data.plan.devices.join(',')!==c.plan.devices.join(',')){
     throw Error('任务发生变化，请刷新数据并重新核对。');
    }
    $('pjConsent').checked=false;
    lastScan=null;
    await launch(data.plan.ticket);
   }else{
    const labels={'project.xlsx':'下载回填副本','galaxy.xlsx':'下载银河 PR 副本','acceptance.xlsx':'下载验收 Excel','report.html':'打开 HTML 报告','acceptance.json':'下载 JSON'};
    const order=Object.keys(labels);
    data.files.sort((a,b)=>order.indexOf(a.split('/').pop())-order.indexOf(b.split('/').pop()));
    $('pjSubmit').hidden=true;
    $('pjDelivery').replaceChildren(document.createTextNode(data.summary),...data.files.map(f=>link(f,labels[f.split('/').pop()]||f.split('/').pop())));
   }
  }catch(e){
   if(c===report&&$('pjConsent'))$('pjConsent').checked=false;
   throw e;
  }finally{submitting=false;sync();}
 }

 // Keep the form mounted when the user visits hardware, template or YAML
 // management. Refresh selectable resources without discarding selections.
 function chosenHistory(){
  return Array.from($('pjHistory').querySelectorAll('input:checked'),el=>el.value);
 }
 function setChoices(id,choices,choice){
  if(choice&&!choices.some(([v])=>v===choice))choices.push([choice,'已缺失 · '+choice]);
  list(id,choices);
  $(id).value=choice;
 }
 async function refreshEditor(initial){
  const seq=++revision;
  $('pjSave').disabled=true;
  const [templates,profiles,records]=await Promise.all([
   api('report-templates',{}),api('profiles',{}),api('sources')
  ]);
  if(seq!==revision)return;
  const old=draft.original;
  const ids=localWorkIds();
  if(ids.join(',')!==draft.ids.join(',')){
   draft.ids=ids;
   $('pjCards').checked=false;
   $('pjCards').disabled=!ids.length;
   $('pjIds').textContent=ids.join(', ')||'未选卡';
  }
  const profile=initial?(old||yamlMode?'':$('profile').value):$('pjProfile').value;
  const library=initial?(old?(old.library?'*':''):(templates.items.find(t=>t.default)?.name||'')):$('pjLibrary').value;
  const history=new Set(initial?(old?.history||[]):chosenHistory());
  setChoices('pjProfile',[['','保留方案自带验收线'],...profiles.names.map(n=>[n,n])],profile);
  const choices=[['','标准验收报告 · 不回填']];
  if(old?.library)choices.push(['*','项目已保存副本 · '+old.library]);
  setChoices('pjLibrary',[...choices,...templates.items.map(t=>[t.name,(t.default?'默认 · ':'模板库 · ')+t.name])],library);
  $('pjLibrary').onchange();
  const paths=new Set(records.map(r=>r.path));
  $('pjHistory').replaceChildren(...[...new Set([...history,...paths])].map(path=>{
   const row=document.createElement('label'),box=document.createElement('input');
   row.className='check';
   box.type='checkbox';box.checked=history.has(path);box.value=path;
   const prefix=paths.has(path)?path.endsWith('batch.json')?'批次':'单项':'已缺失';
   row.append(box,document.createTextNode(prefix+' · '+path));
   return row;
  }));
  if(!$('pjHistory').childElementCount)$('pjHistory').textContent='暂无原始数据。';
  $('pjSave').disabled=false;
 }
 async function create(){
  if(draft&&!confirm('放弃正在编辑的项目设置，重新创建？'))return;
  return edit(null);
 }
 async function edit(original){
  ++revision;
  report=null;
  draft={original,ids:localWorkIds()};
  $('projectArea').innerHTML=`<form id="pjForm">
   <div class="row pj-tools"><h1>${original?'项目设置':'新建项目'}</h1><button type="button" class="light" id="pjCancel">取消</button></div>
   <div class="dash">
    <div class="panel pj-card">
     <label>项目名称${original?'　<small>修改名称将另存为新项目</small>':''}<input id="pjName" maxlength="64" placeholder="如 银河 PR 16 卡验收" required></label>
     <label>测试方案<select id="pjSuite"></select></label>
     <label class="check"><input type="checkbox" id="pjCards">用工作台选卡替换方案内卡号 <span id="pjIds">${esc(draft.ids.join(', ')||'未选卡')}</span></label>
     <details id="pjYamlBox"><summary>核对或修改方案 YAML</summary>
      <textarea aria-label="项目 YAML" id="pjYaml" spellcheck="false"></textarea>
     </details>
     <div class="row"><label class="pj-grow">硬件规格<select id="pjProfile"></select></label>
      <button type="button" class="link" id="pjHardware">管理规格</button></div>
     <div class="row"><label class="pj-grow">报告模板<select id="pjLibrary"></select></label>
      <button type="button" class="link" id="pjTemplates">管理模板</button></div>
     <details id="pjMapping"><summary>工作簿回填选项</summary>
      <label>指定 P2P 回填卡对<input id="pjPair" placeholder="如 2,3 · 可选"></label>
      <label class="check"><input type="checkbox" id="pjOverwrite">允许在副本内替换匹配的已有数字</label>
     </details>
    </div>
    <aside class="panel pj-card pj-plan">
     <h2>历史数据</h2>
     <label class="check"><input type="checkbox" id="pjAuto">自动查找可复用数据</label>
     <p id="pjHint"></p>
     <div class="pj-list" id="pjHistory"></div>
     <div class="pj-foot"><p>保存时固定设备组和验收线。可在执行前查看缺失项、数据来源和实际命令。回填只写入工作簿副本。</p>
      <button id="pjSave" class="primary" type="submit" disabled>保存并查看覆盖率 →</button>
      <small>只保存配置，不启动测试。</small>
      ${original?'<button type="button" id="pjDelete" class="link">删除项目</button>':''}
     </div>
    </aside>
   </div>
  </form>`;
  $('pjName').value=original?.name||'';
  $('pjName').focus();
  $('pjPair').value=original?.pair||'';
  $('pjOverwrite').checked=!!original?.overwrite;
  $('pjCards').disabled=!draft.ids.length;
  $('pjLibrary').onchange=()=>{$('pjMapping').hidden=!$('pjLibrary').value;};
  $('pjAuto').checked=original?.auto??true;
  $('pjAuto').onchange=()=>{
   $('pjHistory').hidden=$('pjAuto').checked;
   $('pjHint').textContent=$('pjAuto').checked?'按设备、档位和执行方式等条件核对历史，自动排除不匹配的结果。':'选择可比的批次或单项。旧数据缺少环境记录时请先核实主机、版本和拓扑。本项目后续运行自动纳入。';
  };
  $('pjAuto').onchange();
  const choices=[];
  if(original)choices.push(['saved','项目已保存方案']);
  if(yamlMode||draft.ids.length)choices.push(['work',yamlMode?'工作台当前 YAML':sceneMode?'工作台场景 · '+scene.name:'工作台当前快速测试']);
  if(!yamlMode&&$('yaml').value)choices.push(['yaml','工作台 YAML 编辑器']);
  for(const [key,text] of Object.entries(settings.templates))choices.push([key,text.match(/^name: *(.*)/m)?.[1]||key]);
  list('pjSuite',choices);
  let suite='';
  const form=$('pjForm');
  const choose=async()=>{
   const key=$('pjSuite').value;
   const text=key==='saved'?original.yaml:key==='work'?await effectiveYaml():key==='yaml'?$('yaml').value:settings.templates[key];
   if(!form.isConnected||key!==$('pjSuite').value)return;
   suite=key;
   $('pjYaml').value=text;
   $('pjYaml').defaultValue=text;
   $('pjCards').checked=false;
  };
  $('pjSuite').onchange=run(async()=>{
   if($('pjYaml').value!==$('pjYaml').defaultValue&&!confirm('用新方案替换当前 YAML 编辑内容？')){
    $('pjSuite').value=suite;return;
   }
   try{await choose();}catch(e){$('pjSuite').value=suite;throw e;}
  });
  $('pjCancel').onclick=run(async()=>{draft=false;await open();});
  $('pjHardware').onclick=run(()=>tab('hardware'));
  $('pjTemplates').onclick=run(async()=>{
   await tab('accept');
   $('reportEditor').open=true;
   $('reportEditor').scrollIntoView({block:'nearest'});
  });
  $('pjForm').onsubmit=run(async event=>{
   event.preventDefault();
   if($('pjSave').disabled)return;
   const name=$('pjName').value.trim(),auto=$('pjAuto').checked,library=$('pjLibrary').value;
   if(!name)throw Error('请填写项目名称');
   const data={name,auto,library,yaml:$('pjYaml').value,history:auto?[]:chosenHistory()};
   if(original?.name===name)Object.assign(data,{replace:true,updated:original.updated});
   if(library==='*')Object.assign(data,{library:original.library,keepTemplate:true,templateSource:original.name});
   if($('pjProfile').value)data.profile=$('pjProfile').value;
   if(library)Object.assign(data,{pair:$('pjPair').value.trim(),overwrite:$('pjOverwrite').checked});
   if($('pjCards').checked)data.selection=draft.ids;
   await modify('save',data);
  });
  if(original)$('pjDelete').onclick=run(async()=>{
   if(confirm('删除项目「'+original.name+'」？测试结果和历史报告将保留。')){
    await modify('delete',{name:original.name,updated:original.updated});
   }
  });
  try{await choose();}
  catch(e){
   if(!form.isConnected)return;
   $('pjSuite').value='';$('pjYamlBox').open=true;alertBox(e.message);
  }
  if(form.isConnected&&draft)await refreshEditor(true);
 }
 async function modify(action,data){
  const form=$('pjForm');
  form.inert=true;
  try{
   await request(action,data);
   draft=false;
   remember(action==='save'?data.name:'');
   await open();
  }finally{form.inert=false;}
 }
 return {open,recent,create,sync};
})();
