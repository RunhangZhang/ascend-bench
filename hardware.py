"""Read-only inventory and explicit, portable performance specifications."""
import argparse
import io
import json
import os
import platform
import re
import subprocess
import tempfile
from pathlib import Path

META=['name','chip','cards','nodes','fabric','groups']
RULE=['type','backend','metric','scope','size','item','unit','expected','percent']
EXAMPLE={'name':'示例规格','chip':'未指定','cards':16,'nodes':1,'fabric':'未知','groups':'',
         'rules':[dict(type=k,backend='default',metric='latency',scope='single',size='4KB',
                       unit='ns',expected=2000,percent=110) for k in ('h2d','d2h')]}


def check(p):
    import batch
    batch.check_fields(p,set(META+['rules']))
    batch.label(p.get('name'))
    if not re.fullmatch(r'[\w -]{1,60}',p['name']) or p['name']!=p['name'].strip():
        raise ValueError('规格名称只允许文字、数字、空格、下划线和短横线')
    for key in ('cards','nodes'):
        if type(p.get(key))!=int or not 1<=p[key]<=256:
            raise ValueError('请填写每机卡数及节点数 1–256')
    for key in ('chip','fabric','groups'):
        if p.get(key):
            batch.label(p[key])
    groups(p)
    if not isinstance(p.get('rules'),list) or len(p['rules'])>512:
        raise ValueError('规格需要 rules 列表，最多 512 条')
    seen=set()
    for r in p['rules']:
        batch.check_fields(r,set(RULE))
        if r.get('type') not in ('h2d','d2h','p2p','flops','hccl') or r.get('unit') not in ('ns','us','GB/s','TOPS','TFLOPS'):
            raise ValueError('请核对规格类型及单位')
        for k in RULE[:-2]:
            if k in r and (type(r[k]) not in (str,int) or not str(r[k]).isprintable() or len(str(r[k]))>100):
                raise ValueError('无效规格字段 '+k)
        for k in ('expected','percent'):
            val=r.get(k,100 if k=='percent' else None)
            if type(val) not in (float,int) or not 1e-12<=val<=(1000 if k=='percent' else 1e15):
                raise ValueError('请填写正数 '+k)
        key=tuple(str(r.get(k,'*')) for k in RULE[:-2])
        if key in seen:
            raise ValueError('规格规则重复')
        seen.add(key)
    return p


def groups(p):
    result={}
    if p.get('groups'):
        for i,block in enumerate(p['groups'].split(';'),1):
            for card in block.split(','):
                if not re.fullmatch(r'0|[1-9]\d*',card) or int(card)>=p['cards'] or card in result:
                    raise ValueError('分组需唯一且在范围内，例如 0,1;2,3')
                result[card]=i
    return result


def scopes(p,kind,group):
    if kind=='hccl':
        return {group,group.split()[0]}
    if group.startswith(('parallel:','native:')):
        group=group.split(':',1)[1].replace('+',',')
    cards=group.split(',')
    mapping=groups(p)
    tags={group,'single' if len(cards)==1 else 'multi'}
    if len(cards)>1 and all(c in mapping for c in cards):
        tags.add('same' if len({mapping[c] for c in cards})==1 else 'cross')
    return tags


def match(p,kind,backend,metric,group,size,item,unit):
    import bench
    found=[]
    labels=scopes(p,kind,group)
    for r in p['rules']:
        if r['type']!=kind or r['unit']!=unit:
            continue
        if any(r.get(k,'*') not in ('*',v) for k,v in [('backend',backend),('metric',metric),('item',item)]):
            continue
        scope=str(r.get('scope','*'))
        if scope!='*' and scope not in labels:
            continue
        z=str(r.get('size','*'))
        if z!='*' and z!=str(size):
            try:
                if kind=='hccl' and z.lower().endswith(('g','gb','gib')):
                    import hccl
                    value=hccl.sizes(z)[0]
                else:
                    value=bench.size(z)
                if str(value)!=str(size):
                    continue
            except ValueError:
                continue
        score=sum(r.get(k,'*')!='*' for k in ('backend','metric','size','item'))
        score+=3 if scope==group else 2 if scope in ('same','cross') else int(scope!='*')
        found.append((score,r['expected']*r.get('percent',100)/100))
    if not found:
        return None,'仅采集'
    best=max(s for s,_ in found)
    targets={t for s,t in found if s==best}
    if len(targets)!=1:
        return None,'规格冲突'
    return targets.pop(),'规格库'


def sheets(book,p):
    for title,keys,rows in [('硬件规格',META,[p]),('性能规格',RULE,p['rules'])]:
        ws=book.create_sheet(title)
        ws.append(keys)
        ws.freeze_panes='A2'
        for row in rows:
            ws.append([row.get(k) for k in keys])
            for c in ws[ws.max_row]:
                if isinstance(c.value,str):
                    c.data_type='s'
        for col in 'ABCDEFGHI':
            ws.column_dimensions[col].width=22


def workbook(p):
    from openpyxl import Workbook
    book=Workbook()
    book.remove(book.active)
    sheets(book,check(p))
    output=io.BytesIO()
    book.save(output)
    return output.getvalue()


def frombook(book):
    def read(title,keys,n):
        ws=book[title]
        ws.reset_dimensions()
        rows=ws.iter_rows(max_col=len(keys))
        if [c.value for c in next(rows)]!=keys:
            raise ValueError('请保留 '+title+' 表头')
        result=[]
        for i,row in enumerate(rows):
            if i>=n or any(c.data_type in ('f','e') for c in row):
                raise ValueError('规格表过长或包含公式')
            obj={k:c.value for k,c in zip(keys,row) if c.value is not None}
            if obj:
                result.append(obj)
        return result
    return check(dict(read('硬件规格',META,1)[0],rules=read('性能规格',RULE,512)))


def library():
    return Path(os.getenv('BENCH_PROFILES',Path.home()/'.config/ascend-bench/profiles'))


def names():
    return sorted(p.stem for p in library().glob('*.json') if not p.is_symlink())


def load(name):
    if name not in names():
        raise ValueError('未找到硬件规格')
    return check(json.loads((library()/(name+'.json')).read_text()))


def save(raw,replace=False):
    import batch
    import suites
    if len(raw)>300000:
        raise ValueError('规格文件最大 300 KB')
    if raw.startswith(b'PK'):
        p=suites.read(raw,profile_only=True)
    else:
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'profile.yaml'
            path.write_bytes(raw)
            p=check(batch.load_config(path))
    return store_profile(p,replace)


def store_profile(p,replace):
    folder=library()
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=folder/(p['name']+'.json')
    if path.exists() and not replace:
        raise ValueError('同名规格已存在，请更名或确认替换')
    with tempfile.NamedTemporaryFile(dir=folder,mode='w',delete=False) as f:
        json.dump(p,f,ensure_ascii=False)
    os.replace(f.name,path)
    return p


def attach(cfg,name):
    if name:
        cfg['profile']=load(name)
    return cfg


def summary(p):
    return f"{p['name']} · {p['chip'] if p.get('chip') else '未知芯片'} · {p['nodes']} × {p['cards']} 卡 · {p.get('fabric') or '未知组网'} · {len(p['rules'])} 条规则"


def inventory(p=None):
    import diagnostics
    import runner
    def read(path):
        try:
            return Path(path).read_text(errors='replace').strip()[:200] or '未知'
        except OSError:
            return '未知'
    def cmd(*args):
        try:
            return subprocess.run(args,timeout=6,capture_output=True,text=True,check=True).stdout[:8192].strip() or '未知'
        except (OSError,subprocess.SubprocessError):
            return '未知'
    cpu=cmd('lscpu')
    model=re.search(r'(?im)^(?:Model name|型号名称)\s*[:：]\s*(.*)',cpu)
    info={'服务器':read('/sys/class/dmi/id/product_name'),'CPU':model[1] if model else platform.machine(),
          'NUMA':read('/sys/devices/system/node/online'),'CANN 路径':str(diagnostics.discover()[0]),
          '接口与地址':cmd('ip','-br','address'),'NPU 拓扑（驱动原文）':cmd('npu-smi','info','-t','topo')}
    for _,name,value in diagnostics.versions(diagnostics.discover()[0]):
        info[name]=value
    for path in Path('/sys/class/net').glob('*'):
        info[path.name]=read(path/'operstate')+' · NUMA '+read(path/'device/numa_node')
    try:
        text=runner.snapshot()
        cards=list(diagnostics.devices(text))
        info['NPU 设备及显存（驱动原文）']='\n'.join(line for line in text.split('Process id')[0].splitlines()
            if not re.match(r'^\s*\|\s*\d+\s*\|\s*\d+\s*\|',line))[:6000]
    except (ValueError,OSError,subprocess.SubprocessError):
        cards=[]
        info['设备']='未知'
    ids=[r[1].split()[-1] for r in cards]
    mapping=groups(p) if p else {}
    matrix=[['NPU',*ids]]
    for a in ids:
        matrix.append([a]+['—' if a==b else '未知' if a not in mapping or b not in mapping else
                           '同组' if mapping[a]==mapping[b] else '跨组' for b in ids])
    return dict(detected=info,cards=cards,declared=summary(p) if p else '未知，未选择规格',
                groups=mapping,matrix=matrix,mismatch=bool(p and len(ids)!=p['cards']))


def cli(argv):
    parser=argparse.ArgumentParser()
    parser.add_argument('--import',dest='source',type=Path)
    parser.add_argument('--replace',action='store_true')
    parser.add_argument('--profile')
    parser.add_argument('--default')
    parser.add_argument('--export',type=Path)
    a=parser.parse_args(argv[1:])
    p=load(a.profile) if a.profile else None
    if a.source:
        p=save(a.source.read_bytes(),a.replace)
        print(summary(p))
    if a.export:
        import yaml
        with a.export.open('xb') as stream:
            stream.write(workbook(p or EXAMPLE) if a.export.suffix=='.xlsx' else
                         yaml.safe_dump(p or EXAMPLE,allow_unicode=True).encode())
    if argv[0]=='network':
        data=inventory(p)
        for k,v in data['detected'].items():
            print(k,v)
        print('导入规格',data['declared'],'卡数不一致' if data['mismatch'] else '')
        for row in data['cards']+data['matrix']:
            print(*row,sep='\t')
    else:
        print('本机规格库',names(),'推荐规格',preferred(a.default))


def preview(p,jobs):
    import hccl
    lines=[]
    for kind,backend,metric,group,size,*_ in jobs:
        if size=='ladder':
            lines.append(group+' · 自动阶梯，按实测字节逐档匹配')
            continue
        if kind=='hccl':
            points=[(z,m,u) for z in hccl.sizes(size) for m,u in [('时延','us'),('算法带宽','GB/s')]]
        elif kind=='flops':
            points=[(size,'算力','TOPS' if size=='int8' else 'TFLOPS')]
        elif metric=='latency':
            points=[(size,'时延','ns')]
        else:
            points=[(size,m,'GB/s') for m in (['单向','双向'] if kind=='p2p' else ['带宽'])]
        for z,m,u in points:
            val,source=match(p,kind,backend,metric,group,z,m,u)
            limit=source if val is None else ('≤ ' if u in ('ns','us') else '≥ ')+f'{val:g} {u}'
            lines.append(f'{group} · {z} · {m} {limit}')
            if len(lines)>=16:
                return lines+['最多预览 16 个验收点，完整结果见验收明细']
    return lines


def preferred(name=None):
    path=library()/'default'
    if name is not None:
        if name:
            load(name)
        library().mkdir(parents=True,exist_ok=True,mode=0o700)
        with tempfile.NamedTemporaryFile(dir=library(),mode='w',delete=False) as f:
            f.write(name)
        os.replace(f.name,path)
    try:
        value=path.read_text()
        return value if value in names() else ''
    except FileNotFoundError:
        return ''


def presets(developer=False):
    """Named rules shared by the Web editor and the existing profile matcher."""
    items={}
    def add(key,label,kind,backend,metric,size,unit,**extra):
        items[key]=dict(label=label,rule=dict(type=kind,backend=backend,metric=metric,
                                           size=size,unit=unit,**extra))
    for k in ('h2d','d2h'):
        add(k+'_bw',k.upper()+' · ACL 阶梯带宽',k,'acl','bw','32MB','GB/s',scope='single')
        add(k+'_lat',k.upper()+' · 单卡时延',k,'default','latency','4KB','ns',scope='single')
    for transport in (['urma','ubmem'] if developer else ['urma']):
        for direction in ('单向','双向'):
            add(transport+('_uni' if direction=='单向' else '_bi'),
                'P2P · '+transport.upper()+' '+direction+'带宽','p2p',transport,'bw',
                '4MB' if transport=='urma' else '4KB','GB/s',item=direction)
        add(transport+'_lat','P2P · '+transport.upper()+' 时延','p2p',transport,'latency','4KB','ns')
    for dtype in ('fp16','bf16'):
        add(dtype,'单卡算力','flops','compute','flops',dtype,'TFLOPS',scope='single')
    for mode in ('aiv','ccu_sched'):
        add(mode,'16P FP32 AllReduce · '+('AIV' if mode=='aiv' else 'CCU')+' 时延',
            'hccl',mode,'all_reduce','4KB','us',scope='16P fp32',item='时延')
    return items


def editable(p,developer=False):
    catalog=presets(developer)
    selected={}
    kept=[]
    for rule in p.get('rules',[]):
        spec={k:v for k,v in rule.items() if k not in ('expected','percent')}
        key=next((k for k,v in catalog.items() if v['rule']==spec),None)
        if key is None:
            kept.append(rule)
        else:
            selected[key]=dict(expected=rule['expected'],percent=rule.get('percent',100))
    return selected,kept


def save_baselines(data,developer=False):
    original=data.get('original')
    if original is not None:
        if not isinstance(original,dict) or original!=load(original.get('name')):
            raise ValueError('原规格已变更，请重新打开后编辑')
    values=data.get('values')
    if not isinstance(values,dict) or not values:
        raise ValueError('请至少选择一个指标并输入基线值')
    p=dict(original or {},name=data.get('name'),cards=data.get('cards'),nodes=data.get('nodes'))
    for key in ('chip','fabric','groups'):
        p[key]=data.get(key,'')
    _,p['rules']=editable(original or {},developer)
    catalog=presets(developer)
    for key,value in values.items():
        if key not in catalog or not isinstance(value,dict):
            raise ValueError('不支持的基线指标')
        p['rules'].append(dict(catalog[key]['rule'],expected=value.get('expected'),percent=value.get('percent',100)))
    replace=bool(original and original['name']==p['name'] and data.get('replace') is True)
    return store_profile(check(p),replace)
