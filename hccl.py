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
    p.add_argument('--ranks',type=int,choices=[16,32])
    p.add_argument('--hosts',default=os.getenv('BENCH_HOSTS',''))
    p.add_argument('--nic',default=os.getenv('BENCH_NIC',''))
    p.add_argument('--mode',default='default')
    p.add_argument('--op',default='all_reduce')
    p.add_argument('--hccl-dir',default=os.getenv('BENCH_HCCL_DIR','/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test'))
    p.add_argument('--mpi-home',default=os.getenv('BENCH_MPI_HOME','/usr/local/mpich'))

def menu(a,choose):
    while True:
        rank=input('HCCL  [1] 单机16卡  [2] 双机32卡  [Q] 退出 > ').lower()
        if rank=='q': raise SystemExit
        if rank not in ('1','2'): continue
        a.ranks=16*int(rank)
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
    if a.ranks not in (16,32): raise ValueError('请明确 --ranks 16 或 32')
    if a.devices or a.cards!=16 or a.pair!='2,3' or a.backend!='all' or a.metric!='all':
        raise ValueError('HCCL 固定每机16卡，请用 --ranks、--op 和 --mode')
    if not a.hosts and a.ranks==16: a.hosts='127.0.0.1'
    hosts=a.hosts.split(',')
    if len(set(hosts))!=a.ranks//16 or len(hosts)!=a.ranks//16:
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
    jobs=[]
    for op in select(a.op,OPS):
        for mode in modes:
            cmd=[str(Path(a.mpi_home)/'bin/mpirun')]+(['-envall'] if a.ranks==32 else [])
            cmd+=['-wdir',a.hccl_dir,'-f','hostfile','-n',str(a.ranks),str(Path(a.hccl_dir)/'bin'/(op+'_test')),
                  '-b',str(steps[0]),'-e',str(steps[-1]),'-f','2','-d','fp32','-p','16','-a',mode]
            if op in ('reduce','broadcast','scatter'): cmd+=['-r','0']
            jobs.append(('hccl',mode,op,f'{a.ranks}P fp32',a.size,cmd,list(map(str,range(16)))))
    print('HCCL 节点',a.hosts,'每机 16 卡，网卡',a.nic,'每项',len(steps),'档')
    return jobs

def parse(job,text):
    err=re.search(r'(?im)^.*(?:retcode\s*:\s*(?!0\b)\d+|execute failed|execvp error|error while loading|BAD TERMINATION|\bMPI_ABORT\b|\[FAIL\]).*$',text)
    if err: raise ValueError(err[0][:180])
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

def check(a,job,idle):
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
    env=os.environ.copy()
    env.update(ENV,HCCL_SOCKET_IFNAME=a.nic,ASCEND_DIR=str(Path(a.hccl_dir).parents[1])+'/',
               MPI_HOME=a.mpi_home,LD_LIBRARY_PATH=a.mpi_home+'/lib:'+env.get('LD_LIBRARY_PATH',''),
               PATH=a.mpi_home+'/bin:'+env['PATH'])
    if a.ranks==16: env['ASCEND_RT_VISIBLE_DEVICES']=','.join(map(str,range(16)))
    else: env.pop('ASCEND_RT_VISIBLE_DEVICES',None)
    path=out/'hostfile'
    path.write_text(''.join(h+':16\n' for h in a.hosts.split(',')))
    if a.ranks==32 and 'ASCEND_PROCESS_LOG_PATH' in env: env.pop('ASCEND_PROCESS_LOG_PATH')
    env['MPIEXEC_TIMEOUT']=str(a.timeout)
    return subprocess.run(cmd,cwd=out,env=env,stdout=f,stderr=err,timeout=a.timeout+30).returncode
