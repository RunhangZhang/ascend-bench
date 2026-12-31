"""Offline Ascend Bench reports. No device access."""
from version import VERSION
import dispatch
import environment
import argparse,csv,json,math,re,sys
from pathlib import Path
from statistics import mean
from collections import defaultdict,Counter
from html import escape as esc
from datetime import datetime

def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def tool_keys(task, rows, plan):
    """Resolve archived commands, never consult the current host for old results."""
    edition = task.get('args', {}).get('edition')
    actual = {}
    for job in plan:
        if not isinstance(job, (list, tuple)) or len(job) < 6 or job[0] == 'hccl' or not job[5]:
            continue
        binary = Path(job[5][0]).name
        if binary in (environment.STANDARD, environment.UB):
            key = '/'.join(job[:2])
            if actual.setdefault(key, binary) != binary:
                raise ValueError('原始计划中同类测试使用了不同的 DMI 工具')
    tools = {}
    for kind, backend in {tuple(row[2:4]) for row in rows if row[2] != 'hccl'}:
        key = kind+'/'+backend
        if key in actual:
            tools[key] = actual[key]
        elif edition in ('commercial', 'enhanced'):
            tools[key] = environment.tool(kind, backend, edition)
        elif 'cann' in task or backend in ('urma', 'ubmem', 'default'):
            # V3.0 saved CANN identity and used the enhanced routing policy.
            tools[key] = environment.tool(kind, backend, 'enhanced')
        else:
            tools[key] = '未记录'
    return tools


def tool_for(tools, key):
    if key[0] == 'hccl':
        return 'HCCL'
    legacy = environment.tool(*key[:2], 'enhanced') if key[1] in ('urma','ubmem','default') else '未记录'
    return tools.get('/'.join(key[:2]), legacy)


def tool_names(tools):
    return '、'.join(sorted(set(tools.values()))) or 'HCCL'


def windows(p):
    times={}
    for path in p.glob('wave-*.json'):
        if path.is_symlink():
            raise ValueError('不支持链接的并发记录')
        wave=read(path)
        times.update({log:wave['overlap_ms'] for log in wave['intervals']})
    return times


def load(path,rows=None):
    p=Path(path)
    if rows is None and not p.exists():
        p=Path('baselines')/(str(path)+'.json')
    if rows is None and not p.exists():
        raise ValueError('找不到结果目录、rows.json 或基线快照: '+str(path))
    if rows is None and p.is_file():
        obj=read(p)
        if isinstance(obj,dict): return obj
        rows=obj
        if p.name=='rows.json': p=p.parent
    if rows is None: rows=read(p/'rows.json')
    if not isinstance(rows,list): raise ValueError('需要 rows.json 数组')
    task=read(p/'task.json') if (p/'task.json').exists() else {}
    args=task.get('args',{})
    plan=read(p/'plan.json')[1] if (p/'plan.json').exists() else []
    env=(p/'environment.txt').read_text(errors='replace') if (p/'environment.txt').exists() else ''
    meta={'主机':task.get('host','未记录'),'CANN 路径':env.strip().splitlines()[-1] if env else '未记录',
          '预热':args.get('warmup','未知'),'轮次':args.get('repeat','未知')}
    v=re.search(r'npu-smi\s+(\S+)',env)
    if args.get('kind')=='hccl':
        meta['通信配置']=str(args.get('hosts'))+' / '+str(args.get('nic'))
        meta['MPI 路径']=args.get('mpi_home')
        meta['HCCL 测试路径']=args.get('hccl_dir')
    if v: meta['npu-smi']=v[1]
    times=windows(p)
    meta['执行策略']=args.get('execution','旧版串行 / 原生')
    meta['实测方式']='、'.join(sorted({dispatch.method(r[2],r[5]) for r in rows if r[11]=='PASS'})) or '无有效结果'
    tools=tool_keys(task,rows,plan)
    if rows:
        meta['测试工具']=tool_names(tools)
        if tools:
            meta['DMI 策略']={'commercial':'商用版','enhanced':'增强版'}.get(args.get('edition'),'未记录')
    identity=task.get('cann') or {}
    if identity.get('path'):
        meta['CANN 路径']=identity['path']
    meta['CANN 版本']=identity.get('version') or '未记录'
    if task.get('location'):
        meta['执行 OS']=task['location']['os'].upper()
    return dict(name=p.stem,meta=meta,tools=tools,rows=rows,times=times,location=task.get('location'),
                plan_length=len(plan),topology=args.get('topology') or {},
                total=len(plan)*args.get('repeat',1) or None)

def aggregate(data):
    groups=defaultdict(list)
    errors=set()
    for r in data['rows']:
        if len(r)!=14: raise ValueError('明细需要 V1.3 的 14 列格式')
        if r[11]!='PASS':
            errors.add(tuple(r[2:6])+ ('ladder' if r[2]=='hccl' else str(r[7]),))
            continue
        if r[8] not in ('算力','时延','带宽','算法带宽','单向','双向') or not math.isfinite(r[9]) or r[9]<=0:
            raise ValueError('无效的测量值')
        groups[tuple(map(str,r[2:9]+[r[10]]))].append(r[9])
    return groups,errors

def counts(data):
    done={r[0] for r in data['rows']}
    bad={r[0] for r in data['rows'] if r[11]!='PASS'}
    return len(done)-len(bad),len(bad),max(0,data['total']-len(done)) if data['total'] else '未知'

def comparable(new, old):
    """Automatic history comparisons require complete matching samples and known metadata."""
    meta = new['meta']
    if new.get('location')!=old.get('location'):
        return False
    if any(meta.get(k) in (None,'','未记录','未知','None')
           for k in ('主机','CANN 路径','CANN 版本','预热','轮次')):
        return False
    fields = ('主机','CANN 路径','CANN 版本','通信配置','MPI 路径','HCCL 测试路径','npu-smi','预热','轮次')
    if '通信配置' in meta and not (meta.get('MPI 路径') and meta.get('HCCL 测试路径')):
        return False
    if any(meta.get(k)!=old['meta'].get(k) for k in fields):
        return False
    if new['tools'] != old['tools'] or '未记录' in new['tools'].values():
        return False
    # Older completed Web tasks may lack plan.json. Their measured keys and
    # repeated samples still need to cover the entire current comparison.
    if new['topology'] != old['topology'] or counts(old)[1:] not in ((0,0),(0,'未知')):
        return False
    keys = aggregate(new)[0]
    previous = aggregate(old)[0]
    return (bool(keys) and keys.keys() == previous.keys() and
            all(len(samples) >= meta['轮次'] for samples in previous.values()))


def historical_match(index, name, current, candidates):
    """Resolve duplicate conditions by task name and position, never by first hit."""
    matches = []
    for number, title, data in candidates:
        if not data or not comparable(current, data):
            continue
        if name == title and index == number:
            return number, data
        matches.append((number, title, data))
    preferred = [m for m in matches if m[1] == name] or matches
    if len(preferred) == 1:
        return preferred[0][0], preferred[0][2]
    return None


def compare(old,new,limit):
    a,ea=aggregate(old); b,eb=aggregate(new)
    for key in a.keys() & b.keys():
        if tool_for(old.get('tools',{}),key) != tool_for(new.get('tools',{}),key):
            raise ValueError('同一指标的测试工具不同或未记录，请选择使用相同 DMI 工具的结果')
    for key in sorted(a.keys()|b.keys(),key=lambda k:(k[:5],int(k[5]) if k[5].isdigit() else 0,k[5:])):
        x,y=a.get(key,[]),b.get(key,[])
        v=mean(x) if x else None
        w=mean(y) if y else None
        delta=None
        if any(key[:4]+(s,) in errors for s in (key[5],'ladder') for errors in (ea,eb)):
            status='含失败'
        elif not x: status='新增'
        elif not y: status='缺测'
        else:
            delta=round((w/v-1)*100*(-1 if key[2]=='latency' or key[6]=='时延' else 1),10) or 0.0
            status='劣化' if delta < -limit else '提升' if delta>limit else '范围内'
        yield [*key,len(x),len(y),v,w,delta,status]

def fmt(v):
    if v is None: return '—'
    return f'{v:.7g}' if isinstance(v,float) else str(v)

def table(headers,rows):
    def row(r):
        tag='bad' if r[-1] in ['劣化','缺测','含失败','FAIL'] else 'good' if r[-1]=='提升' else ''
        return '<tr class="'+tag+'">'+''.join('<td>'+esc(fmt(v))+'</td>' for v in r)+'</tr>'
    return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+esc(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join(map(row,rows))+'</tbody></table></div>'

def charts(groups):
    panels=defaultdict(lambda:defaultdict(dict))
    for (k,b,m,g,d,z,label,u),vals in groups.items():
        if m=='flops': continue
        series=(m+' ' if k=='hccl' else '')+b+' '+(d.replace(',','→') if k=='p2p' else g+' / 卡'+d)+' '+label
        if k=='hccl': series=m+' · '+b+' · '+g
        panels[k.upper()+' · '+u][series][int(z)]=mean(vals)
    for title,lines in panels.items():
        for start in range(0,len(lines),5):
            subset=list(lines.items())[start:start+5]
            sizes=sorted(set().union(*(v.keys() for _,v in subset)))
            top=max(max(v.values()) for _,v in subset)
            yield '<article><h3>'+esc(title)+'</h3><svg viewBox="0 0 500 195" role="img">'
            for i in range(3):
                y=20+i*72
                yield f'<path d="M78 {y}H470" stroke="#dce5ed"/><text x="4" y="{y+4}">{top*(2-i)/2:.4g}</text>'
            def x(z): return 78+392*sizes.index(z)/max(1,len(sizes)-1)
            for z in sorted({sizes[0],sizes[len(sizes)//2],sizes[-1]}):
                yield f'<text text-anchor="middle" x="{x(z)}" y="187">{z:g} B</text>'
            legend=[]
            for (name,values),color in zip(subset,['#00786b','#3666c2','#b34c14','#8447b7','#aa2856']):
                pts=[(x(z),164-144*v/top,z,v) for z,v in sorted(values.items())]
                path=' '.join(f'{a},{b}' for a,b,_,_ in pts)
                yield f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{path}"/>'
                for a,b,z,v in pts:
                    yield f'<circle fill="{color}" cx="{a}" cy="{b}" r="3"><title>{esc(name)} · {z} B · {v:.7g}</title></circle>'
                legend.append(f'<span style="color:{color}">● {esc(name)}</span> ')
            yield '</svg>'+''.join(legend)+'</article>'

def page(out,data,base=None,limit=5,method='mad'):
    extra = {}
    groups,_=aggregate(data)
    ok,bad,left=counts(data)
    comparison=base is not None
    title='性能基线对比' if comparison else '硬件性能报告'
    name=(base['name']+' → ' if comparison else '')+data['name']
    html=['''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Ascend Bench '''+VERSION+'''</title><style>
*{box-sizing:border-box}body{margin:auto;max-width:1480px;padding:3%;background:#f1f5f8;color:#17314b;font:14px/1.55 system-ui,sans-serif}header{background:#102f4b;color:white;padding:26px;border-radius:16px}header b{color:#74e1ce;letter-spacing:2px}h1,h3{margin:6px 0}h2{margin:25px 0 8px;font-size:18px}section,.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:12px;margin-top:14px}.cards{grid-template-columns:repeat(auto-fit,minmax(135px,1fr))}article,.scroll{background:white;padding:15px;border-radius:12px;border:1px solid #dce5ed;min-width:0}strong{font-size:26px;display:block}svg{width:100%;font-size:11px;fill:#42617b}span{display:inline-block;margin-right:10px;font-size:12px}.scroll{max-height:560px;overflow:auto;padding:0}table{border-collapse:collapse;white-space:nowrap;width:100%;text-align:right;font-variant-numeric:tabular-nums}th,td{padding:8px 11px;border-bottom:1px solid #e5ecf3}th{background:#dce8f2;position:sticky;top:0}td:first-child,th:first-child{text-align:left}.bad{background:#fff1e9;color:#9d3407}.good{color:#006657;background:#ebfaf6}input{padding:9px;width: min(100%,360px);margin-bottom:10px}p{overflow-wrap:anywhere} @media print{.scroll{max-height:none;overflow:visible}input{display:none}article{break-inside:avoid}}</style>''',
       '<header><b>ASCEND BENCH　/　'+VERSION+'</b><h1>'+title+'</h1>'+esc(name)+'</header>']
    cards=[('通过计划',ok),('失败计划',bad),('待测计划',left),('有效指标',len(groups))]
    keys='类型 方式 指标 设备组 设备或卡对 字节或精度 项目 单位'.split()
    if comparison:
        diff=list(compare(base,data,limit))
        c=Counter(r[-1] for r in diff)
        cards=[(k,c[k]) for k in ['劣化','范围内','提升','含失败','缺测','新增']]
        headers=keys+['基线次数','当前次数','基线均值','当前均值','改善率(%)','判定']
        with (out/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
            csv.writer(f).writerows([headers]+diff)
    html.append('<div class="cards">'+''.join(f'<article>{k}<strong>{v}</strong></article>' for k,v in cards)+'</div>')
    if not comparison and (out/'health.html').is_file():
        html.append('<p><a href="health.html">打开性能体检报告与异常明细 ↗</a></p>')
    html.append('<h2>运行条件</h2>')
    sets=[base,data] if comparison else [data]
    fields=['主机','CANN 路径','npu-smi','测试工具','DMI 策略','执行策略','实测方式','预热','轮次']
    if data.get('location'):
        fields.insert(0,'执行 OS')
    html.append(table(['批次',*fields,'通过','失败','待测'],[[s['name']]+[s['meta'].get(k,'—') for k in fields]+list(counts(s)) for s in sets]))
    for batch in sets:
        if '通信配置' in batch['meta']:
            html.append('<p>'+esc(batch['name']+' · HCCL 节点 / 网卡 '+batch['meta']['通信配置'])+'</p>')
    if comparison:
        html.append(f'<p>按成功样本均值比较。改善率为当前相对基线的变化率，时延取反。低于 −{limit:g}% 标为劣化，高于 +{limit:g}% 标为提升。条件变化、缺测和单次测量请人工复核。</p>')
        if base['meta']!=data['meta']: html.append('<p class="bad">两次运行环境或采样参数存在差异，请先核对上表。</p>')
        if any(counts(s)[2]=='未知' for s in sets):
            html.append('<p>缺少完整执行计划，仅对已归档的数据比较，无法确认未归档的项目。</p>')
        ranked=sorted((r for r in diff if r[-2] is not None),key=lambda r:r[-2])[:8]
        if ranked:
            html.append('<h2>改善率最低的指标</h2><article>')
            scale=max(1,max(abs(r[-2]) for r in ranked))
            for r in ranked:
                x=r[-2]
                title=esc(' · '.join([r[0],r[1],r[4],r[5]+(' B' if r[5].isdigit() else ''),r[6]]))
                color='#c25420' if x< -limit else '#00786b' if x>limit else '#6083a1'
                width=abs(x)/scale*49
                html.append(f'<div style="display:flex;align-items:center;gap:10px"><div style="flex:1">{title}</div><div style="flex:1;background:#eef3fa"><div style="height:10px;background:{color};width:{width}%;margin-left:{50-width if x<0 else 50}%"></div></div><b style="width:85px;text-align:right">{x:+.2f}%</b></div>')
            html.append('</article>')
        html.append('<h2>指标变化</h2><input placeholder="筛选，如 劣化、ubmem、8,9">'+table(headers,sorted(diff,key=lambda r:(r[-2] is None,r[-2] or 0))))
    else:
        html.append('<h2>传输性能</h2><p>横轴按数据量档位等距排列，悬停查看数值。每图独立纵轴，曲线代表成功轮次均值。</p><section>'+''.join(charts(groups))+'</section>')
        if (out/'matrix.html').exists(): html.append('<p><a href="matrix.html">查看有向 P2P 热力图 ↗</a></p>')
        import hccl_report
        section, collective = hccl_report.render(out,data['rows'],table)
        html.append(section)
        import spikes
        section, extra = spikes.render(out,data['rows'],method,table)
        extra.update(collective)
        waves=dispatch.summary(data['rows'],data.get('times'))
        if len(waves)>1:
            extra['并发统计']=waves
            html.append('<h2>并发统计</h2><p>原生多卡只调用一条命令，共同窗口留空。多进程共同窗口只反映主机侧命令重叠。带宽与算力之和为估计，时延不求和。CV 为总体标准差除以均值。</p>'+table(waves[0],waves[1:]))
        html.append(section)
        stats=[[*key,len(v),mean(v),min(v),max(v),dispatch.method(key[0],key[3])] for key,v in groups.items()]
        power=[r for r in stats if r[0]=='flops']
        if power: html.append('<h2>逐卡算力</h2>'+table(['设备组','卡号','精度','单位','均值','同精度相对峰值'],[[r[3],r[4],r[5],r[7],r[9],'▰'*round(16*r[9]/max(x[9] for x in power if x[5:8]==r[5:8] and x[-1]==r[-1]))] for r in power]))
        html.append('<h2>指标明细</h2><input placeholder="筛选设备、精度或指标">'+table(keys+['次数','均值','最小','最大','实测方式'],stats))
    for s in sets:
        errors=[[r[0],*r[2:6],r[7],r[12],r[13],'FAIL'] for r in s['rows'] if r[11]!='PASS']
        if errors: html.append('<h2>异常 · '+esc(s['name'])+'</h2>'+table('序号 类型 方式 指标 设备组 规格 原因 日志 状态'.split(),errors))
    html.append('''<p>Ascend Bench · 本地生成　'''+datetime.now().strftime('%Y-%m-%d %H:%M')+'''</p><script>document.querySelectorAll('input').forEach(i=>i.oninput=()=>i.nextElementSibling.querySelectorAll('tbody tr').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(i.value.trim().toLowerCase())))</script></html>''')
    target=out/('comparison.html' if comparison else 'report.html')
    target.write_text(''.join(html),encoding='utf8')
    print(target)
    return extra

def cli(argv):
    p=argparse.ArgumentParser(prog='ascend-bench '+argv[0])
    if argv[0]=='baseline':
        p.add_argument('action',choices=['save'])
        p.add_argument('name')
        p.add_argument('source')
        a=p.parse_args(argv[1:])
        if not re.fullmatch(r'[\w.-]+',a.name): p.error('基线名仅允许文字、数字、点、横线、下划线')
        d=load(a.source)
        if not aggregate(d)[0] or counts(d)[1] or counts(d)[2] not in (0,'未知'): p.error('基线须含成功数据且无已知失败或待测项')
        d['source']=d['name']; d['name']=a.name
        path=Path('baselines')/(a.name+'.json')
        path.parent.mkdir(exist_ok=True)
        if path.exists(): p.error('同名基线已存在，请换名')
        with path.open('x') as f: json.dump(d,f,ensure_ascii=False)
        print(path)
    else:
        if argv[0]=='compare': p.add_argument('base')
        p.add_argument('current')
        p.add_argument('--threshold',type=float,default=5)
        p.add_argument('--output',type=Path)
        a=p.parse_args(argv[1:])
        if a.threshold<0 or not math.isfinite(a.threshold): p.error('阈值无效')
        out=a.output or Path('reports')/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        out.mkdir(parents=True,exist_ok=True)
        source=Path(a.current)/'matrix.html'
        if argv[0]=='report' and source.is_file() and source.resolve()!=(out/'matrix.html').resolve():
            import shutil
            shutil.copyfile(source,out/'matrix.html')
        page(out,load(a.current),load(a.base) if hasattr(a,'base') else None,a.threshold)
