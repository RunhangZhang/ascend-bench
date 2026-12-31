'use strict';
// One view for the live job, Web run results, all local reports and manual comparison.
function link(path, name) {
 const a=document.createElement('a');
 a.href='/files/'+path.split('/').map(encodeURIComponent).join('/');
 a.target='_blank';a.rel='noopener';a.textContent=name;return a;
}

const JobView=(()=>{
 let runs=[], reports=[], target='', targetIndex=0, detailSeq=0, listSeq=0, pollSeq=0, ready=false;
 let activeReports={};
 function el(tag, text, cls){
  const node=document.createElement(tag);
  if(text!=null)node.textContent=text;
  if(cls)node.className=cls;
  return node;
 }
 function button(label,fn,cls='light'){
  const btn=el('button',label,cls);
  btn.type='button';btn.onclick=run(fn);return btn;
 }
 function field(title, value){
  const row=el('div',null,'jr-field');
  row.append(el('span',title),el('strong',value));return row;
 }
 function files(items,label='完整报告 ↗'){
  const links=el('div',null,'jr-links');
  for(const path of items||[]){
   const short=path.split('/').pop();
   const name={'report.html':label,'matrix.html':'矩阵报告 ↗','batch.xlsx':'下载批次 Excel',
               'health.html':'体检报告 ↗','health.xlsx':'体检 Excel','体检明细.csv':'体检 CSV','health.json':'体检 JSON',
               'acceptance.xlsx':'下载验收 Excel','galaxy.xlsx':'下载回填副本','project.xlsx':'下载项目副本'}[short];
   if(name)links.append(link(path,name));
  }
  return links;
 }
 const date=v=>new Date(v*1000).toLocaleString();
 const fmt=v=>v==null?'—':Number(v.toPrecision(7)).toString();
 const pct=v=>v==null?'—':(v>0?'+':'')+Number(v.toFixed(2))+'%';
 const bad=s=>['失败','FAIL','未完成','设备不可用','已中断','已停止'].includes(s);
 const reuse=async id=>reuseConfig((await api('results',{action:'reuse',id})).yaml);

 function setup(){
  if(ready)return;
  ready=true;
  $('jobs').innerHTML=`
    <div class="heading"><h1>任务与报告</h1><div class="jr-tools">
      <button class="light" id="showCompare">基线对比</button><button class="light" id="reload">刷新</button>
    </div></div>
    <div id="liveJob" class="panel" hidden>
     <div class="row"><h2 id="task"></h2><span id="state" class="live"></span></div>
     <progress id="progress"></progress><div class="row"><small id="info"></small><small id="progressText"></small></div>
     <div class="jr-tools"><button id="pause" class="light">暂停</button><button id="stop" class="danger">停止</button></div>
     <details id="liveLog"><summary>运行日志</summary><label class="check"><input type="checkbox" id="follow" checked>跟随最新</label><pre id="log"></pre></details>
    </div>
    <div id="jobResult" hidden></div>
    <details class="panel" id="compare">
      <summary>按单项报告对比基线</summary>
      <div class="jr-options">
       <label>基线报告<select id="base"></select></label>
       <label>当前报告<select id="current"></select></label>
       <label>变化阈值（%）<input type="number" id="threshold" value="5" min="0" step="any"></label>
       <button id="diff">生成对比报告</button>
      </div>
      <div id="compared" aria-live="polite"></div>
    </details>
    <div class="panel" id="jobArchive">
     <div class="row"><h2>历史记录</h2><div class="jr-tools">
      <button id="onlyWeb" class="light" aria-pressed="true">Web 任务</button>
      <button id="allReports" class="light" aria-pressed="false">全部报告</button>
     </div></div>
     <input id="search" type="search" placeholder="按名称、日期、任务编号或报告类型筛选" aria-label="筛选历史记录">
     <div id="history"></div>
    </div>`;
  $('pause').onclick=run(async()=>update(await api('control',{id:job.id,action:job.state.includes('暂停')?'resume':'pause'})));
  $('stop').onclick=run(async()=>{
   if(confirm('当前命令结束后停止此批次？'))update(await api('control',{id:job.id,action:'stop'}));
  });
  $('reload').onclick=run(refreshHistory);
  $('search').oninput=archive;
  for(const id of ['onlyWeb','allReports'])$(id).onclick=()=>{
   for(const key of ['onlyWeb','allReports'])$(key).setAttribute('aria-pressed',String(id===key));
   archive();
  };
  $('showCompare').onclick=()=>showComparison(activeReports.current,activeReports.base);
  $('diff').onclick=run(async()=>{
   const base=$('base').value, current=$('current').value, threshold=$('threshold').value;
   if(base===current)throw Error('请选择不同批次');
   if(!threshold || !Number.isFinite(Number(threshold)) || Number(threshold)<0)throw Error('请输入非负阈值');
   const data=await api('compare',{base,current,threshold:Number(threshold)});
   $('compared').replaceChildren(link(data.path,'打开对比报告 ↗'),link(data.path.replace('.html','.csv'),'下载 CSV'));
  });
  for(const id of ['base','current','threshold'])$(id).oninput=()=>{$('compared').textContent='';};
 }
 function showComparison(current,base){
  if(current)$('current').value=current;
  if(base)$('base').value=base;
  if(current&&$('base').value===current){
   const different=Array.from($('base').options).find(o=>o.value!==current);
   if(different)$('base').value=different.value;
  }
  if(current)$('compared').textContent=$('diff').disabled?'至少需要两份含 rows.json 的单项报告。':'';
  $('compare').open=true;$('compare').scrollIntoView({block:'nearest'});
 }

 function runRow(item,recent){
  const row=el('div',null,recent?'record':'jr-entry');
  const name=el('div'), text=el('div'),actions=el('div',null,'actions flex jr-tools');
  text.append(el('b',item.name),el('small',date(item.time)+' · '+item.devices.length+' 卡'));
  if(recent)name.append(el('span','↔','symbol'));
  name.append(text);
  const status=el('div');
  status.append(el('span',item.state,'jr-status'+(bad(item.state)?' jr-warn':'')));
  const active=job.active && job.id===item.id;
  actions.append(button(active?'查看进度':'查看结果',async()=>{
   if(recent){target=item.id;targetIndex=0;await tab('jobs');}
   else await open(item.id);
  },'link'));
  if(item.reusable)actions.append(button('复用配置',()=>reuse(item.id)));
  row.append(name,el('div',item.actual.join('、')||item.tasks+' 项任务'),status,actions);
  return row;
 }
 function archive(){
  const all=$('allReports').getAttribute('aria-pressed')==='true';
  const query=$('search').value.trim().toLowerCase();
  const items=(all?reports:runs).filter(r=>[r.id,r.path,r.name,r.state,date(r.time),...(r.files||[])].join(' ').toLowerCase().includes(query));
  const host=$('history');host.replaceChildren();
  if(!items.length)host.textContent=query?'没有匹配记录。':all?'暂无报告。':'暂无 Web 任务。Shell、验收与诊断报告请在「全部报告」查看。';
  let i=0;
  function more(){
   const end=Math.min(i+30,items.length);
   while(i<end){
    const item=items[i++];
    if(!all){host.append(runRow(item,false));continue;}
    const row=el('div',null,'record');
    row.append(el('strong',item.path),el('small',date(item.time)),el('br'),link(item.path,'打开报告 ↗'));
    for(const file of item.files)row.append(link(file,file.split('/').pop()));
    if(item.rows)row.append(button('与基线对比',()=>showComparison(item.path)));
    host.append(row);
   }
   if(i<items.length)host.append(button('显示更多',e=>{e.currentTarget.remove();more();}));
  }
  more();
 }
 function compareOptions(){
  const choices=reports.filter(t=>t.rows).map(t=>t.path);
  for(const id of ['base','current']){
   const select=$(id), prev=select.value;
   select.replaceChildren(...choices.map(path=>new Option(path,path)));
   if(choices.includes(prev))select.value=prev;
  }
  if(choices.length>1&&$('base').value===$('current').value){
   $('current').selectedIndex=0;$('base').selectedIndex=1;
  }
  $('diff').disabled=choices.length<2;
  $('compared').textContent=choices.length<2?'至少需要两份含 rows.json 的单项报告。':'';
 }
 function showLive(s){
  $('liveJob').hidden=!s.active;
  if(!s.active)return;
  $('state').textContent=s.state;
  $('task').textContent=s.name;
  $('progress').max=s.total||1;$('progress').value=s.done||0;
  $('progressText').textContent=s.total?s.done+' / '+s.total+' 个计划已结束':'';
  $('info').textContent='设备 '+s.devices.join(', ')+' · '+s.id;
  $('log').textContent=s.log||'暂无日志';
  if($('follow').checked)$('log').scrollTop=$('log').scrollHeight;
  $('pause').disabled=$('stop').disabled=s.state==='等待停止';
  $('pause').textContent=s.state.includes('暂停')?'继续':'暂停';
 }
 function update(s,started=false){
  setup();pollSeq++;
  const complete=job.active && s.id===job.id && !s.active;
  if(started||(!job.id && s.active)){target=s.id;targetIndex=0;}
  job=s;
  $('badge').textContent=s.active?s.state:settings.dual?'双 OS 管理':settings.allowed.length?'本机服务':'只读预览';
  showLive(s);
  if($('confirm').onchange)$('confirm').onchange();
  if(complete || (started && !s.active)){
   if(!target){target=s.id;targetIndex=0;}
   if(!started)refreshHistory().catch(e=>alertBox(e.message));
  }
 }
 async function poll(){
  const seq=++pollSeq, s=await api('status');
  if(seq===pollSeq)update(s);
 }
 async function refreshHistory(){
  setup();
  const order=++listSeq;
  const [all,archiveReports]=await Promise.all([api('results',{action:'list'}),$('jobs').hidden?null:api('history')]);
  if(order!==listSeq)return;
  runs=all;
  $('recentJob').replaceChildren(...runs.slice(0,1).map(t=>runRow(t,true)));
  if(!archiveReports)return;
  reports=archiveReports;
  compareOptions();archive();
  if(target)await open(target,targetIndex,false);
 }

 function size(z){
  const n=Number(z);
  if(!Number.isFinite(n)||n<1)return z;
  for(const [scale,unit] of [[2**30,'GB'],[2**20,'MB'],[2**10,'KB'],[1,'B']]){
   if(n%scale===0)return (n/scale)+' '+unit;
  }
  return z;
 }
 function table(head,body){
  const container=el('div',null,'jr-scroll'), table=el('table'), tr=table.createTHead().insertRow();
  for(const field of head)tr.append(el('th',field));
  const rows=table.createTBody();
  for(const line of body){
   const row=rows.insertRow();
   for(const cell of line)row.insertCell().textContent=cell;
  }
  container.append(table);return container;
 }
 function chart(data,focus,threshold){
  const section=el('div',null,'panel jr-chart'), groups=new Map(), pick=el('select');
  let wanted=null;
  const caption=el('label','指标与数据量');
  const plot=el('div');caption.append(pick);section.append(caption,plot);
  for(const r of data.rows){
   // Match runner.matrix: independent directed pairs share a view only at the same concurrency.
   // For host transfers the complete native/parallel device group remains part of the key.
   const scope=r[0]==='p2p'
     ?(r[3].startsWith('parallel:')?'并行 '+r[3].split('+').length+' 对':'串行')
     :r[3]===r[4]?'':r[3].replace(/^native:/,'原生 ').replace(/^parallel:/,'并发 ');
   const key=JSON.stringify([r[0],r[1],r[2],scope,r[5],r[6],r[7]]);
   if(!groups.has(key)){
    groups.set(key,[]);
    pick.add(new Option([r[0].toUpperCase(),r[1].toUpperCase(),r[0]==='hccl'?r[2]:'',size(r[5]),r[6],scope].filter(Boolean).join(' · '),key));
   }
   groups.get(key).push(r);
   if(focus&&focus.every((v,i)=>String(v)===String(r[i])))wanted={key,row:r};
  }
  pick.onchange=()=>{
   const rows=groups.get(pick.value);
   plot.replaceChildren();
   if(!rows?.length)return;
   rows.sort((a,b)=>a[4].localeCompare(b[4],'zh-CN',{numeric:true}));
   const first=rows[0], vals=rows.filter(r=>r[11]!=null), max=Math.max(...vals.map(r=>r[11]),0);
   const headline=el('div',null,'jr-headline');
   headline.append(el('strong',first[6]+' · '+first[7]),el('small',vals.length+' 项有效结果'));
   plot.append(headline);
   const pair=first[0]==='p2p', hccl=first[0]==='hccl';
   if(pair && vals.length>1){
    const ids=Array.from(new Set(vals.flatMap(r=>r[4].split(',')))).sort((a,b)=>a-b);
    const byPair=new Map(vals.map(r=>[r[4],fmt(r[11])]));
    plot.append(table(['源 ↓ / 目标 →',...ids],ids.map(i=>[i,...ids.map(j=>byPair.get(i+','+j)||'—')])));
   }else{
    for(const r of vals){
     const line=el('div',null,'jr-bar');
     const meter=el('meter');meter.max=max;meter.value=r[11];meter.setAttribute('aria-label',r[4]);
     line.append(el('span',pair?r[4].replace(',',' → '):hccl?r[4]:'NPU '+r[4]),meter,el('b',fmt(r[11])));
     plot.append(line);
    }
   }
   if(!pair&&!hccl&&vals.length>1){
    const mean=vals.reduce((sum,r)=>sum+r[11],0)/vals.length;
    const avg=el('div',null,'jr-average');
    avg.append(el('strong',fmt(mean)+' '+first[7]),el('small','有效设备均值'));
    headline.after(avg);
   }
   const header=['设备或卡对','样本数','均值'];
   if(data.baseline)header.push('基线','改善率','变化');
   if(pair)header.push('执行组');
   const readings=table(header,rows.map(r=>[pair?r[4].replace(',',' → '):r[4],r[9],fmt(r[11]),
     ...(data.baseline?[fmt(r[10]),pct(r[12]),r[13]]:[]),...(pair?[r[3]]:[])]));
   if(wanted?.key===pick.value)readings.querySelector('tbody').rows[rows.indexOf(wanted.row)].classList.add('jr-focus');
   plot.append(readings);
   plot.append(el('p',data.baseline?'改善率为正表示性能提升，时延按下降幅度计算。变化阈值为 '+threshold+'%。':'按设备和实测方式分别统计成功样本均值。'));
   if(data.total>data.rows.length)plot.append(el('p','当前展示前 '+data.rows.length+' 项，其余数据见完整报告。','warn'));
  };
  // Initially show the largest ladder size for the first metric, without mixing sizes.
  const first=data.rows[0];
  let largest=Number(first[5]);
  Array.from(groups.values()).forEach((rs,i)=>{
   if(rs[0][6]===first[6] && rs[0][1]===first[1] && Number(rs[0][5])>largest){
    largest=Number(rs[0][5]);pick.selectedIndex=i;
   }
  });
  if(wanted)pick.value=wanted.key;
  else if(focus)section.prepend(el('p','这项异常没有可定位的图表记录，请查看体检明细或运行日志。','warn'));
  pick.onchange();
  return section;
 }
 function facts(d){
  const box=el('aside',null,'panel jr-facts');
  box.append(el('h2','本次执行'));
  const t=d.items[d.index];
  const meta=d.meta;
  if(meta?.['执行 OS'])box.append(field('执行范围',meta['执行 OS']==='JOINT'?'OS1 + OS2 · 32P':meta['执行 OS']));
  box.append(field('卡号',t?.devices||d.devices.join(', ')));
  if(meta){
   const mode=meta['执行策略'];
   box.append(field('请求方式',({auto:'自动',parallel:'多进程并发',native:'仅原生',serial:'串行'})[mode]||mode),
              field('实际方式',meta['实测方式']),field('预热 / 轮次',meta['预热']+' / '+meta['轮次']),
              field('成功 / 失败 / 待测',d.counts.join(' / ')));
   if(d.fallback)box.append(el('p','工具拒绝原生多卡列表，本次发生多进程回退。','warn'));
   if(d.assessment[d.index])box.append(field('验收判定',d.assessment[d.index]));
   if(d.baseline){
    const b=d.baseline, c=b.counts;
    box.append(el('h3','与近期同条件基线对比'),el('small',b.id+' · 子任务 '+(b.task+1)),
               field('全部指标 · 提升 / 劣化 / 范围内',[c['提升']||0,c['劣化']||0,c['范围内']||0].join(' / ')),
               el('small','基线预热 '+b.meta['预热']+' 次，采样 '+b.meta['轮次']+' 轮'));
    if(meta['CANN 版本']==='未记录')box.append(el('p','未记录 CANN 版本，请核对两次运行环境。','warn'));
   }else box.append(el('p','近期未找到相同环境与指标组合的完整基线。可手动选择历史报告对比。'));
   const current=d.details.find(p=>p.endsWith('/report.html')),base=d.baseline?.files.find(p=>p.endsWith('/report.html'));
   activeReports={current,base};
   if(current)box.append(button('与历史对比',()=>showComparison(current,base)));
   box.append(files(d.details,'打开单项报告 ↗'));
   const more=el('details');
   more.append(el('summary','测试环境'),...['主机','执行 OS','测试工具','DMI 策略','CANN 路径','CANN 版本','npu-smi','通信配置'].filter(k=>meta[k]).map(k=>field(k,meta[k])));
   box.append(more);
  }

  return box;
 }
 // The review dialog never changes the YAML editor or launches an unconfirmed plan.
 async function reviewRetest(id,signature,ids){
  const dialog=el('dialog'), head=el('div',null,'row'), title=el('h2','确认异常复测'),
        cancel=button('取消',()=>dialog.close()), status=el('p','正在生成复测计划…');
  title.id='retestHeading';dialog.id='retestDialog';
  dialog.setAttribute('aria-labelledby',title.id);status.setAttribute('role','status');
  head.append(title,cancel);dialog.append(head,status);document.body.append(dialog);
  dialog.onclose=()=>dialog.remove();dialog.showModal();
  try{
   const request={action:'retest',id,signature,ids};
   const {yaml,note}=await api('results',request);
   if(!dialog.open)return;
   const [plan,snapshot]=await Promise.all([api('plan',{yaml}),api('devices')]);
   if(!dialog.open)return;
   const free=snapshot.cards.filter(c=>c.allowed&&c.idle).map(c=>c.id);
   const blocked=plan.distribution?[]:plan.devices.filter(x=>!free.includes(x));
   const problems=[...plan.issues,...plan.toolIssues];
   if(job.active)problems.push('已有任务正在运行。');
   if(!plan.distribution&&snapshot.error)problems.push(snapshot.error);
   if(blocked.length)problems.push('卡号 '+blocked.join(', ')+' 占用、异常或未授权。');
   status.textContent=note+(plan.commands.includes('自动阶梯')?' 本次 ACL 阶梯测试会重新采集全部档位。':'');
   const desc=el('div',null,'jr-retest-plan');
   desc.append(field('选择异常',ids.length+' 项'),field('复测卡号',plan.devices.join(', ')),
               field('复测范围',plan.tasks+' 个子任务 · '+plan.total+' 个正式计划'));
   const yamlBox=el('details');
   yamlBox.append(el('summary','查看复测 YAML'),el('pre',yaml));
   const consent=el('label',null,'check'), check=el('input');
   check.id='retestConsent';check.type='checkbox';check.disabled=!!problems.length;
   consent.append(check,'我已核对命令并获准使用本次复测涉及的所有设备');
   const warning=el('p',problems.join(' '),'warn');
   warning.setAttribute('role','alert');
   const start=button('确认复测',async()=>{
    if(!check.checked||check.disabled||start.disabled||submitting)return;
    submitting=true;start.disabled=check.disabled=true;
    try{
     const fresh=await api('results',request);
     if(fresh.yaml!==yaml)throw Error('复测范围已变化，请刷新体检结果后重新确认。');
     const {ticket,...approved}=await api('preview',{yaml});
     if(!dialog.open||screen!=='jobs'||id!==target)return;
     if(JSON.stringify(approved)!==JSON.stringify(plan))throw Error('配置已变化，请重新核对复测计划。');
     dialog.oncancel=e=>e.preventDefault();cancel.disabled=true;
     await launch(ticket);
     dialog.close();
    }catch(err){
     dialog.oncancel=null;cancel.disabled=false;check.checked=false;
     warning.textContent=err.message;
    }finally{submitting=false;}
   },'');
   start.id='startRetest';start.disabled=true;
   check.onchange=()=>{start.disabled=!check.checked||check.disabled||submitting;};
   dialog.append(desc,el('pre',plan.commands),yamlBox,warning,consent,start);
  }catch(err){status.textContent=err.message;status.classList.add('warn');}
 }

 function healthPanel(id,report,locate){
  const {summary:s,findings,options:o}=report;
  const panel=el('section',null,'panel jr-health'), heading=el('div',null,'row');
  panel.id='performanceHealth';
  heading.append(el('h2','性能体检'),files(report.files));
  const counts=el('div',null,'jr-health-counts');
  function metric(label,value,help,severity=''){
   const box=el('div',null,severity);
   box.append(el('small',label),el('strong',value),el('small',help));counts.append(box);
  }
  metric('验收达标率',s.rate==null?'—':Number(s.rate.toFixed(2))+'%',s.passed+' / '+(s.passed+s.failed)+' 项达标',s.failed?'jr-attention':'');
  metric('已采集指标',s.total,s.unrated+' 项未评定 · 其中 '+(s.incomplete||0)+' 项缺样');
  metric('异常指标',s.anomalies,s.failed+' 项未达标',s.anomalies?'jr-attention':'');
  metric('执行失败',s.errors,'待测 '+(s.pending??'未知')+' 个计划',s.errors?'jr-attention':'');
  const notes=el('details',null,'jr-health-notes');
  notes.append(el('summary','判定口径与历史来源'),
               el('p','达标率 = 达标项 ÷（达标项 + 未达标项）。缺样、未设置验收线或规格冲突等情况列为未评定，不计入分母。相对异常仅供排查，不直接决定验收结果。'),
               el('p','同组偏差阈值 '+o.peer_threshold+'%，至少 '+o.min_peers+' 项参与比较。历史劣化阈值 '+o.history_threshold+'%。'+
                (o.spikes?'尖峰检测使用 '+o.method.toUpperCase()+'。':'尖峰检测已关闭。')),
               ...(report.baselines||[]).map(b=>el('p','子任务 '+b.task+' 的基线 · '+b.name)),
               ...(report.notes||[]).map(text=>el('p',text)));
  panel.append(heading,counts,notes);
  if(s.pending)panel.append(el('p','仍有计划待测，本次体检只覆盖已采集的数据。'));
  if(!findings.length){
   const message=!s.total?'暂无可分析的有效指标。':s.rate==null?
    '当前未发现相对异常。设置验收线后可判断性能是否达标。':'在当前阈值下未发现异常。';
   panel.append(el('p',message));return panel;
  }
  const chosen=new Set(), toolbar=el('div',null,'row jr-health-toolbar');
  const filters=el('div',null,'jr-tools'), actions=el('div',null,'jr-tools');
  const visible=el('div',null,'jr-findings'), more=button('显示更多异常',()=>paint(false),'link');
  const options=[['','全部'],['target','未达标'],['history','历史劣化'],['peer','同组偏差'],['spike','尖峰'],['error','执行失败']];
  let subset=findings,offset=0;
  const clear=button('清空勾选',()=>{chosen.clear();paint();},'link');
  const retest=button('',()=>{
   const ids=chosen.size?[...chosen]:subset.filter(f=>f.retestable).map(f=>f.id);
   if(ids.length)return reviewRetest(id,report.signature,ids);
  },'');
  retest.id='retestFindings';
  function refreshButton(){
   clear.hidden=!chosen.size;
   const count=chosen.size||subset.filter(f=>f.retestable).length;
   retest.textContent=!count?'无可复测项':(chosen.size?'复测已选':subset===findings?'复测全部异常':'复测筛选项')+'（'+count+'）';
   retest.disabled=!count;
  }
  function paint(reset=true){
   if(reset){visible.replaceChildren();offset=0;}
   const stop=Math.min(offset+6,subset.length);
   while(offset<stop){
    const f=subset[offset++], [kind,backend,op,group,device,z,item,unit]=f.key;
    const row=el('div',null,'jr-finding'), check=el('input'), label=el('label'), reading=el('div');
    check.id='finding-'+offset;label.htmlFor=check.id;
    check.type='checkbox';check.disabled=!f.retestable;check.checked=chosen.has(f.id);
    check.onchange=()=>{if(check.checked)chosen.add(f.id);else chosen.delete(f.id);refreshButton();};
    const direction=kind==='p2p'?device.replace(',',' → '):kind==='hccl'?device:'NPU '+device;
    const title=[kind.toUpperCase(),backend.toUpperCase(),kind==='hccl'?op:'',size(z),item].filter(Boolean).join(' · ');
    label.append(el('strong',direction),el('small','子任务 '+f.task+' · '+title));
    check.setAttribute('aria-label','复测 '+label.textContent);
    reading.append(el('strong',f.value==null?'未取得数据':fmt(f.value)+' '+unit));
    if(f.target!=null)reading.append(el('small','目标 '+fmt(f.target)+' '+unit));
    const reason=el('div',null,'jr-reasons');
    for(const r of f.reasons)reason.append(el('div',r));
    if(!f.retestable)reason.append(el('small','无法复测，请核对原始记录。'));
    const jump=button(f.value==null?'查看日志':'定位指标',()=>locate(f),'link');
    row.append(check,label,reading,reason,jump);
    visible.append(row);
   }
   more.hidden=offset>=subset.length;refreshButton();
  }
  for(const [code,label] of options){
   const matches=code?findings.filter(f=>f.codes.includes(code)):findings;
   if(!matches.length)continue;
   const chip=button(label+' '+matches.length,()=>{
    for(const b of filters.children)b.setAttribute('aria-pressed',String(chip===b));
    subset=matches;chosen.clear();paint();
   });
   chip.dataset.code=code;chip.setAttribute('aria-pressed',String(!code));filters.append(chip);
  }
  actions.append(clear,retest);toolbar.append(filters,actions);
  paint();panel.append(toolbar,visible,more);
  return panel;
 }

 function renderDetail(d){
  const host=$('jobResult'), heading=el('div',null,'row jr-headline'), status=el('span',d.state,'jr-status'+(bad(d.state)?' jr-warn':''));
  heading.append(el('h2',d.name),status,button('返回历史记录',()=>{
   target='';activeReports={};detailSeq++;host.hidden=true;
   $('jobArchive').scrollIntoView({block:'nearest'});
  },'link'));
  if(d.sibling)heading.append(button('查看另一侧结果',()=>open(d.sibling),'light'));
  if(d.reusable)heading.append(button('复用配置',()=>reuse(d.id),''));
  host.replaceChildren(heading,el('small',d.id+' · '+date(d.time)));
  if(d.summary)host.append(el('p',d.summary));
  const normalFiles=paths=>paths?.filter(p=>!/(health\.\w+|体检明细\.csv)$/.test(p));
  host.append(files(normalFiles(d.acceptance),'验收报告 ↗'),files(normalFiles(d.files),'批次报告 ↗'));
  const health=el('div'), detail=el('div'), task=el('select');
  host.append(health);
  if(d.items.length>1){
   task.setAttribute('aria-label','选择子任务');
   d.items.forEach((t,i)=>task.add(new Option((i+1)+' · '+t.name+' · '+t.status,i)));
   task.selectedIndex=d.index;task.onchange=run(()=>inspect(task.selectedIndex));host.append(task);
  }
  host.append(detail);
  let threshold=5,seq=0;
  async function inspect(index,finding=null){
   const request=++seq;
   const data=await api('results',{action:'detail',id:d.id,index,threshold});
   if(request!==seq||!detail.isConnected||screen!=='jobs')return;
   targetIndex=index;task.selectedIndex=index;
   detail.replaceChildren();renderTask(detail,data,finding?.key,threshold);
   if(finding){
    const focus=finding.value==null?detail.querySelector('.jr-logs'):detail.querySelector('.jr-focus');
    if(finding.value==null)focus.open=true;
    (focus||detail).scrollIntoView({block:'center'});
   }
  }
  renderTask(detail,d,null,threshold);
  if(!d.items.length)return;
  health.append(el('p','正在分析本批次的指标…'));
  api('results',{action:'health',id:d.id}).then(report=>{
   if(!health.isConnected)return;
   threshold=report.options.history_threshold;
   health.replaceChildren(healthPanel(d.id,report,f=>inspect(f.task-1,f)));
   if(threshold!==5&&seq===0&&d.baseline)inspect(d.index).catch(e=>alertBox(e.message));
  }).catch(e=>{
   health.replaceChildren(el('p','性能体检暂不可用。'+e.message,'warn'));
  });
 }
 function renderTask(host,d,focus,threshold){
  const issues=[d.items[d.index]?.reason,...(d.issues||[]),...(d.diagnosis||[])].filter(Boolean);
  if(issues.length || bad(d.state)){
   const note=el('div',null,'jr-alert');
   note.append(el('strong','任务异常'),...issues.map(issue=>el('p',issue)),
               button('查看环境诊断',()=>tab('doctor'),'link'));host.append(note);
  }
  const grid=el('div',null,'jr-grid');
  grid.append(d.rows?.length?chart(d,focus,threshold):el('p','该子任务暂无有效测量数据，请查看运行日志。','panel'),facts(d));
  host.append(grid);
  const logs=el('details',null,'panel jr-logs');
  logs.append(el('summary','运行日志 · 最近 32 KB'),el('pre',d.log||'暂无运行日志'));
  logs.open=bad(d.state)||!!issues.length;
  host.append(logs);
 }
 async function open(id,index=0,scroll=true){
  target=id;targetIndex=index;activeReports={};
  const seq=++detailSeq;
  const host=$('jobResult');
  if(job.active && job.id===id){
   host.hidden=true;
   if(scroll)$('liveJob').scrollIntoView({block:'nearest'});
   return;
  }
  host.hidden=false;
  host.textContent='正在读取测试结果…';
  try{
   const data=await api('results',{action:'detail',id,index});
   if(seq!==detailSeq)return;
   renderDetail(data);
   if(scroll)host.scrollIntoView({block:'start'});
  }catch(e){if(seq===detailSeq)host.textContent='无法读取结果。'+e.message;}
 }
 return {update,poll,refreshHistory};
})();

function update(s){JobView.update(s);}
function resultsStarted(s){JobView.update(s,true);}
function poll(){return JobView.poll();}
function refreshHistory(){return JobView.refreshHistory();}
