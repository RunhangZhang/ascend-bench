"""One physical host, two OS namespaces. No remote endpoints in test recipes."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile
import time

import batch
import selection
from version import VERSION

NODES = ('os1', 'os2')
MODES = (*NODES, 'auto', 'both', 'joint')
ALL = [str(i) for i in range(16)]
FIELDS = {'name','ssh','directory','allow_os1','allow_os2','os1_ip','os2_ip','nic'}


def key(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def path(site=None):
    return Path(site or os.getenv('BENCH_SITE') or '~/.config/ascend-bench/site.yaml').expanduser().absolute()


def mask(value):
    if value == 'all':
        return ALL.copy()
    if value in ('', [], None):
        return []
    cards = selection.ids(value)
    if not cards <= set(ALL):
        raise ValueError('每个 OS 的授权卡号须为 0–15')
    return sorted(cards, key=int)


def validate(raw):
    batch.check_fields(raw, FIELDS)
    name = batch.label(raw.get('name', '双 OS 服务器'))
    ssh, directory = raw.get('ssh'), raw.get('directory')
    if not isinstance(ssh,str) or len(ssh)>255 or not re.fullmatch(
            r'(?:[a-zA-Z_0-9][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9_.-]*', ssh):
        raise ValueError('ssh 请填已配置的主机别名或 user@主机，端口请在 SSH 配置中指定')
    if (not isinstance(directory,str) or not re.fullmatch(r'/[a-zA-Z0-9_./+-]{1,500}',directory)
            or '..' in Path(directory).parts or not Path(directory).name):
        raise ValueError('OS2 安装目录需要无空格的绝对路径')
    result = dict(name=name, ssh=ssh, directory=str(Path(directory)))
    for node in NODES:
        result['allow_'+node] = mask(raw.get('allow_'+node))
    nic = raw.get('nic','enp')
    if not isinstance(nic,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}',nic):
        raise ValueError('通信网卡前缀无效')
    result['nic']=nic
    if raw.get('os1_ip') or raw.get('os2_ip'):
        for node in NODES:
            value=raw.get(node+'_ip')
            if not isinstance(value,str):
                raise ValueError('32P 要求同时提供两个 OS 的 IPv4 地址')
            addr=ipaddress.IPv4Address(value)
            if addr.is_unspecified or addr.is_multicast or addr.is_loopback:
                raise ValueError('节点地址不可用')
            result[node+'_ip']=str(addr)
        if result['os1_ip']==result['os2_ip']:
            raise ValueError('两个 OS 的地址不能相同')
    return result


def read(file):
    if file.is_symlink() or not file.is_file() or file.suffix.lower() not in ('.yml','.yaml'):
        raise ValueError('请先运行 site register 注册双 OS，或指定普通站点 YAML 文件')
    return validate(batch.load_config(file))


def register(file, raw, replace=False):
    config=validate(raw)
    if file.suffix.lower() not in ('.yaml','.yml') or file.is_symlink():
        raise ValueError('请选择普通站点 YAML 文件')
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=file.parent) as tmp:
        entry=Path(tmp)/'site.yaml'
        entry.write_text(batch.dump_config(config),encoding='utf-8')
        entry.chmod(0o600)
        if replace:
            entry.replace(file)
        else:
            try:
                os.link(entry,file)
            except FileExistsError:
                raise ValueError('站点已注册，替换须指定 --replace')
    return config


def limited(config, allowed=None):
    result=config.copy()
    if allowed is not None:
        for node in NODES:
            result['allow_'+node]=[d for d in config['allow_'+node] if d in allowed.get(node,())]
    return result


def site_id(config):
    return key({k:v for k,v in config.items() if k not in ('name','allow_os1','allow_os2')})


def probe(config, node, *, recipe=None, action='status', location=None):
    import osnode
    request=dict(version=VERSION,action=action,node=node,allowed=config['allow_'+node])
    if recipe is not None:
        request.update(recipe=recipe, location=location)
    if node=='os1':
        return osnode.query(request)
    import transport
    result=transport.query(config,request)
    if result.get('identity')==osnode.identity():
        raise ValueError('OS2 指向当前 OS，请核对 SSH 别名和系统身份')
    return result


def query(config, nodes=NODES, *, recipes=None, locations=None, action='status'):
    def one(node):
        try:
            return probe(config,node,recipe=(recipes or {}).get(node),
                         location=(locations or {}).get(node),action=action)
        except (ValueError,OSError,ImportError,TypeError,KeyError,IndexError,AttributeError) as exc:
            return dict(error=str(exc)[:600], cards=[], available=0)
    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(zip(nodes,pool.map(one,nodes)))


def comparisons(sides):
    if not all(n in sides for n in NODES):
        return []
    env=[sides[n].get('environment',{}) for n in NODES]
    rows=[]
    for label in dict.fromkeys(k for entry in env for k in entry):
        values=[entry.get(label,'') for entry in env]
        status='一致' if values[0]==values[1] else '有差异'
        if not any(values) or not all(sides[n].get('environment') for n in NODES):
            status='未确认'
        elif not all(values):
            status='缺项'
        elif label=='UB 端口' and any('DOWN' in str(x) for x in values):
            status='发现 DOWN'
        elif label=='UB 端口' and any('UNKNOWN' in str(x) for x in values):
            status='未确认'
        title=label+' 路径' if label in ('ascend-dmi','ascend-dmi-ub') else label
        rows.append(dict(label=title,os1=values[0] or '—',os2=values[1] or '—',status=status))
    return rows


def overview(config, detailed=False):
    sides=query(config,action='doctor' if detailed else 'status')
    for n,info in sides.items():
        if info.get('error') and not info.get('cards'):
            info['cards']=[dict(id=card,state='未知',status='WARN',idle=False,
                                allowed=card in config['allow_'+n]) for card in ALL]
    return dict(name=config['name'], nodes=sides, checks=comparisons(sides),
                updated=time.strftime('%H:%M:%S'))


def preferred(sides,candidates):
    # Preserve the most useful complete groups. Prefer the smaller authorization
    # if both sides have the same number of physically idle devices.
    return min(candidates,key=lambda n:(sum(c['idle'] for c in sides[n]['cards']),
                                        sides[n]['available'],n))


def pick(config,mode,count,pool=None):
    """Resource-only recommendation, even on an HCCL-only installation."""
    import osnode
    if mode not in (*NODES,'auto','both'):
        raise ValueError('32P 联合测试请预览具体 HCCL 方案')
    options=dict(count=count)
    if pool is not None:
        options['pool']=pool
    sides=query(config,(mode,) if mode in NODES else NODES)
    selected={}
    for node,info in sides.items():
        if info.get('error'):
            continue
        try:
            selected[node]=osnode.picker_for(info).pick(options,1)
        except ValueError as exc:
            info['error']=str(exc)
    if mode=='auto' and selected:
        node=preferred(sides,selected)
        return {node:selected[node]}
    if len(selected)!=len(sides):
        raise ValueError(' / '.join(n.upper()+' · '+v['error'] for n,v in sides.items() if v.get('error')))
    return selected


def joint_tasks(cfg):
    return [t for t in cfg.get('tests',[]) if isinstance(t,dict)
            and t.get('type')=='hccl' and t.get('ranks')==32] if isinstance(cfg.get('tests'),list) else []


def split(config, raw):
    """Turn a portable placement request into local, separately authorized recipes."""
    import copy
    cfg=copy.deepcopy(raw)
    batch.check_fields(cfg,{'name','settings','profile','health','tests','scenario','placement'})
    batch.check_fields(cfg.get('settings',{}),batch.COMMON | {'devices'})
    placement=cfg.pop('placement',{})
    batch.check_fields(placement,{'os','devices','site_id','host_id','peer_id'})
    joint=joint_tasks(cfg)
    mode=placement.get('os','joint' if joint else 'auto')
    if mode not in MODES:
        raise ValueError('placement.os 需要 os1、os2、auto、both 或 joint')
    if 'site_id' in placement and placement['site_id']!=site_id(config):
        raise ValueError('原任务绑定的站点已变更，请核对节点')
    if 'host_id' in placement and mode not in (*NODES,'joint'):
        raise ValueError('原任务必须固定 OS')
    if 'peer_id' in placement and mode!='joint':
        raise ValueError('对端身份只能用于 32P 联合复测')
    fixed=placement.get('devices',{})
    batch.check_fields(fixed,set(NODES))
    if mode=='joint':
        if not joint or len(joint)!=len(cfg['tests']) or fixed or 'scenario' in cfg:
            raise ValueError('joint 只支持两侧各 16 卡的 32P HCCL，不能混排本地测试')
        if any((selection.OPTIONS | {'devices'}).intersection(entry)
               for entry in (cfg.get('settings',{}),*joint)):
            raise ValueError('32P 固定使用双侧整机，不能指定局部卡号或自动选卡参数')
        if 'os1_ip' not in config:
            raise ValueError('请在站点配置中设置 os1_ip、os2_ip 和 nic')
        hosts=[config['os1_ip'],config['os2_ip']]
        for task in joint:
            if 'hosts' in task and batch.option('hosts',task['hosts'])!=','.join(hosts):
                raise ValueError('32P 节点顺序必须与注册站点一致')
            if task.get('nic',config['nic'])!=config['nic']:
                raise ValueError('32P 网卡前缀与注册站点不一致')
            task.update(hosts=hosts,nic=config['nic'])
    elif joint:
        raise ValueError('32P HCCL 请单独使用 placement.os: joint')
    if mode!='joint' and isinstance(cfg.get('tests'),list):
        for item in cfg['tests']:
            if isinstance(item,dict) and item.get('type')=='hccl':
                item.setdefault('nic',config['nic'])
                item.setdefault('hosts',['127.0.0.1'])
    nodes=(mode,) if mode in NODES else NODES
    if fixed and (mode not in (*NODES,'both') or set(fixed)!=set(nodes)):
        raise ValueError('分侧卡号必须完整指定目标 OS，不能与 auto 或 joint 混用')
    recipes,locations={},{}
    for node in nodes:
        recipe=copy.deepcopy(cfg)
        if fixed:
            ids=fixed[node]
            if not isinstance(ids,list) or not mask(ids):
                raise ValueError('分侧卡号请用非空列表')
            if 'scenario' in recipe:
                entries=[recipe.setdefault('settings',{})]
            else:
                import suites
                entries=recipe['tests']=suites.flatten(recipe)
                recipe.pop('settings',None)
            for entry in entries:
                if entry.get('ranks') in (16,32) or 'pairs' in entry:
                    raise ValueError('整机或已冻结的卡对不能覆盖设备')
                field='pair' if entry.get('type')=='p2p' else 'devices'
                if entry.get(field,'auto')!='auto' or selection.OPTIONS.intersection(entry):
                    raise ValueError('分侧卡号与方案内固定卡号或自动选卡参数冲突')
                entry[field]=ids
        recipes[node]=recipe
        locations[node]=dict(site_id=site_id(config),os='joint' if mode=='joint' else node)
        field='peer_id' if mode=='joint' and node=='os2' else 'host_id'
        if field in placement:
            locations[node]['host_id']=placement[field]
    return mode,recipes,locations


def joint_check(config, sides):
    a,b=(sides[n] for n in NODES)
    if a['identity']==b['identity']:
        raise ValueError('两个 OS 指向同一系统')
    for label in ('CANN 版本','CANN 路径','MPI 目录','HCCL Test 目录'):
        value=a['environment'].get(label)
        if not value or value!=b['environment'].get(label):
            raise ValueError(f'32P 预检失败，{label} 缺失或两侧不一致')
    if a['collective']!=b['collective']:
        raise ValueError('32P 预检失败，两侧 MPI 或所选 HCCL 测试二进制不一致')
    for n in NODES:
        if config[n+'_ip'] not in sides[n]['ips']:
            raise ValueError(n.upper()+' 的注册 IP 与 SSH 目标不匹配')
    if a['devices']!=ALL or b['devices']!=ALL:
        raise ValueError('32P 需要两侧全部 16 卡')


def prepare(config, source, wait=0):
    mode,recipes,locations=split(config,source)
    deadline=time.monotonic()+wait
    while True:
        sides=query(config, tuple(recipes), recipes=recipes,locations=locations,action='plan')
        ok=[n for n,v in sides.items() if not v.get('error')]
        if mode=='auto' and ok:
            # Pack small requests into the busier eligible OS, keeping a full side free.
            chosen=preferred(sides,ok)
            sides={chosen:sides[chosen]}
        if all(not v.get('error') for v in sides.values()):
            break
        message=' / '.join(n.upper()+' · '+v['error'] for n,v in sides.items() if v.get('error'))
        remaining=deadline-time.monotonic()
        if remaining<=0 or not any(v.get('shortage') for v in sides.values()):
            raise ValueError(message)
        print(message,'等待重新匹配…',flush=True)
        time.sleep(min(5,remaining))
    if mode=='joint':
        joint_check(config,sides)
    parts={}
    ids=[]
    lines=[]
    for node,data in sides.items():
        ids.extend(node+':'+card for card in data['devices'])
        if mode=='joint' and node=='os2':
            continue
        part={k:data[k] for k in ('name','devices','recipe','total','tasks','signature','location')}
        if mode=='joint':
            # Persist both host identities. Each side signs and checks its own host.
            part['location']=dict(part['location'],peer_id=sides['os2']['host_id'])
        parts[node]=part
        lines.append(('OS1 + OS2 · 各 16 卡 · OS1 发起一次 MPI 作业 / 每个算子与模式' if mode=='joint'
                      else node.upper()+' · 卡 '+','.join(part['devices'])))
        lines.extend(data['commands'])
    changes=[row['label'] for row in comparisons(sides) if row['status'] in ('有差异','缺项')]
    if changes and mode=='both':
        lines.insert(0,'两侧环境有差异，结果分开保存 · '+'、'.join(changes))
    prefix={'joint':'32P 联合','both':'双 OS 分测'}.get(mode,next(iter(parts)).upper())
    title=prefix+' · '+next(iter(parts.values()))['name']
    # Return the request as well as explicit allocations. Replanning at confirmation
    # must reproduce every target, tool, environment and command.
    target={n:d['devices'] for n,d in sides.items()}
    signatures={n:d['signature'] for n,d in sides.items()}
    return dict(name=title,devices=ids,distribution=target,commands='\n'.join(lines),
                tasks=sum(v['tasks'] for v in parts.values()),total=sum(v['total'] for v in parts.values()),
                yaml=batch.dump_config(source),issues=[],toolIssues=[],mode=mode,
                parts=parts,signatures=signatures,site=key(config))
