'use strict';
// Both local and registered sites use the server's HCCL vocabulary. A range is
// one MPI invocation per operator/mode, with multiple rows in its output.
window.HcclForm=(()=>{
 const labels={default:'Default',aiv:'AIV',ccu_sched:'CCU',aicpu_ts:'AICPU TS'};
 const active=()=>!yamlMode&&!sceneMode&&$('kind').value==='hccl';
 const chosen=id=>Array.from($(id).querySelectorAll('input:checked'),el=>el.value);
 const setGroup=(id,values)=>{
  for(const input of $(id).querySelectorAll('input'))input.checked=values.includes(input.value);
 };
 const selection=(keys,all)=>keys.length===all.length?'all':keys.length===1?keys[0]:keys;
 const units=['B','KB','MB','GB'];
 function label(bytes){
  let i=0;
  while(bytes>=1024){bytes/=1024;i++;}
  return bytes+units[i];
 }
 function group(id,keys,names,description){
  $(id).replaceChildren(...keys.map(key=>{
   const el=document.createElement('label'),input=document.createElement('input');
   input.type='checkbox';input.value=key;input.checked=false;
   input.name=id;
   el.title=description(key);
   el.append(input,document.createTextNode(names[key]||key));
   return el;
  }));
 }
 function toggleAll(id,all){
  const clear=chosen(id).length===all.length;
  setGroup(id,clear?[]:all);
  if(clear&&id==='hcclOps')showOps(true);
  invalidate();
 }
 function showOps(open){
  $('hcclOps').hidden=!open;
  $('hcclOpToggle').setAttribute('aria-expanded',String(open));
  $('hcclOpToggle').lastElementChild.textContent=open?'收起算子 ‹':'选择算子 ›';
 }
 function setSize(lo,hi=lo){
  $('hcclFrom').value=lo;$('hcclTo').value=hi;
  $('hcclTo').hidden=hi===lo;
 }
 function setRange(){
  const lo=$('hcclFrom'),hi=$('hcclTo');
  if(lo.selectedIndex===lo.options.length-1)return allSizes();
  if(hi.selectedIndex<=lo.selectedIndex)hi.selectedIndex=hi.options.length-1;
  hi.hidden=false;
 }
 function allSizes(){
  const sizes=settings.hccl.sizes;
  setSize(label(sizes[0]),label(sizes[sizes.length-1]));
 }
 function reset(full=false){
  setGroup('hcclModes',full?settings.hccl.modes:[settings.defaults.hccl[0]]);
  setGroup('hcclOps',full?settings.hccl.ops:['all_reduce']);
  if(full)allSizes();else setSize(settings.defaults.hccl[1]);
  $('dtype').value='fp32';showOps(false);
 }
 function preset(full){
  reset(full);
  $('level').value='quick';$('level').onchange();
 }
 function init(){
  const {ops,modes,sizes}=settings.hccl;
  group('hcclModes',modes,labels,key=>'-a '+key);
  group('hcclOps',ops,{},key=>settings.operations[key]);
  list('hcclFrom',sizes.map(label));list('hcclTo',sizes.map(label));
  $('hcclOpToggle').onclick=()=>showOps($('hcclOps').hidden);
  $('hcclFull').onclick=()=>preset(true);
  $('hcclSingle').onclick=()=>preset(false);
  $('hcclAllModes').onclick=()=>toggleAll('hcclModes',modes);
  $('hcclAllOps').onclick=()=>toggleAll('hcclOps',ops);
  $('hcclPair').onclick=()=>{setGroup('hcclModes',['aiv','ccu_sched']);invalidate();};
  $('hcclFixed').onclick=()=>{$('hcclTo').hidden=true;invalidate();};
  $('hcclRange').onclick=()=>{setRange();invalidate();};
  $('hcclAllSizes').onclick=()=>{allSizes();invalidate();};
  $('collectiveMode').oninput=ev=>{
   if(ev.target===$('hcclFrom')&&!$('hcclTo').hidden)setRange();
   invalidate();
  };
  reset();
 }
 function read(){
  const ops=chosen('hcclOps'),modes=chosen('hcclModes');
  const from=$('hcclFrom'),to=$('hcclTo'),range=!to.hidden;
  const steps=range?to.selectedIndex-from.selectedIndex+1:1;
  const size=from.value+(range?':'+to.value:'');
  return {ops,modes,steps,size,dtype:$('dtype').value};
 }
 function task(){
  const {ops,modes,steps,size,dtype}=read();
  if(!modes.length)throw Error('请至少选择一种 HCCL 展开方式。');
  if(!ops.length)throw Error('请至少选择一个 HCCL 算子。');
  if(!$('hcclFrom').value)throw Error('请选择 HCCL 数据量。');
  if(!$('hcclTo').hidden&&steps<2)throw Error('阶梯结束数据量必须大于起始数据量。');
  return {op:selection(ops,settings.hccl.ops),mode:selection(modes,settings.hccl.modes),dtype,size,execution:'auto'};
 }
 function restore(t){
  const values=(v,keys)=>v==='all'?keys:Array.isArray(v)?v:String(v).split(',');
  setGroup('hcclOps',values(t.op,settings.hccl.ops));
  setGroup('hcclModes',values(t.mode,settings.hccl.modes).map(v=>v==='ccu'?'ccu_sched':v));
  $('dtype').value=t.dtype;
  if(t.size==='all')allSizes();else setSize(...String(t.size).split(':'));
 }
 function layout(){
  const on=active();
  $('collectiveMode').hidden=$('hcclPresets').hidden=!on;
  if(!on)return;
  const {ops,modes,steps,size,dtype}=read(),spec=settings.hccl;
  const rank=Dual.active()?Dual.count():selected().length;
  const standard=rank===16||rank===32;
  const full=ops.length===spec.ops.length&&modes.length===spec.modes.length&&steps===spec.sizes.length&&
   dtype==='fp32'&&Number($('repeat').value)===1&&Number($('warmup').value)===0;
  const preset=standard?'银河 PR 全测':'当前卡组全测';
  $('hcclFull').textContent=(full?'✓ ':'')+preset;
  $('hcclFull').title='保留所选卡组，使用所有算子与展开方式、完整阶梯、FP32、快速档。仅更新计划。';
  $('hcclFull').disabled=full;
  $('hcclSingle').title='保留卡组，恢复 AIV、AllReduce、FP32、4 KB、快速档';
  for(const [id,what,all] of [['hcclAllModes','展开方式',modes.length===spec.modes.length],
                               ['hcclAllOps','算子',ops.length===spec.ops.length]]){
   const action=all?'清空':'全选';
   $(id).textContent=action;$(id).setAttribute('aria-label',action+what);
  }
  $('hcclOpCount').textContent=ops.length+' / '+spec.ops.length;
  const names=ops.length===spec.ops.length?'全部 '+ops.length+' 个算子':ops.slice(0,2).join('、')+(ops.length>2?' 等 '+ops.length+' 个':'');
  $('hcclOpNames').textContent=names||'请选择算子';
  $('hcclOpNames').title=ops.join('、');
  const from=$('hcclFrom'),to=$('hcclTo'),range=!to.hidden;
  $('hcclArrow').hidden=!range;
  from.setAttribute('aria-label',range?'起始数据量':'单档数据量');
  from.lastElementChild.disabled=range;
  for(const option of to.options)option.disabled=option.index<=from.selectedIndex;
  mark($('hcclRange'),range);mark($('hcclFixed'),!range);
  $('hcclSizeCount').textContent=range?steps+' 档 · 逐档翻倍':'';
  $('hcclAllSizes').textContent='完整阶梯 · '+spec.sizes.length+' 档';
  $('hcclPresetHint').textContent=standard?
   (full?'已选全部组合。切换通信规模可沿用参数，16 卡和 32 卡需分批启动。':''):
   '银河 PR 的标准规模为 16 卡或 32 卡。当前卡组全测仅使用所选卡。';
  const modeText=modes.length===spec.modes.length?modes.length+' 种展开方式':modes.map(m=>labels[m]||m).join(' + ');
  const opText=ops.length===1?ops[0]:ops.length+' 个算子';
  const description=ops.length===1?ops[0]+' · '+settings.operations[ops[0]]:
   ops.length===spec.ops.length?'全部 '+ops.length+' 个集合算子':ops.join('、');
  return {dispatch:(modeText||'请选择展开方式')+' · '+opText,
          summary:[dtype.toUpperCase(),size,modeText,opText].filter(Boolean).join(' · '),
          description:!ops.length?'请选择算子':[full?preset:description,dtype.toUpperCase(),size.replace(':',' – ')].join(' · ')};
 }
 function planned(plan){
  const {steps}=read();
  const count=plan.total*steps;
  return plan.total+' 次正式打流 × '+steps+' 档 · '+count.toLocaleString('zh-CN')+' 个测量点';
 }
 return {init,active,layout,task,reset,restore,planned};
})();
