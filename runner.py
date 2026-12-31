import hccl
import environment
import selection
import dispatch
import csv, fcntl, json, os, re, shlex, shutil, socket, subprocess, sys, time
from datetime import datetime
from itertools import permutations
from pathlib import Path
from statistics import mean

def idle(text):
    healthy=set(re.findall(r'(?m)^\s*\|\s*(\d+)\s*\|[^|\n]+\|\s*OK\s*\|',text))
    free=set(re.findall(r'No running processes found in NPU\s+(\d+)\b',text))
    busy=set(re.findall(r'(?m)^\s*\|\s*(\d+)\s*\|\s*\d+\s*\|',text))
    return healthy & free - busy

def snapshot():
    x=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30)
    if x.returncode or not x.stdout.strip(): raise ValueError('设备检查失败，停止调度')
    return x.stdout

def save(path,obj):
    tmp=path.with_suffix('.tmp')
    with tmp.open('w') as f:
        json.dump(obj,f,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)

def matrix(out,rows,topo,threshold):
    data={}
    for r in rows:
        if r[2]!='p2p' or r[11]!='PASS': continue
        policy='并发 '+str(r[5].count('+')+1)+' 对' if r[5].startswith('parallel:') else '串行'
        key=(r[3]+' / '+policy,r[8],r[7],r[10])
        data.setdefault(key,{}).setdefault(tuple(r[6].split(',')),[]).append(r[9])
    if not data: return
    ids=sorted({d for r in rows if r[2]=='p2p' for d in r[6].split(',')},key=int)
    from heatmap import render
    render(out,data,ids,topo,threshold)
    with (out/'matrix.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.writer(f)
        w.writerow(['方式','指标','字节','单位','源卡 / 目的卡']+ids)
        for key,values in data.items():
            for src in ids:
                w.writerow([*key,src]+[mean(values[src,d]) if (src,d) in values else '' for d in ids])

def build_jobs(a,plan):
    collective=a.kind=='hccl'
    a.edition=environment.resolve(getattr(a,'edition','auto'))
    if not collective and a.edition=='commercial':
        if a.execution not in ('auto','serial'):
            raise ValueError('商用版仅支持串行，不能使用 native 或 parallel')
        a.execution='serial'
    if collective: jobs=hccl.plan(a)
    elif a.kind=='matrix':
        if not a.devices: raise ValueError('matrix 需要 --devices 8,9,10 或 auto')
        cards=a.devices.split(',')
        if len(set(cards))!=len(cards) or len(cards)<2: raise ValueError('至少两个不同设备')
        from argparse import Namespace
        jobs=[]
        pairs=getattr(a,'pairs',None)
        if pairs is not None:
            # Only explicitly enumerated, disjoint directed links from a single wave.
            members=[card for pair in pairs for card in pair.split(',')]
            if len(members)!=len(cards) or set(members)!=set(cards):
                raise ValueError('复测卡对必须与指定设备完全一致且不共享卡')
        for pair in ([p.split(',') for p in pairs] if pairs else permutations(cards,2)):
            jobs.extend(plan(Namespace(**{**vars(a),'kind':'p2p','pair':','.join(pair)})))
    else: jobs=plan(a)
    return jobs

def checkpoint(ids):
    control=os.getenv('ASCEND_BENCH_CONTROL')
    if not control:
        return
    if not set(ids)<=set(os.getenv('ASCEND_BENCH_SCOPE','').split(',')):
        raise ValueError('实际选卡超出已确认范围')
    path=Path(control)
    marker=path.with_name('paused')
    while path.exists():
        action=path.read_text()
        if action=='pause':
            if not marker.exists():
                marker.touch()
                print('已暂停，等待继续',flush=True)
            time.sleep(.25)
            continue
        marker.unlink(missing_ok=True)
        if action=='stop':
            print('收到停止请求，不再启动后续命令',flush=True)
            raise KeyboardInterrupt
        break


def wait_idle(a,job,ids,out):
    deadline=time.monotonic()+a.wait
    while True:
        checkpoint(ids)
        unknown=hccl.check(a,job,idle) if a.kind=='hccl' else set(ids)-idle(snapshot())
        if not unknown:
            return
        if time.monotonic()>=deadline:
            print('暂停，设备占用、异常或无法确认空闲',unknown,'续测目录',out)
            sys.exit(2)
        time.sleep(min(10,max(0,deadline-time.monotonic())))


def run(a,plan,parse,report):
    mode=a.kind
    previous=mode in ('resume','retry','status')
    yes,dry=a.yes,a.dry_run
    state={}
    if previous:
        if not a.directory: raise ValueError('需要指定结果目录')
        out=Path(a.directory)
        saved=json.loads((out/'task.json').read_text())
        if mode!='status' and saved.get('location'):
            raise ValueError('双 OS 批次请在控制端按原范围复测，不能将同号卡切换到本机')
        if mode!='status' and saved['host']!=socket.gethostname(): raise ValueError('请在原主机续测')
        vars(a).update(saved['args'])
        a.legacy_schedule='scheduler' not in saved
        if 'execution' not in saved['args']:
            a.execution='serial'
            a.legacy=True
        vars(a).pop('developer',None)
        for path in (out/'state').glob('*.json'):
            state[int(path.stem)]=json.loads(path.read_text())
    else:
        if a.directory: raise ValueError('多余的目录参数')
        out=Path(a.output)/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        a.topology=json.loads(Path(a.topology).read_text()) if a.topology else {}
        if not isinstance(a.topology,dict) or not all(isinstance(v,str) for v in a.topology.values()):
            raise ValueError('拓扑文件须为卡对到分类名称的 JSON 对象')
        if a.profile:
            a.warmup,a.repeat={'quick':(0,1),'standard':(2,5),'stable':(5,30)}[a.profile]
        selection.bind(a,selection.Picker(preview=dry))
    if a.warmup<0 or a.wait<0: raise ValueError('预热和等待秒数不能为负')
    collective=a.kind=='hccl'
    jobs=build_jobs(a,plan)
    if previous and json.loads(json.dumps(jobs))!=json.loads((out/'plan.json').read_text())[1]:
        raise ValueError('计划变化，禁止混用不同版本')
    waves=dispatch.waves(a,jobs)
    print(a.edition if not collective else 'HCCL',dispatch.describe(a,jobs))
    total=len(jobs)*a.repeat
    failed={i for i,v in state.items() if v[0][11]=='FAIL'}
    pending=set(range(total))-state.keys()
    print(f'总数 {total} 通过 {len(state)-len(failed)} 失败 {len(failed)} 待测 {len(pending)}')
    if mode=='status': return
    todo=sorted(failed if mode=='retry' else pending)
    if not todo: return
    wanted=set(todo)
    batches=[]
    for turn in range(a.repeat):
        for wave in waves:
            indices=[turn*len(jobs)+i for i in wave]
            if wanted.intersection(indices):
                batches.append(indices)
    todo=[i for indices in batches for i in indices]
    def job(i): return jobs[i%len(jobs)]
    def preview(indices):
        for i in indices: print(i+1,dispatch.preview(a,job(i)))
    preview(todo if dry else todo[:3])
    if dry: return
    checkpoint({d for i in todo for d in job(i)[6]})
    if not collective:
        for name in sorted({environment.tool(*job(i)[:2],a.edition) for i in todo}):
            reason=environment.issue(name)
            if reason: raise ValueError(reason)
    for tool in {job(i)[5][0] for i in todo}|{'npu-smi'}:
        if not shutil.which(tool): raise ValueError('缺少 '+tool)
    if collective:
        busy=hccl.check(a,job(todo[0]),idle)
        print('两端待确认或占用',sorted(busy))
        if busy and not a.wait: sys.exit(2)
    check=snapshot()
    print('目标卡',sorted({d for i in todo for d in job(i)[6]},key=int),'当前健康空闲',sorted(idle(check),key=int))
    if not yes:
        while True:
            ans=input('确认已获使用权，测试增加功耗。y 开始，p 展开，其他退出 > ')
            if ans=='p': preview(todo)
            elif ans=='y': break
            else: return
    if not previous:
        out.mkdir(parents=True,mode=0o700)
        (out/'state').mkdir()
        task=dict(host=socket.gethostname(),args=vars(a),scheduler=2,cann=environment.cann_identity())
        if os.getenv('ASCEND_BENCH_LOCATION'):
            task['location']=json.loads(os.environ['ASCEND_BENCH_LOCATION'])
        save(out/'task.json',task)
        save(out/'plan.json',[vars(a),jobs])
        (out/'environment.txt').write_text(socket.gethostname()+'\n'+check+'\n'+str(os.getenv('ASCEND_HOME_PATH')))
    print('结果目录',out,flush=True)
    lock=(out/'lock').open('a')
    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: raise ValueError('任务已在运行')
    if previous and state!={int(p.stem):json.loads(p.read_text()) for p in (out/'state').glob('*.json')}:
        raise ValueError('任务状态已更新，请重新查询')
    routes_file=out/'routes.json'
    routes=json.loads(routes_file.read_text()) if previous and routes_file.exists() else {}
    warmed=set()
    try:
        for indices in batches:
            i=indices[0]
            k,b,m,g,z,cmd,ids=job(i)
            parallel=len(indices)>1
            if parallel:
                ids={d for j in indices for d in job(j)[6]}
            if any(str(int(x))!=x for x in ids): raise ValueError('设备编号格式错误')
            native=dispatch.native(job(i)) and not getattr(a,'legacy_schedule',False)
            scope=dispatch.group_label('native',ids) if native else g
            prefix=[i+1,i//len(jobs)+1,k,b,m,scope]
            route_key='|'.join((k,b,m,g))
            auto=native and a.execution=='auto'
            index=i%len(jobs)
            for n in range(a.warmup if index not in warmed else 0,-1,-1):
                wait_idle(a,job(i),ids,out)
                if parallel:
                    chunk,error,timing=dispatch.execute(a,out,jobs,indices,n,parse)
                    if n and not error:
                        continue
                    if not error:
                        warmed.add(index)
                    save(out/f'wave-{i}.json',timing)
                    for j,rows in chunk.items():
                        save(out/'state'/f'{j}.json',rows)
                        state[j]=rows
                    break
                fallback=auto and routes.get(route_key,{}).get('method')=='parallel'
                rc=None
                if not fallback:
                    tag=datetime.now().strftime('%H%M%S%f')
                    log=out/f'{i+1:05}-{tag}-warm{n}.log'
                    print(f'[{i+1}/{total}]', '预热' if n else '实测',shlex.join(cmd),flush=True)
                    try:
                        with log.open('x') as f,log.with_suffix('.err').open('w') as err:
                            rc=hccl.execute(a,out,cmd,f,err) if collective else subprocess.run(cmd,stdout=f,stderr=err,timeout=a.timeout).returncode
                        text=log.read_text(errors='replace')
                        if collective or native:
                            diagnostic=text+'\n'+log.with_suffix('.err').read_text(errors='replace')
                        if auto and route_key not in routes and dispatch.unsupported(rc,diagnostic):
                            children=dispatch.singles(job(i))
                            routes[route_key]=dict(method='parallel',rejected=log.name,exit_code=rc,
                                                   commands=[j[5] for j in children])
                            save(routes_file,routes)
                            print('原生设备列表不受支持，重新检查空闲后回退到多进程',g,log.name,flush=True)
                            fallback=True
                        else:
                            if rc: raise ValueError('退出码 '+str(rc))
                            result=hccl.parse(job(i),diagnostic) if collective else parse(job(i),text)
                            if native and route_key not in routes:
                                routes[route_key]=dict(method='native',commands=[cmd])
                                save(routes_file,routes)
                            if n: continue
                            warmed.add(index)
                            rows=[prefix+list(row)+['PASS','',log.name] for row in result]
                            print('PASS',len(rows),result[0])
                    except (ValueError,KeyError,IndexError,TypeError,AttributeError,StopIteration,subprocess.TimeoutExpired,OSError) as e:
                        msg=('预热失败 ' if n else '')+type(e).__name__+' '+str(e)[:200]
                        rows=[prefix+[g,z,'',None,'','FAIL',msg,log.name]]
                        print(msg)
                if fallback:
                    if rc is not None:
                        wait_idle(a,job(i),ids,out)
                    # One logical group and checkpoint, with a separate raw log per device.
                    children=dispatch.singles(job(i))
                    chunk,error,timing=dispatch.execute(a,out,children,list(range(len(children))),n,parse,
                                                        parent=(i+1,i//len(jobs)+1))
                    if n and not error:
                        continue
                    if not error:
                        warmed.add(index)
                    save(out/f'wave-{i}.json',timing)
                    rows=[row for part in chunk.values() for row in part]
                save(out/'state'/f'{i}.json',rows)
                state[i]=rows
                if collective and rc is None: sys.exit(1)
                break
    finally:
        rows=[r for i in sorted(state) for r in state[i]]
        save(out/'rows.json',rows)
        matrix(out,rows,a.topology,a.threshold)
        if rows: report(out,rows)
        lock.close()
    if any(r[11]=='FAIL' for r in rows): sys.exit(1)
