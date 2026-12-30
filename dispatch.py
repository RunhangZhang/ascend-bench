"""Group comparable commands without sharing cards across workers."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from statistics import mean, pstdev
import subprocess
import re
import shlex
import threading
import time

MODES=('auto','serial','parallel','native')


def partition(groups,limit):
    if limit is not None and (type(limit)!=int or not 1<=limit<=256):
        raise ValueError('concurrency 需要 1–256')
    result=[]
    for group in groups:
        ids=group.split(',')
        if len(ids)!=len(set(ids)):
            raise ValueError('设备编号重复 '+group)
        width=limit or len(ids)
        result.extend(','.join(ids[i:i+width]) for i in range(0,len(ids),width))
    return list(dict.fromkeys(result))


def waves(a,jobs):
    mode=getattr(a,'execution','serial')
    limit=getattr(a,'concurrency',None)
    if mode not in MODES or (limit is not None and (type(limit)!=int or not 1<=limit<=256)):
        raise ValueError('execution 或 concurrency 无效')
    if mode=='parallel' and limit==1:
        raise ValueError('parallel 至少需要两个并发命令')
    if mode=='native' and any(j[0] not in ('hccl','h2d','d2h','flops') for j in jobs):
        raise ValueError('native 仅用于 H2D、D2H、算力和 HCCL')
    if mode=='parallel' and a.kind in ('p2p','hccl'):
        raise ValueError('单卡对或 HCCL 请使用 auto')
    grouped=mode=='auto' and a.kind!='matrix' and not getattr(a,'legacy_schedule',False)
    if grouped or mode in ('serial','native') or a.kind in ('p2p','hccl') or limit==1:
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
                if len(wave)>=(limit or 256) or used.intersection(ids) or (wave and jobs[i][1]=='ubmem' and mode=='auto' and jobs[i][0]!='p2p' and jobs[i][2]=='bw'):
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
    return j[0] in ('h2d','d2h','flops') and len(j[6])>1


def group_label(mode,ids):
    return mode+':'+ '+'.join(sorted(ids,key=int))


def members(group):
    return group.split(':',1)[1].split('+') if group.startswith(('native:','parallel:')) else []


def method(kind,group):
    if kind=='hccl':
        return '集合通信'
    if group.startswith('native:') or (kind in ('h2d','d2h','flops') and ',' in group and ':' not in group):
        return '原生多卡'
    return '多进程并发' if group.startswith('parallel:') else '串行'


def singles(job):
    k,b,m,g,z,cmd,ids=job
    result=[]
    for card in ids:
        child=cmd.copy()
        child[child.index('-d')+1]=card
        result.append((k,b,m,card,z,child,[card]))
    return result


def preview(a,job):
    text=shlex.join(job[5])
    if native(job) and a.execution=='auto' and not getattr(a,'legacy_schedule',False):
        text+='\n  仅设备列表不支持时改用多进程\n    '+'\n    '.join(shlex.join(j[5]) for j in singles(job))
    return text


def unsupported(rc,text):
    """Only recognize device-list argument rejection, never general execution errors."""
    # A partial measurement is a failed test, even if accompanied by a warning.
    if re.search(r'(?im)^\s*(?:Device\s+\d+:|\d+\s+\d+\s+\d|\{)|"(?:Latency|device_id|computing_power)"\s*:',text):
        return False
    text=re.split(r'(?im)^\s*usage[: ]',text,maxsplit=1)[0]
    if rc is None or rc<0 or rc in (124,126,127,137) or re.search(r'busy|occupied|timeout|timed out|permission|denied|unavailable|out of memory|占用|超时|权限',text,re.I):
        return False
    devices=r'(?:multi[ -]?devices?|multiple devices|device (?:id )?list|comma[- ]separated device(?: ids?)?|多卡|多设备|设备列表)'
    refusal=r'(?:not support(?:ed)?|unsupported|not allowed|not valid|invalid|不支持)'
    for line in text.lower().splitlines():
        if "failed to check 'device' option, the value of device is invalid" in line:
            return True
        if re.search(rf'{refusal}\s*(?:a |the )?{devices}',line):
            return True
        if re.search(rf'{devices}(?: mode| testing| tests?)?\s*[:=]?\s*(?:[0-9,]+\s*)?(?:is |are )?{refusal}',line):
            return True
        if re.search(r'only (?:a )?single device (?:id )?is supported|only supports? (?:a )?single device',line):
            return True
    return False


def label(jobs,w):
    return 'parallel:'+ '+'.join(sorted((jobs[i][3] for i in w),key=lambda s:tuple(map(int,s.split(',')))))


def describe(a,jobs):
    groups=waves(a,jobs)
    peak=max(map(len,groups))
    if any(native(j) for j in jobs) and a.execution=='auto' and not getattr(a,'legacy_schedule',False):
        return f'auto · 原生优先 · 每轮 {len(groups)} 批 · 回退最多 {max(len(j[6]) for j in jobs)} 个进程'
    policy='多进程并发' if peak>1 else '原生' if any(native(j) or j[0]=='hccl' for j in jobs) else '串行'
    return f'{a.execution} · {policy} · 每轮 {len(groups)} 批 · 最大同时 {peak} 条命令'


def execute(a,out,jobs,indices,n,parse,parent=None):
    barrier=threading.Barrier(len(indices),timeout=30)
    tag=datetime.now().strftime('%H%M%S%f')
    group=label(jobs,[i%len(jobs) for i in indices])

    def worker(i):
        job=jobs[i%len(jobs)]
        seq=str(i+1).zfill(5) if parent is None else f'{parent[0]:05}-card{job[3]}'
        log=out/f'{seq}-{tag}-warm{n}.log'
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
        prefix=[*(parent or (i+1,i//len(jobs)+1)),k,b,m,group]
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
        if r[11]=='PASS' and members(r[5]):
            groups[tuple(r[1:6]+r[7:9]+[r[10]])].append(r)
    table=[['轮次','类型','方式','指标','并发组','字节或精度','项目','单位','参与命令','均值','最低','最高','CV(%)','实测方式','同组求和估计','命令共同窗口(ms)']]
    for key,items in groups.items():
        cards=members(key[4])
        if sorted(x[6] for x in items)!=sorted(cards):
            continue
        vals=[x[9] for x in items]
        total=sum(vals) if key[3] in ('bw','flops') else None
        table.append([*key,1 if key[4].startswith('native:') else len(vals),mean(vals),min(vals),max(vals),100*pstdev(vals)/mean(vals),
                      method(key[1],key[4]),total,(times or {}).get(items[0][13])])
    return table


def scoped_jobs(a,jobs):
    labels=scopes(a,jobs)
    return [(*j[:3],labels.get(i,j[3]),*j[4:]) for i,j in enumerate(jobs)]


def scopes(a,jobs):
    result={i:group_label('native',job[6]) for i,job in enumerate(jobs) if native(job)}
    for wave in waves(a,jobs):
        if len(wave)>1:
            key=label(jobs,wave)
            result.update(dict.fromkeys(wave,key))
    return result


def retention(accepted):
    table=[['类型','方式','指标','并发组','字节或精度','项目','单位','实测方式','并发各卡均值之和(估计)','串行参考和','保持率(%)']]
    seen=set()
    for k,b,m,g,d,z,item,u in sorted(accepted):
        key=(k,b,m,g,z,item,u)
        if key in seen or not members(g) or m not in ('bw','flops'):
            continue
        seen.add(key)
        cards=members(g)
        simultaneous=[accepted.get((k,b,m,g,x,z,item,u)) for x in cards]
        reference=[accepted.get((k,b,m,x,x,z,item,u)) for x in cards]
        if all(simultaneous):
            total=sum(simultaneous)
            base=sum(reference) if all(reference) else None
            table.append([*key,method(k,g),total,base,100*total/base if base else None])
    return table
