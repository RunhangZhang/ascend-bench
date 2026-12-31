"""Ascend 950PR / MPICH Hydra. Launch from node 0 only."""
import ipaddress, math, os, re, shlex, subprocess
from pathlib import Path

OPS='all_reduce reduce_scatter reduce_scatterv reduce all_gather all_gatherv alltoall alltoallv alltoallvc broadcast scatter'.split()
MODES=['default','aiv','ccu_sched','aicpu_ts']
ENV=dict(HCCL_SOCKET_FAMILY='AF_INET',HCCL_HOST_SOCKET_PORT_RANGE='auto',
         HCCL_DFS_CONFIG='task_exception:off',HCCL_CONNECT_TIMEOUT='120',
         HCCL_EXEC_TIMEOUT='200',ASCEND_GLOBAL_EVENT_ENABLE='1',
         ASCEND_GLOBAL_LOG_LEVEL='3',HCCL_BUFFSIZE='2048',HCCL_TEST_PROFILING='0')

def arguments(p):
    from diagnostics import discover
    _, mpi, root = discover()
    p.add_argument('--ranks',type=int,choices=[2,4,8,16,32])
    p.add_argument('--dtype',default='fp32')
    p.add_argument('--iters',type=int)
    p.add_argument('--warmup-iters',type=int)
    p.add_argument('--hosts',default=os.getenv('BENCH_HOSTS',''))
    p.add_argument('--nic',default=os.getenv('BENCH_NIC',''))
    p.add_argument('--mode',default='default')
    p.add_argument('--op',default='all_reduce')
    p.add_argument('--hccl-dir',default=str(root))
    p.add_argument('--mpi-home',default=str(mpi))

def menu(a,choose):
    while True:
        rank=input('HCCL  [1] 单机16卡  [2] 双机32卡  [3] 2卡  [4] 4卡  [5] 8卡  [Q] 退出 > ').lower()
        if rank=='q': raise SystemExit
        if rank not in '12345' or len(rank)!=1: continue
        a.ranks=[16,32,2,4,8][int(rank)-1]
        a.devices = None
        if a.ranks<16:
            a.devices=input('明确指定物理卡号，逗号分隔 > ').strip()
        a.dtype=input('数据类型 fp32/fp16/bf16，逗号多选，默认 fp32 > ').strip() or 'fp32'
        for field,title in [('warmup_iters','内部预热'),('iters','内部迭代')]:
            n=input(title+'次数，回车沿用工具默认 > ').strip()
            setattr(a,field,int(n) if n else None)
        a.hosts=input('按节点顺序输入 IPv4，逗号分隔，单机可回车使用本机 > ').strip() or a.hosts
        a.nic=input('通信网卡或前缀（回车沿用配置） > ').strip() or a.nic
        a.mode=choose('HCCL 模式（CCU 选 ccu_sched）',MODES)
        if not a.mode: continue
        a.op=choose('集合算子',OPS)
        if not a.op: continue
        a.size=input('大小如 4KB、1KB:1GB 或回车跑完整阶梯 > ').strip() or 'all'
        a.kind='hccl'
        return

def select(val,allowed):
    items=list(dict.fromkeys(val.lower().split(',')))
    if items==['all']: return allowed
    if not set(items)<=set(allowed): raise ValueError('可选值 '+','.join(allowed))
    return items

def sizes(s):
    parts=('1KB:1GB' if s=='all' else s).lower().split(':')
    def number(x):
        m=re.fullmatch(r'([1-9]\d*)([kmg]?)(?:i?b)?',x)
        if not m: raise ValueError('数据量格式为 4KB 或 1KB:1GB')
        return int(m[1])*1024**['','k','m','g'].index(m[2])
    lo,hi=number(parts[0]),number(parts[-1])
    if len(parts)>2 or not 1024<=lo<=hi<=2**30 or lo&(lo-1) or hi&(hi-1):
        raise ValueError('只支持 1KB 至 1GB 的 2 次幂档位')
    return [1<<i for i in range(lo.bit_length()-1,hi.bit_length())]

def plan(a):
    if a.ranks not in (2,4,8,16,32):
        raise ValueError('请指定 --ranks 2/4/8/16/32')
    if a.cards!=16 or a.pair!='2,3' or a.backend!='all' or a.metric!='all':
        raise ValueError('HCCL 请用 --ranks、--devices、--op 和 --mode')
    if a.ranks<16 and not a.devices:
        raise ValueError('小卡组必须明确指定 --devices')
    if a.ranks>=16 and a.devices:
        raise ValueError('整机和双机模式不可指定局部卡组')
    ids = a.devices.split(',') if a.devices else list(map(str,range(16)))
    if len(ids)!=min(16,a.ranks) or len(set(ids))!=len(ids) or not set(ids)<=set(map(str,range(16))):
        raise ValueError('卡号要求 0–15，数量须与 ranks 一致且不重复')
    if not a.hosts and a.ranks!=32: a.hosts='127.0.0.1'
    hosts=a.hosts.split(',')
    if len(set(hosts))!=len(hosts) or len(hosts)!=(2 if a.ranks==32 else 1):
        raise ValueError('每台主机提供一个不同 IPv4，第一项为当前主机')
    for host in hosts:
        ip=ipaddress.IPv4Address(host)
        if ip.is_unspecified or ip.is_multicast or (a.ranks==32 and ip.is_loopback):
            raise ValueError('节点地址无效')
    if not a.nic: a.nic='enp' if a.ranks==32 else 'enp23s0u2u4c2'
    if not re.fullmatch('[a-zA-Z0-9_.-]+',a.nic): raise ValueError('网卡名无效')
    if not all(re.fullmatch(r'/[a-zA-Z0-9_./+-]+',d) for d in (a.hccl_dir,a.mpi_home)): raise ValueError('工具路径必须是无空格的绝对路径')
    if not all(Path(d).is_absolute() for d in [a.hccl_dir,a.mpi_home]): raise ValueError('请使用绝对路径')
    steps=sizes(a.size)
    modes=select(','.join('ccu_sched' if v=='ccu' else v for v in a.mode.lower().split(',')),MODES)
    dtypes=select(','.join('bfp16' if v=='bf16' else v for v in getattr(a,'dtype','fp32').lower().split(',')),
                  ['fp32','fp16','bfp16'])
    iters=getattr(a,'iters',None)
    warm=getattr(a,'warmup_iters',None)
    if iters is not None and not 1<=iters<=100000:
        raise ValueError('内部迭代次数为 1–100000')
    if warm is not None and not 0<=warm<=100000:
        raise ValueError('内部预热次数为 0–100000')
    if ids!=sorted(ids,key=int):
        raise ValueError('设备号必须按升序列出')
    jobs=[]
    for op in select(a.op,OPS):
        for dtype in dtypes:
            group=f'{a.ranks}P {dtype}'
            if a.devices:
                group+=' NPU='+a.devices
            if iters is not None:
                group+=f' n={iters}'
            if warm is not None:
                group+=f' w={warm}'
            for mode in modes:
                cmd=[str(Path(a.mpi_home)/'bin/mpirun')]
                if a.ranks==32:
                    cmd+=['-envall']
                elif a.devices:
                    cmd+=['-genv','ASCEND_RT_VISIBLE_DEVICES',a.devices]
                cmd+=['-wdir',a.hccl_dir,'-f','hostfile','-n',str(a.ranks),str(Path(a.hccl_dir)/'bin'/(op+'_test')),
                      '-b',str(steps[0]),'-e',str(steps[-1]),'-f','2','-d',dtype,'-p',str(len(ids)),'-a',mode]
                if iters is not None:
                    cmd+=['-n',str(iters)]
                if warm is not None:
                    cmd+=['-w',str(warm)]
                if op in ('reduce','broadcast','scatter'):
                    cmd+=['-r','0']
                jobs.append(('hccl',mode,op,group,a.size,cmd,ids))
    if not getattr(a,'quiet',False):
        print('HCCL 节点',a.hosts,'每机物理卡',','.join(ids),'网卡',a.nic,'每项',len(steps),'档')
    return jobs

def parse(job,text):
    err=re.search(r'(?im)^.*(?:retcode\s*:\s*(?!0\b)\d+|execute failed|execvp error|error while loading|BAD TERMINATION|\bMPI_ABORT\b|\[FAIL\]).*$',text)
    if err: raise ValueError(err[0][:180])
    if len(job)>5:
        options=job[5][job[5].index('-n')+3:]
        for flag,key in [('-n','iters'),('-w','warmup_iters')]:
            if flag in options:
                values=re.findall(r'\b'+key+r'\s+is\s+(\d+)',text)
                if not values or any(int(v)!=int(options[options.index(flag)+1]) for v in values):
                    raise ValueError(key+' 输出缺失或不符')
    found={}
    for line in text.splitlines():
        if not re.match(r'^\s*\d+\s*\|',line): continue
        fields=[x.strip() for x in line.strip().rstrip('|').split('|')]
        if len(fields)!=4 or fields[3].lower()!='success': raise ValueError('校验失败 '+line[:100])
        z=int(fields[0])
        if z in found: raise ValueError('档位重复')
        vals=list(map(float,fields[1:3]))
        if any(not math.isfinite(x) or x<=0 for x in vals): raise ValueError('耗时或带宽无效')
        found[z]=vals
    expected=sizes(job[4])
    if sorted(found)!=expected: raise ValueError(f'档位不符，预期 {len(expected)}，实际 {len(found)}')
    return [(job[3],z,metric,found[z][i],unit) for z in expected
            for i,(metric,unit) in enumerate([('时延','us'),('算法带宽','GB/s')])]

def probe(host):
    # Single read-only probe. Distinct local identities and identical binaries required.
    script="""set -e
hostname
cat /proc/sys/kernel/random/boot_id
ip -o -4 addr show
echo __SUM__
test -x "$1"
sha256sum "$1"
echo __NPU__
npu-smi info
"""
    def call(binary):
        cmd=['bash','-c',script,'bench',binary]
        if host: cmd=['ssh','-oBatchMode=yes','-oConnectTimeout=8','-oStrictHostKeyChecking=yes',host,shlex.join(cmd)]
        r=subprocess.run(cmd,text=True,capture_output=True,timeout=35)
        if r.returncode: raise ValueError('节点检查失败 '+(host or '本机')+' '+r.stderr[:160])
        head,_,tail=r.stdout.partition('__SUM__')
        digest,_,status=tail.partition('__NPU__')
        lines=head.splitlines()
        if len(lines)<3 or not status or not re.fullmatch('[0-9a-f]{64}',digest.strip()[:64]): raise ValueError('节点检查输出不完整')
        return lines[1],head,digest.strip()[:64],status
    return call

def validate_mask(a):
    if os.environ.get('HCCL_TEST_USE_DEVS'):
        raise ValueError('检测到 HCCL_TEST_USE_DEVS，避免与可见卡映射冲突')
    inherited=os.environ.get('ASCEND_RT_VISIBLE_DEVICES')
    target=a.devices or ','.join(map(str,range(16)))
    if inherited is not None and not set(target.split(','))<=set(inherited.split(',')):
        raise ValueError('任务超出当前 ASCEND_RT_VISIBLE_DEVICES 范围')

def check(a,job,idle):
    validate_mask(a)
    seen=set(); hashes=set(); blocked=set()
    for i,host in enumerate(a.hosts.split(',')):
        ident,head,digest,status=probe(host if i else None)(job[5][job[5].index('-n')+2])
        if ident in seen: raise ValueError('两节点指向同一台主机')
        seen.add(ident); hashes.add(digest)
        if not re.search(r'\binet '+re.escape(host)+'/',head): raise ValueError('节点地址与实际机器不符 '+host)
        if not re.search(r'(?m)^\d+: '+re.escape(a.nic)+r'\S*\s+inet ',head): raise ValueError('网卡前缀无匹配 '+host)
        blocked.update(host+'/'+d for d in set(job[6])-idle(status))
    if len(hashes)!=1: raise ValueError('双机测试二进制校验不一致')
    return blocked

def execute(a,out,cmd,f,err):
    validate_mask(a)
    slots=min(a.ranks,16)
    if a.ranks<16:
        if not a.devices or len(set(a.devices.split(',')))!=slots or cmd[1:4]!=['-genv','ASCEND_RT_VISIBLE_DEVICES',a.devices]:
            raise ValueError('小卡组与 MPI 可见设备不一致')
        if int(cmd[cmd.index('-n')+1])!=slots or int(cmd[cmd.index('-p')+1])!=slots:
            raise ValueError('MPI 进程数或每机卡数不一致')
    env=os.environ.copy()
    env.update(ENV,HCCL_SOCKET_IFNAME=a.nic,ASCEND_DIR=str(Path(a.hccl_dir).parents[1])+'/',
               MPI_HOME=a.mpi_home,LD_LIBRARY_PATH=a.mpi_home+'/lib:'+env.get('LD_LIBRARY_PATH',''),
               PATH=a.mpi_home+'/bin:'+env['PATH'])
    if a.ranks!=32: env['ASCEND_RT_VISIBLE_DEVICES']=a.devices or ','.join(map(str,range(16)))
    else: env.pop('ASCEND_RT_VISIBLE_DEVICES',None)
    path=out/'hostfile'
    path.write_text(''.join(h+f':{slots}\n' for h in a.hosts.split(',')))
    if a.ranks==32 and 'ASCEND_PROCESS_LOG_PATH' in env: env.pop('ASCEND_PROCESS_LOG_PATH')
    env['MPIEXEC_TIMEOUT']=str(a.timeout)
    return subprocess.run(cmd,cwd=out,env=env,stdout=f,stderr=err,timeout=a.timeout+30).returncode
