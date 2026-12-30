"""Group comparable commands without sharing cards across workers."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from statistics import mean, pstdev
import subprocess
import threading
import time

MODES=('auto','serial','parallel','native')


def waves(a,jobs):
    mode=getattr(a,'execution','serial')
    limit=getattr(a,'concurrency',None)
    if mode not in MODES or (limit is not None and (type(limit)!=int or not 1<=limit<=256)):
        raise ValueError('execution 或 concurrency 无效')
    if mode=='parallel' and limit==1:
        raise ValueError('parallel 至少需要两个并发命令')
    if mode=='native' and any(j[0]!='hccl' and not native(j) for j in jobs):
        raise ValueError('native 仅用于 HCCL 或 UBMEM 主机传输带宽')
    if mode=='parallel' and a.kind in ('p2p','hccl'):
        raise ValueError('单卡对或 HCCL 请使用 auto')
    if mode in ('serial','native') or a.kind in ('p2p','hccl') or limit==1:
        return [[i] for i in range(len(jobs))]
    groups=defaultdict(list)
    for i,j in enumerate(jobs):
        groups[j[:3]+(j[4],)].append(i)
    result=[]
    for indices in groups.values():
        while indices:
            used=set()
            wave=[]
            rest=[]
            for i in indices:
                ids=jobs[i][6]
                if len(wave)>=(limit or 256) or used.intersection(ids) or (wave and native(jobs[i]) and mode=='auto'):
                    rest.append(i)
                else:
                    wave.append(i)
                    used.update(ids)
            result.append(wave)
            indices=rest
    if mode=='parallel' and not any(len(w)>1 for w in result):
        raise ValueError('无可并行的独立命令，请选择多卡或使用 auto')
    return result


def native(j):
    return j[0] in ('h2d','d2h') and j[1:3]==('ubmem','bw')


def label(jobs,w):
    return 'parallel:'+ '+'.join(sorted((jobs[i][3] for i in w),key=lambda s:tuple(map(int,s.split(',')))))


def describe(a,jobs):
    groups=waves(a,jobs)
    peak=max(map(len,groups))
    policy='并发' if peak>1 else '原生' if any(len(j[6])>1 and native(j) or j[0]=='hccl' for j in jobs) else '串行'
    return f'{a.execution} · {policy} · 每轮 {len(groups)} 批 · 最大同时 {peak} 条命令'


def execute(a,out,jobs,indices,n,parse):
    barrier=threading.Barrier(len(indices),timeout=30)
    tag=datetime.now().strftime('%H%M%S%f')
    group=label(jobs,[i%len(jobs) for i in indices])

    def worker(i):
        job=jobs[i%len(jobs)]
        log=out/f'{i+1:05}-{tag}-warm{n}.log'
        with log.open('x') as f,log.with_suffix('.err').open('w') as err:
            barrier.wait()
            start=time.monotonic_ns()
            try:
                rc=subprocess.run(job[5],stdout=f,stderr=err,timeout=a.timeout).returncode
                end=time.monotonic_ns()
                if rc:
                    raise ValueError('退出码 '+str(rc))
                values=parse(job,log.read_text(errors='replace'))
                if len({(r[0],r[1],r[2],r[4]) for r in values})!=len(values):
                    raise ValueError('结果重复')
                return log.name,start,end,values,''
            except (ValueError,KeyError,IndexError,TypeError,AttributeError,StopIteration,subprocess.TimeoutExpired,OSError) as exc:
                return log.name,start,time.monotonic_ns(),[],str(exc)[:200]

    print('预热' if n else '实测',group,jobs[indices[0]%len(jobs)][4],flush=True)
    with ThreadPoolExecutor(max_workers=len(indices)) as pool:
        results=list(pool.map(worker,indices))
    overlap=min(x[2] for x in results)-max(x[1] for x in results)
    error=next((r[4] or '命令失败' for r in results if not r[3]),'')
    if not error and len({frozenset((r[1],r[2],r[4]) for r in values) for _,_,_,values,_ in results})!=1:
        error='并发组返回档位不一致'
    if overlap<=0 and not error:
        error='未检测到共同命令时间窗口'
    rows={}
    for i,(log,start,end,values,reason) in zip(indices,results):
        k,b,m,g,z=jobs[i%len(jobs)][:5]
        prefix=[i+1,i//len(jobs)+1,k,b,m,group]
        if error:
            msg=('预热失败 ' if n else '')+(reason or '同组无效 '+error)
            rows[i]=[prefix+[g,z,'',None,'','FAIL',msg,log]]
        else:
            rows[i]=[prefix+list(row)+['PASS','',log] for row in values]
    if error:
        print(group,error)
    return rows,error,dict(group=group,overlap_ms=max(0,overlap)/1e6,
                           intervals={r[0]:[r[1],r[2]] for r in results})


def summary(rows,times=None):
    groups=defaultdict(list)
    for r in rows:
        if r[11]=='PASS' and r[5].startswith('parallel:'):
            groups[tuple(r[1:6]+r[7:9]+[r[10]])].append(r)
    table=[['轮次','类型','方式','指标','并发组','字节或精度','项目','单位','参与命令','均值','最低','最高','CV(%)','同组求和估计','命令共同窗口(ms)']]
    for key,items in groups.items():
        members=key[4][9:].split('+')
        if sorted(x[6] for x in items)!=sorted(members):
            continue
        vals=[x[9] for x in items]
        total=sum(vals) if key[3] in ('bw','flops') else None
        table.append([*key,len(vals),mean(vals),min(vals),max(vals),100*pstdev(vals)/mean(vals),
                      total,(times or {}).get(items[0][13])])
    return table


def scoped_jobs(a,jobs):
    labels=scopes(a,jobs)
    return [(*j[:3],labels.get(i,j[3]),*j[4:]) for i,j in enumerate(jobs)]


def scopes(a,jobs):
    result={}
    for wave in waves(a,jobs):
        if len(wave)>1:
            key=label(jobs,wave)
            result.update(dict.fromkeys(wave,key))
    return result


def retention(accepted):
    table=[['类型','方式','指标','并发组','字节或精度','项目','单位','并发各卡均值之和(估计)','串行参考和','保持率(%)']]
    seen=set()
    for k,b,m,g,d,z,item,u in sorted(accepted):
        key=(k,b,m,g,z,item,u)
        if key in seen or not g.startswith('parallel:') or m not in ('bw','flops'):
            continue
        seen.add(key)
        members=g[9:].split('+')
        simultaneous=[accepted.get((k,b,m,g,x,z,item,u)) for x in members]
        reference=[accepted.get((k,b,m,x,x,z,item,u)) for x in members]
        if all(simultaneous):
            total=sum(simultaneous)
            base=sum(reference) if all(reference) else None
            table.append([*key,total,base,100*total/base if base else None])
    return table
