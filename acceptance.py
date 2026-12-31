"""Performance acceptance over explicit suites and selected raw result directories."""
import argparse
import base64
import json
import re
import socket
import tempfile
from collections import defaultdict
from datetime import datetime
from html import escape
from pathlib import Path
from statistics import mean

import batch
import dispatch
import galaxy
import report_templates
import hardware
import hccl
import insights
import runner
import suites

HEADER=['类型','方式','指标','设备组','设备或卡对','字节或精度','项目','单位']


def collect(paths, *, complete_groups=False):
    records=[]
    seen=set()
    for source in paths:
        path=Path(source).resolve()
        files=[path] if path.is_file() else sorted(path.rglob('rows.json'))
        if not files:
            raise ValueError('未找到 rows.json '+str(path))
        for f in files:
            if f.name!='rows.json' or f.resolve()!=f or not f.is_file():
                raise ValueError('请选择本地原始测试结果')
            if f in seen:
                continue
            seen.add(f)
            task=f.parent/'task.json'
            plan=f.parent/'plan.json'
            if task.is_symlink() or plan.is_symlink():
                raise ValueError('任务信息和执行计划不能是符号链接')
            meta=insights.read(task) if task.exists() else {}
            rows=insights.read(f)
            if not isinstance(rows,list):
                raise ValueError('原始数据须为 rows.json 数组')
            values,_=insights.aggregate(dict(rows=rows))
            waves=dispatch.summary(rows,insights.windows(f.parent))[1:]
            if complete_groups:
                # Reuse the exact membership check behind the concurrency report.
                # Partial waves from different files must not add up to a full group.
                complete={tuple(w[:8]) for w in waves}
                good=[r for r in rows if not dispatch.members(r[5]) or
                      tuple(r[1:6]+r[7:9]+[r[10]]) in complete]
                if len(good)!=len(rows):
                    values,_=insights.aggregate(dict(rows=good))
            args=meta.get('args',{})
            records.append(dict(path=str(f.parent),host=meta.get('host','未知'),peer=args.get('hosts',''),
                                location=meta.get('location'),
                                execution=args.get('execution'),
                                tools=insights.tool_keys(meta, rows, insights.read(plan)[1] if plan.is_file() else []),
                                edition=args.get('edition'),
                                attempts=[list(x) for x in sorted({(*r[2:6],'ladder' if r[3:5]==['acl','bw'] else str(r[7]))
                                                                    for r in rows if dispatch.members(r[5])})],
                                waves=waves,
                                failed=sum(r[11]!='PASS' for r in rows),
                                samples=[[list(k),v] for k,v in values.items()]))
    return records


def _check_tool(tools, key, tool):
    if tools.setdefault(key,tool) != tool:
        raise ValueError(f'{key[0]} {key[1]} 同一指标的测试工具不同或未记录，请按 DMI 工具分别验收')


def index(records, tools=None):
    if tools is None:
        tools={}
    data=defaultdict(list)
    sources=defaultdict(list)
    for i,rec in enumerate(records,1):
        for key,values in rec['samples']:
            _check_tool(tools,tuple(key),insights.tool_for(rec.get('tools',{}),key))
            data[tuple(key)].extend(values)
            sources[tuple(key)].append(str(i))
    return data,sources


def rate_summary(targets, values, profile=None, *, details=None):
    """Count each planned metric once. Without a suite, use the observed keys.

    targets maps an eight-field key to (repeat, target, unit). values contains
    successful raw samples. Optionally populate details for the UI and exports.
    """
    passed=failed=missing=unrated=0
    for key in targets or values:
        repeat,limit,unit=targets.get(key,(1,None,None))
        samples=values.get(key,[])
        avg=mean(samples) if samples else None
        source='手工' if unit else '仅采集'
        if unit and unit!=key[7]:
            limit,source=None,'仅采集'
        elif not unit and profile:
            k,b,m,g,_,z,item,u=key
            limit,source=hardware.match(profile,k,b,m,g,z,item,u)
        attainment=None
        if len(samples)<repeat:
            missing+=1
            verdict='缺样'
        elif limit is None:
            unrated+=1
            verdict=source
        else:
            lower=key[7] in ('ns','us')
            attainment=100*(limit/avg if lower else avg/limit)
            if (avg<=limit if lower else avg>=limit):
                passed+=1
                verdict='达标'
            else:
                failed+=1
                verdict='未达标'
        if details is not None:
            details[key]=dict(have=len(samples),required=repeat,mean=avg,limit=limit,
                              attainment=attainment,verdict=verdict,source=source)
    rated=passed+failed
    covered=rated+unrated
    total=covered+missing
    return dict(total=total,covered=covered,missing=missing,passed=passed,failed=failed,unrated=unrated,
                rate=round(100*passed/rated,2) if rated else None,
                coverage=round(100*covered/total,2) if total else None)


def rate_text(rates):
    def pct(key):
        return '—' if rates[key] is None else f'{rates[key]:g}%'
    covered=f"（{rates['covered']}/{rates['total']}）" if rates['total'] else ''
    rated=rates['passed']+rates['failed']
    ratio=f"（{rates['passed']}/{rated}）" if rated else ''
    return (f"覆盖率 {pct('coverage')}{covered} · 达标率 {pct('rate')}{ratio} · "
            f"达标 {rates['passed']} · 未达标 {rates['failed']} · 未设有效验收线 {rates['unrated']} · 缺样 {rates['missing']}")


def points(job,scope=None):
    k,b,m,g,z=job[:5]
    def key(d,size,item,unit):
        return (k,b,m,scope or g,d,str(size),item,unit)
    if dispatch.native(job):
        group=scope or dispatch.group_label('native',job[6])
        for card in job[6]:
            yield from points((k,b,m,card,z,[],[card]),group)
    elif k=='hccl':
        for size in hccl.sizes(z):
            yield key(g,size,'时延','us')
            yield key(g,size,'算法带宽','GB/s')
    elif k=='flops':
        yield key(g,z,'算力','TOPS' if z=='int8' else 'TFLOPS')
    elif m=='latency':
        yield key(g,z,'时延','ns')
    elif k=='p2p':
        for item in ('单向','双向'):
            yield key(g,z,item,'GB/s')
    elif z=='ladder':
        for power in range(1,26):
            yield key(g,2**power,'带宽','GB/s')
    else:
        for d in g.split(','):
            yield key(d,z,'带宽','GB/s')


def retry_task(item,job,repeat):
    k,b,m,g,z=job[:5]
    t={key:val for key,val in item.items() if key in batch.COMMON|{'name','unit','target'}}
    t.update(type=k,repeat=repeat)
    if k=='hccl':
        t.update({key:val for key,val in item.items() if key in batch.FIELDS[k]})
        t.update(mode=b,op=m,dtype=g.split()[1])
    else:
        t['pair' if k=='p2p' else 'devices']=g
        if k=='flops':
            t['precision']=z
        else:
            t.update(backend=b,metric=m)
            if z!='ladder':
                t['size']=str(z)
    return t


def prepare(cfg,records,action,app,template='',overwrite=False,pair='',library='',*,conditions=None):
    try:
        import openpyxl
    except ImportError as exc:
        raise ValueError('性能验收需要 openpyxl，请安装 requirements.txt') from exc
    if pair and (not re.fullmatch(r'(?:[0-9]|1[0-5]),(?:[0-9]|1[0-5])',pair) or len(set(pair.split(',')))!=2):
        raise ValueError('请选择有效有向卡对，例如 2,3')
    if action not in ('merge','test','missing'):
        raise ValueError('请选择 merge、test 或 missing')
    if action=='test':
        records=[]
    if action!='test' and not records:
        raise ValueError('请选择至少一个历史结果')
    if not cfg and action!='merge':
        raise ValueError('测试和补测需要方案')
    if len({rec['host'] for rec in records if rec['host']!='未知'})>1:
        raise ValueError('已选结果来自不同主机，请按主机分别验收')
    if len({json.dumps(rec.get('location'),sort_keys=True) for rec in records})>1:
        raise ValueError('结果来自不同 OS 或不同站点，请分别验收')
    if action=='missing' and any((rec.get('location') or {}).get('os') in ('os2','joint') for rec in records):
        raise ValueError('远端和联合任务不能用本机同号卡补测，请在原 OS 范围复测')
    peers={rec['peer'] for rec in records if rec['peer'] and any(
        row[0][0]=='hccl' and row[0][3].startswith('32P') for row in rec['samples'])}
    if len(peers)>1:
        raise ValueError('双机 HCCL 对端不一致，请分别验收')
    rules=None
    name=''
    if template and library:
        raise ValueError('请选择已保存的模板或上传一次性原表')
    if not template and library!='':
        template,rules,name=report_templates.manage(dict(op='resolve',name=library))
    if overwrite and not template:
        raise ValueError('覆盖需要先指定模板')
    if template and not name:
        galaxy.fill(base64.b64decode(template,validate=True),{})
    tools={}
    data,_=index(records,tools)
    targets={}
    automatic=set()
    required=set()
    pending=[]
    if cfg:
        if 'scenario' in cfg:
            settings=cfg.get('settings',{})
            if not isinstance(settings,dict) or settings.get('devices','auto')=='auto':
                raise ValueError('验收场景需要固定设备编号')
            cfg=batch.normalize(cfg)
        flat=suites.flatten(cfg)
        if any(t.get(k)=='auto' for t in flat for k in ('pair','devices')):
            raise ValueError('验收方案需要固定设备编号')
        args=argparse.Namespace(devices=None,dry_run=True)
        _,plans=batch.prepare(cfg,args,app)
        for item,(a,jobs,row) in zip(flat,plans):
            if a.kind!='hccl':
                item['edition']=a.edition
            before=len(pending)
            reusable=False
            scopes=dispatch.scopes(a,jobs)
            shortfall=0
            gaps_by_group=defaultdict(int)
            for pos,job in enumerate(jobs):
                scope=scopes.get(pos)
                keys=list(points(job,scope))
                route=a.execution
                candidates=keys
                if dispatch.native(job) and route=='auto':
                    alt=dispatch.group_label('parallel',job[6])
                    other=list(points(job,alt))
                    candidates=keys+other
                    have_native=any(key in data for key in keys)
                    have_parallel=any(key in data for key in other)
                    if action=='merge' and have_native and have_parallel:
                        keys.extend(other)
                    elif have_native:
                        route='native'
                    elif have_parallel:
                        scope,keys,route=alt,other,'parallel'
                    else:
                        automatic.update(keys)
                else:
                    required.update(keys)
                tool='HCCL' if job[0]=='hccl' else Path(job[5][0]).name
                for key in candidates:
                    _check_tool(tools,key,tool)
                if conditions is not None:
                    # Unlike an explicit CLI merge, project discovery must also
                    # match preheating and collective communication settings.
                    expected=(a.warmup,a.hosts if a.kind=='hccl' else '',a.nic if a.kind=='hccl' else '',tool)
                    for key in candidates:
                        if conditions.setdefault(key,expected)!=expected:
                            raise ValueError('同一指标的预热或通信参数不同，请拆成不同项目')
                need=0
                for key in keys:
                    spec=[a.repeat,item.get('target'),item.get('unit')]
                    if key in targets and targets[key]!=spec:
                        raise ValueError('同一指标存在不同轮次或目标，请拆分方案')
                    targets[key]=spec
                    reusable=reusable or key in data
                    need=max(need,a.repeat-len(data.get(key,[])))
                shortfall=max(shortfall,need)
                if action=='missing' and scopes and need and a.kind!='matrix':
                    devices=','.join(dispatch.members(scope)) if scope else job[3]
                    key=(devices,job[:3],job[4],route)
                    gaps_by_group[key]=max(gaps_by_group[key],need)
                if action=='missing' and need and not scopes:
                    if job[0]=='hccl':
                        for z in hccl.sizes(job[4]):
                            gap=max(a.repeat-len(data.get(key,[])) for key in keys if key[5]==str(z))
                            if gap>0:
                                pending.append(dict(retry_task(item,job,gap),size=str(z)))
                    else:
                        pending.append(retry_task(item,job,need))
            if action=='missing' and scopes and shortfall:
                # Preserve simultaneous peers even when only one metric is missing.
                if a.kind=='matrix' or not reusable:
                    pending.append(dict(item,repeat=shortfall))
                else:
                    for (devices,(kind,b,m),size,route),gap in gaps_by_group.items():
                        t={k:v for k,v in item.items() if k in batch.COMMON|{'name','unit','target'}}
                        t.update(type=kind,devices=devices,repeat=gap,execution=route)
                        if ',' not in devices:
                            t['execution']='serial'
                        if kind=='flops':
                            t.update(precision=size)
                        else:
                            t.update(backend=b,metric=m)
                            if size!='ladder':
                                t.update(size=str(size))
                        pending.append(t)
            elif action=='missing' and not reusable:
                pending[before:]=[item]
        if action=='test':
            pending=flat
    if action=='missing':
        for rec in records:
            if rec['host'] not in ('未知',socket.gethostname()):
                raise ValueError('补测不能复用其他主机的历史结果，请核对来源')
            for key,_ in rec['samples']:
                if key[0]=='hccl' and key[3].startswith('32P') and tuple(key) in targets:
                    if not rec['peer'] or any(batch.option('hosts',t.get('hosts',''))!=rec['peer']
                            for t in flat if t.get('ranks')==32):
                        raise ValueError('双机 HCCL 节点不一致或未知')
        pending=list({json.dumps(t,sort_keys=True):t for t in pending}.values())
        compact={}
        for t in pending:
            # Collapse just one dimension, never produce a Cartesian product.
            axis='precision' if t['type']=='flops' else 'size'
            if t['type']=='hccl' or t.get('type')=='matrix' or axis not in t or isinstance(t[axis],list) or t[axis]=='all':
                compact[len(compact)]=t
                continue
            stamp=json.dumps({k:v for k,v in t.items() if k!=axis},sort_keys=True)
            if stamp not in compact:
                compact[stamp]=dict(t,**{axis:[]})
            compact[stamp][axis].append(t[axis])
        pending=list(compact.values())
    if pending and len(pending)>256:
        raise ValueError('待测任务超过 256 项，请按设备组或测试方向拆分方案')
    missing=sum(len(data.get(k,[]))<v[0] for k,v in targets.items())
    # Copied global device lists must not become YAML anchors in the execution plan.
    todo=dict(name='性能验收',tests=json.loads(json.dumps(pending))) if pending else None
    if todo:
        for field in ('profile','health'):
            if field in cfg:
                todo[field]=cfg[field]
    context=dict(action=action,records=records,automatic=[list(k) for k in sorted(automatic)],
                 forced=[list(k) for k in sorted(automatic & required)],targets=[[list(k),v] for k,v in targets.items()],
                 target_tools=[tools[k] for k in targets],
                 config=cfg,rules=rules,library=name,template=template,overwrite=overwrite,pair=pair)
    note=f'历史来源 {len(records)} · 已有 {len(data)} 组 · 计划 {len(targets)} 组 · 缺样 {missing} 组'
    if name:
        note+=' · 报告模板 '+name
    return context,todo,note


def write(context,out,new=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill
    fresh=collect([new]) if new else []
    records=context['records']+fresh
    targets={tuple(k):spec for k,spec in context['targets']}
    tools=dict(zip(targets,context.get('target_tools',[])))
    data,sources=index(records,tools)
    # An automatic plan is provisional until the first real command. Only
    # actual auto attempts can change it; forced native/parallel stay distinct.
    forced={tuple(k) for k in context.get('forced',[])}
    attempted={tuple(x) for rec in fresh if rec.get('execution')=='auto'
               for x in rec.get('attempts',[])}
    for raw in context.get('automatic',[]):
        key=tuple(raw)
        alt=(*key[:3],key[3].replace('native:','parallel:'),*key[4:])
        size='ladder' if key[1:3]==('acl','bw') else key[5]
        if (*alt[:4],size) in attempted:
            spec=targets[key]
            if key in tools:
                _check_tool(tools,alt,tools[key])
            if alt in targets and targets[alt]!=spec:
                raise ValueError('回退后的验收线或轮次与多进程计划冲突，请拆分方案')
            targets[alt]=spec
            if key not in forced and (*key[:4],size) not in attempted:
                del targets[key]
    cfg=context['config'] or {}
    profile=cfg.get('profile')
    table=[HEADER+['样本数','原始均值','验收线','达成率(%)','结论','来源编号','目标来源','实测方式']]
    gaps=[HEADER+['要求轮次','成功样本','还缺']]
    trace=[['来源编号','主机','目录','测试工具','DMI 策略','有效指标组','失败记录数']]
    for i,r in enumerate(records,1):
        programs=r.get('tools',{})
        policy={'commercial':'商用版','enhanced':'增强版'}.get(r.get('edition'),'未记录') if programs else '—'
        trace.append([i,r['host'],r['path'],insights.tool_names(programs),policy,len(r['samples']),r['failed']])
    accepted={}
    assessed={}
    rates=rate_summary(targets,data,profile,details=assessed)
    for key,point in sorted(assessed.items()):
        have,repeat=point['have'],point['required']
        if have<repeat:
            gaps.append([*key,repeat,have,repeat-have])
        else:
            accepted[key]=point['mean']
        table.append([*key,have,point['mean'],point['limit'],point['attainment'],point['verdict'],
                      ','.join(sources[key]),point['source'],dispatch.method(key[0],key[3])])
    overview=[['计划项','已覆盖','覆盖率(%)','达标','未达标','未设有效验收线','缺样','达标率(%)'],
              [rates[k] if rates[k] is not None else '—' for k in
               ('total','covered','coverage','passed','failed','unrated','missing','rate')]]
    tables={'验收概览':overview,'性能验收':table,'缺失项':gaps,'数据来源':trace}
    details=[[i,*row] for i,rec in enumerate(records,1) for row in rec.get('waves',[])
             if not targets or any((*row[1:5],d,str(row[5]),*row[6:8]) in targets for d in dispatch.members(row[4]))]
    if details:
        tables['并发统计']=[['来源编号',*dispatch.summary([])[0]],*details]
    # A commercial serial result must not serve as an enhanced concurrent reference.
    parallel=dispatch.retention({})
    for program in sorted(set(tools.values())):
        parallel.extend(dispatch.retention({k:v for k,v in accepted.items() if tools[k]==program})[1:])
    if len(parallel)>1:
        tables['并发对照']=parallel
    out.mkdir(mode=0o700,parents=True,exist_ok=False)
    if context['template']:
        pair=context.get('pair')
        fill_values={k:v for k,v in accepted.items() if k[0]!='p2p' or not pair or k[4]==pair}
        source=base64.b64decode(context['template'])
        if context.get('rules'):
            raw,log=report_templates.custom(source,context['rules'],fill_values,context['overwrite'])
            filename='project.xlsx'
        else:
            raw,log=galaxy.fill(source,fill_values,context['overwrite'])
            filename='galaxy.xlsx'
        (out/filename).write_bytes(raw)
        if context.get('library'):
            tables['报告模板']=[['模板名称','文件','自定义映射数'],[context['library'],filename,len(context.get('rules') or [])]]
        tables['回填记录']=log
    summary=rate_text(rates)
    if '回填记录' in tables:
        summary+=f' · 原表写入 {sum(r[-1] in ("写入","新增明细") for r in log)} 格'
    title='性能验收报告'
    project=context.get('project')
    if project:
        title=escape(project)+' · '+title
        tables['验收项目']=[['项目名称','测试方案','硬件规格','报告模板'],
                         [project,cfg.get('name',''),(profile or {}).get('name',''),context.get('library','')]]
    book=Workbook()
    book.remove(book.active)
    html=['<!doctype html><meta charset="utf-8"><title>'+title+'</title><style>body{margin:4%;font:15px system-ui;color:#193750}table{border-collapse:collapse;white-space:nowrap}td,th{padding:8px}th{background:#17354d;color:white;position:sticky;top:0}tr:nth-child(even){background:#edf5f7}.scroll{overflow:auto;max-height:65vh}</style>',
          '<h1>'+title+'</h1><p>'+summary+'</p><p>覆盖率按采齐样本的指标数除以计划指标数计算。达标率仅统计已采齐且有有效验收线的指标，无可判定项时显示 —。按设备或卡对、档位和实测方式分组，成功样本等权平均。缺样不回填。</p>']
    if profile:
        html.append('<p>'+escape(hardware.summary(profile))+'</p>')
        hardware.sheets(book,profile)
    for i,(name,rows) in enumerate(tables.items()):
        ws=book.create_sheet(name,i)
        for row in rows:
            ws.append(batch.spreadsheet_safe(row))
        for cell in ws[1]:
            cell.fill=PatternFill('solid',fgColor='16354E')
            cell.font=Font(bold=True,color='FFFFFF')
            ws.column_dimensions[cell.column_letter].width=54 if cell.value=='目录' else 18
        ws.freeze_panes='B2'
        ws.auto_filter.ref=ws.dimensions
        html.append('<h2>'+name+'</h2>'+insights.table(rows[0],rows[1:]))
    book.save(out/'acceptance.xlsx')
    (out/'report.html').write_text(''.join(html),encoding='utf8')
    result=dict(summary=summary,rates=rates,action=context['action'],tables=tables,config=cfg)
    if project:
        result['project']=project
    runner.save(out/'acceptance.json',result)
    print(summary,out/'acceptance.xlsx')
    return summary


def folder(root):
    return root/datetime.now().strftime('accept-%Y%m%d-%H%M%S-%f')


def cli(argv,app):
    p=argparse.ArgumentParser(prog='ascend-bench accept')
    p.add_argument('config',nargs='?',type=Path)
    p.add_argument('--action',choices=['merge','test','missing'],default='merge')
    p.add_argument('--history',type=Path,nargs='+',action='extend',default=[])
    choice=p.add_mutually_exclusive_group()
    choice.add_argument('--galaxy',type=Path)
    choice.add_argument('--report-template',help='已保存的项目模板名，省略时使用默认模板')
    choice.add_argument('--no-template',dest='report_template',action='store_const',const='')
    p.add_argument('--galaxy-pair',default='',help='原表 P2P 只使用指定有向卡对，如 2,3')
    p.add_argument('--overwrite',action='store_true')
    p.add_argument('--profile')
    p.add_argument('--devices',help='按顺序替换方案中的卡组或卡对')
    p.add_argument('--dry-run',action='store_true')
    p.add_argument('--yes',action='store_true')
    p.add_argument('--output',type=Path,default=Path('results'))
    args=p.parse_args(argv)
    if args.galaxy and args.galaxy.stat().st_size>8*1024**2:
        p.error('原表最大 8 MiB')
    if args.action=='test' and args.history:
        p.error('全测不使用历史结果，请移除 --history 或选择 missing')
    cfg=batch.load_config(args.config) if args.config else None
    if args.devices:
        if not cfg:
            p.error('--devices 需要指定目标方案')
        if 'scenario' in cfg:
            cfg.setdefault('settings',{})['devices']=args.devices
        else:
            cfg=suites.select(cfg,list(range(1,len(cfg['tests'])+1)),args.devices)
    if cfg and args.profile:
        hardware.attach(cfg,args.profile)
    template=base64.b64encode(args.galaxy.read_bytes()).decode() if args.galaxy else ''
    ctx,todo,note=prepare(cfg,collect(args.history),args.action,app,template,args.overwrite,args.galaxy_pair,args.report_template)
    if args.profile and not cfg:
        ctx['config']=dict(profile=hardware.load(args.profile))
    print(note)
    if args.dry_run and args.action!='test':
        targets={tuple(k):spec for k,spec in ctx['targets']}
        print(rate_text(rate_summary(targets,index(ctx['records'])[0],(ctx['config'] or {}).get('profile'))))
    if not todo:
        if not args.dry_run:
            write(ctx,folder(args.output))
        return
    with tempfile.TemporaryDirectory() as tmp:
        args.config=Path(tmp)/'run.yaml'
        args.config.write_text(batch.dump_config(todo))
        args.devices=None
        args.acceptance=ctx
        batch.execute(args,app)


def menu(app):
    import shlex
    print('1 合并历史   2 一键测试   3 补测缺失项   4 报告模板管理')
    print('管理命令示例  save 项目A 表格.xlsx --mapping 映射.json --default | list | show 名称 | default 名称 | clear | delete 名称')
    choice=input('选择操作，回车返回 > ').strip()
    if choice=='4':
        try:
            report_templates.cli(shlex.split(input('report-template > ')) or ['list'])
        except SystemExit:
            pass
        return
    action={'1':'merge','2':'test','3':'missing'}.get(choice)
    if not action:
        return
    argv=['--action',action]
    cfg=input('方案 YAML 或 Excel 路径（合并时可留空，测试默认双卡综合）> ').strip()
    if cfg or action!='merge':
        argv.insert(0,cfg or str(batch.TEMPLATES/'acceptance.yaml'))
        ids=input('指定卡号或卡对（回车保留）> ').strip()
        if ids:
            argv+=['--devices',ids]
    if action!='test':
        for path in shlex.split(input('历史目录，多个用空格分隔 > ')):
            argv+=['--history',path]
    profile=input('硬件规格名称，回车保留 > ').strip()
    if profile:
        argv+=['--profile',profile]
    items=report_templates.manage({})['items']
    for item in items:
        print('*' if item['default'] else '-',item['name'])
    source=input('模板名称，回车用默认，- 跳过，@路径 临时上传银河 PR > ').strip()
    if source=='-':
        argv+=['--no-template']
    elif source or any(i['default'] for i in items):
        if source.startswith('@'):
            argv+=['--galaxy',source[1:]]
        elif source:
            argv+=['--report-template',source]
        pair=input('回填 P2P 卡对，例如 2,3（回车跳过冲突）> ').strip()
        if pair:
            argv+=['--galaxy-pair',pair]
        if input('允许在副本内更新已有实测数值？输入 y > ')=='y':
            argv+=['--overwrite']
    cli(argv,app)
