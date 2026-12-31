"""Node-local inventory and typed planner, used identically on OS1 and OS2."""
import copy
import hashlib
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

import batch
import bench
import diagnostics
import dispatch
import dual
import environment
import runner
import selection
import suites
from version import VERSION


def _identifier(file):
    try:
        return Path(file).read_text().strip()
    except OSError:
        return ''


def identity():
    # A reboot between preview and launch requires a new preview.
    boot=_identifier('/proc/sys/kernel/random/boot_id')
    return dual.key(boot or socket.gethostname())


def host_id():
    return dual.key([socket.gethostname(),_identifier('/etc/machine-id')])


def digest(path):
    if not environment.executable(path):
        raise ValueError('缺少可执行文件 '+str(path))
    hasher=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            hasher.update(block)
    return hasher.hexdigest()


def inventory(allowed, detailed=False):
    cann,mpi,hccl=diagnostics.discover()
    tools=environment.capabilities()
    versions={name:('' if '未从常用版本' in value else value) for _,name,value in diagnostics.versions(cann)}
    env={'Ascend Bench':VERSION,'CANN 路径':str(cann.resolve()) if cann.is_dir() else '',**versions,
         'DMI 模式':tools['edition'] if tools['ub'] or tools['standard'] else '',
         'MPI 目录':str(mpi) if mpi.is_dir() else '','HCCL Test 目录':str(hccl) if hccl.is_dir() else ''}
    for tool,spec in tools['tools'].items():
        env[tool]=spec['path'] if not spec['issue'] else ''
        if detailed:
            env[tool+' 摘要']=digest(Path(env[tool])) if env[tool] else ''
    for _,lib,msg in diagnostics.libraries(cann,mpi,'all'):
        env[lib]=msg if not msg.startswith('常用路径未发现') else ''
    if detailed:
        import hccl as collective
        for tool,executable in [('mpirun',mpi/'bin/mpirun'),
                                ('HCCL AllReduce',hccl/'bin/all_reduce_test')]:
            env[tool]=digest(executable) if environment.executable(executable) else ''
        env['HCCL 算子']=','.join(op for op in collective.OPS if
                                    environment.executable(hccl/'bin'/(op+'_test')))
        env['Python']=sys.version.split()[0]
    text=''
    error=''
    try:
        text=runner.snapshot()
        if not list(diagnostics.devices(text)):
            error='无法识别设备表'
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
        error=str(exc)
    permitted=set(allowed)
    if 'ASCEND_RT_VISIBLE_DEVICES' in os.environ:
        permitted &= set(os.environ['ASCEND_RT_VISIBLE_DEVICES'].split(','))
    free=runner.idle(text)
    states={label.split()[-1]:(level,state) for level,label,state in diagnostics.devices(text)}
    if detailed:
        import ub
        observations=[(k,v.split()[0]) for _,k,v in ub.inventory(sorted(set(dual.ALL)&set(states)),{})
                      if k.startswith('UB NPU ')]
        if observations:
            bad=[k[7:]+' '+v for k,v in observations if v!='UP']
            env['UB 端口']=' / '.join(bad) if bad else f'{len(observations)} 个观察端口 UP'
        else:
            env['UB 端口']=''
    cards=[]
    for card in dual.ALL:
        level,state=states.get(card,('WARN','未知'))
        cards.append(dict(id=card,state=state,status=level,allowed=card in permitted,
                          idle=card in free and level=='PASS' and not error))
    env['识别卡数']=str(len(states)) if states else ''
    smi=re.search(r'\bnpu-smi\s+(\S+)',text)
    env['npu-smi']=smi[1] if smi else ''
    return dict(identity=identity(),host_id=host_id(),host=socket.gethostname(),
                cards=cards,available=sum(1 for c in cards if c['idle'] and c['allowed']),
                environment=env,error=error,version=VERSION)


class Shortage(ValueError):
    pass


class Picker(selection.Picker):
    def pick(self, opts, minimum, pair=False):
        count=opts.get('count',minimum)
        pool=selection.ids(opts['pool']) if 'pool' in opts else self.allowed
        if not pool<=self.allowed:
            raise ValueError('候选卡号超出授权')
        halves=[set(dual.ALL[start:start+8]) & pool & self.free for start in (0,8)]
        if count==8 and not pair:
            complete=next((h for h in halves if len(h)==8),None)
            if not complete:
                raise Shortage('没有完整的空闲半组（0–7 或 8–15）')
            opts=dict(opts,pool=sorted(complete,key=int))
        elif type(count) is int and 0<count<8 and 'strategy' not in opts:
            # When possible, leave the other half intact for the next eight-card job.
            partial=[h for h in halves if count<=len(h)<8]
            if partial:
                opts=dict(opts,pool=sorted(min(partial,key=len),key=int))
        try:
            return super().pick(opts, minimum, pair)
        except ValueError as e:
            if '空闲卡不足' in str(e):
                raise Shortage(str(e))
            raise


def picker_for(inventory,profile=None):
    allowed={c['id'] for c in inventory['cards'] if c['allowed']}
    picker=Picker(allowed,True,profile)
    picker.free={c['id'] for c in inventory['cards'] if c['idle']}
    if not allowed:
        raise ValueError('只读模式，此 OS 没有获授权的设备')
    return picker


def freeze(raw, inventory):
    cfg=copy.deepcopy(raw)
    picker=picker_for(inventory,cfg.get('profile'))
    # A small, local HCCL task may opt into selection by its exact rank count.
    if isinstance(cfg.get('tests'),list) and any(
            isinstance(t,dict) and t.get('type')=='hccl' for t in cfg['tests']):
        # Flatten first so an HCCL task consumes the same count/pool as other tasks.
        settings=cfg.get('settings',{})
        for key,value in settings.items():
            batch.option(key,value)
        tasks=suites.flatten(cfg)
        cfg.pop('settings',None)
        cfg['tests']=tasks
        for task in tasks:
            if task['type']!='hccl':
                continue
            if 'devices' in settings and 'devices' not in task:
                raise ValueError('HCCL 需要单独指定物理卡号，整侧任务不能继承局部卡组')
            if task.get('devices')=='auto':
                ranks=task.get('ranks')
                if ranks not in (2,4,8):
                    raise ValueError('HCCL 自动选卡仅限 2、4、8 卡')
                opts={k:batch.option(k,v) for k,v in task.items() if k in batch.COMMON}
                if opts.get('count',ranks)!=ranks:
                    raise ValueError('自动选择的卡数与 HCCL ranks 不一致')
                task['devices']=picker.pick(dict(opts,count=ranks),ranks)
                for k in selection.OPTIONS:
                    task.pop(k,None)
    cfg=batch.normalize(cfg,allowed=picker.allowed,picker=picker)
    tasks=suites.flatten(cfg)
    for task in tasks:
        if task.get('cards',16)!=16:
            raise ValueError('双 OS 模式每侧固定 16 卡')
        task['edition']=environment.resolve(task.get('edition','auto'))
    return {**{k:v for k,v in cfg.items() if k!='settings'},'tests':tasks}


def _network(info, args, node):
    try:
        result=subprocess.run(['ip','-o','-4','addr','show'],capture_output=True,text=True,timeout=8,check=True)
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError('无法确认通信网卡和节点地址') from exc
    info['ips']=re.findall(r'\binet ([\d.]+)/',result.stdout)
    if not re.search(r'(?m)^\d+: '+re.escape(args.nic)+r'\S*\s+inet ',result.stdout):
        raise ValueError('没有匹配的通信网卡 '+args.nic)
    if args.hosts.split(',')[dual.NODES.index(node)] not in info['ips']:
        raise ValueError('实际 IP 与注册节点不一致')


def plan(request, info):
    if info['error']:
        raise ValueError(info['error'])
    node=request['node']
    location=request['location'].copy()
    if location['os'] not in (node,'joint'):
        raise ValueError('目标 OS 不一致')
    if 'host_id' in location and location['host_id']!=info['host_id']:
        raise ValueError('原始结果对应的主机已改变')
    location['host_id']=info['host_id']
    recipe=freeze(request['recipe'],info)
    name,tasks=batch.plan_fixed(recipe,False,bench,quiet=True)
    devices=sorted({d for _,jobs,_ in tasks for j in jobs for d in j[6]},key=int)
    if not devices or not set(devices)<={c['id'] for c in info['cards'] if c['allowed']}:
        raise ValueError('设备超出此 OS 的授权范围')
    busy=[c['id'] for c in info['cards'] if c['id'] in devices and not c['idle']]
    if busy:
        raise Shortage('占用、异常或状态未知的卡 '+','.join(busy))
    tools=set()
    collective={}
    commands=[]
    for a,jobs,row in tasks:
        if (a.kind=='hccl' and a.ranks==32)!=(location['os']=='joint'):
            raise ValueError('32P 只允许从注册主端发起')
        if a.kind=='hccl':
            import hccl
            hccl.validate_mask(a)
            if a.ranks==32:
                _network(info,a,node)
            binaries=[Path(a.mpi_home)/'bin/mpirun']+[Path(a.hccl_dir)/'bin'/(j[2]+'_test') for j in jobs]
            for binary in set(binaries):
                if binary.name not in collective:
                    collective[binary.name]=digest(binary)
        else:
            tools.update(environment.tool(*job[:2],a.edition) for job in jobs)
        commands.append(f"{row['name']} · {row['devices']} · 预热 {a.warmup} · 正式 {a.repeat} · "
                        + ('HCCL' if a.kind=='hccl' else a.edition)+' · '+dispatch.describe(a,jobs))
        commands.extend(dispatch.preview(a,j) for j in jobs[:50])
        if len(jobs)>50:
            commands.append(f'显示前 50 条，共 {len(jobs)} 条')
    installed={}
    for tool in sorted(tools):
        issue=environment.issue(tool)
        if issue:
            raise ValueError(issue)
        binary=Path(info['environment'][tool])
        stat=binary.stat()
        installed[tool]=(str(binary.resolve()),stat.st_ino,stat.st_size,stat.st_mtime_ns)
    total=sum(row['planned'] for _,_,row in tasks)
    # Bind the entire command vectors, not just the visible preview or the mask.
    facts={k:info[k] for k in ('host_id','identity','environment')}
    local={k:v for k,v in location.items() if k!='peer_id'}
    signature=dual.key([request['version'],node,local,recipe,devices,
                        [jobs for _,jobs,_ in tasks],facts,collective,installed])
    info.update(name=name,recipe=recipe,devices=devices,tasks=len(tasks),total=total,
                location=location,commands=commands,signature=signature,collective=collective)
    return info


def query(request):
    if request.get('version')!=VERSION or request.get('node') not in dual.NODES:
        raise ValueError('Ascend Bench 版本或节点不匹配，需要 '+VERSION)
    action=request['action']
    if action not in ('status','doctor','plan','run'):
        raise ValueError('未知 OS 操作')
    info=inventory(dual.mask(request['allowed']),action=='doctor')
    if action in ('plan','run'):
        try:
            return plan(request,info)
        except Shortage as exc:
            return dict(error=str(exc),shortage=True,identity=info['identity'])
    return info
