"""Performance checkups and precise re-runs from saved plans. Never replay raw shell text."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import tempfile

import dispatch
import environment
import hardware
import health
import insights

FILES = ('health.html', 'health.json', 'health.xlsx', '体检明细.csv')


def _read(path, default=None):
    if path.is_symlink():
        raise ValueError('不支持链接的体检输入文件')
    if not path.exists():
        return default
    return insights.read(path)


def locate(source):
    import results
    folder = Path(source).expanduser().resolve()
    if folder.name in ('rows.json','batch.json') and folder.is_file():
        folder = folder.parent
    if (folder/'web.json').is_file():
        folder = results._batch(folder)
    if folder is None or not any((folder/f).is_file() for f in ('rows.json','batch.json')):
        raise ValueError('请选择含 rows.json、batch.json 或 Web 任务的结果目录')
    return folder


def _load(folder):
    import results
    import suites
    state = _read(folder/'batch.json')
    config = _read(folder/'config.json', {}) if state else {}
    tasks = suites.flatten(config) if config.get('tests') else []
    entries = state['tasks'] if state else [dict(name=folder.name, path='.')]
    items = {}
    pending = 0
    for i, entry in enumerate(entries,1):
        entry = dict(entry,name=entry.get('name') or entry.get('type') or f'任务 {i}')
        data = results._read(folder,entry)
        if not data:
            pending += entry.get('planned',0)
            continue
        path = data.pop('folder')
        task = _read(path/'task.json', {})
        plan = _read(path/'plan.json',[{},[]])
        items[i] = dict(entry=entry, spec=tasks[i-1] if i<=len(tasks) else {}, data=data,
                        args=task.get('args') or plan[0], jobs=plan[1],
                        routes=_read(path/'routes.json',{}))
    return (state or {}).get('name',folder.name), config, items, pending


def _earlier(folder):
    """Only prior complete results from the same location and launch interface."""
    import results
    is_web = (folder.parent/'web.json').is_file()
    current = folder.parent if is_web else folder
    pattern = 'web-*' if is_web else 'batch-*' if current.name.startswith('batch-') else '2*-*-*'
    if not is_web and not re.fullmatch(r'(?:batch-)?\d{8}-\d{6}-\d{6}',current.name):
        return
    earlier = sorted((p for p in current.parent.glob(pattern) if p.name < current.name
                      and not p.is_symlink() and p.is_dir()), reverse=True)
    for old in earlier[:20]:
        try:
            if is_web:
                if _read(old/'exit.json',{}).get('rc',0)!=0:
                    continue
                path = results._batch(old)
            else:
                path = old
            if path and _read(path/'batch.json',{}).get('status','PASS')=='PASS':
                yield old.name, path
        except (OSError, ValueError, KeyError, TypeError):
            continue


def _history(folder, items, profile, baseline):
    matches = {}
    if not baseline and not any(item['data']['meta'].get('CANN 版本') not in (None,'未记录','')
                                for item in items.values()):
        return matches
    if baseline:
        previous = locate(baseline)
        if previous == folder:
            raise ValueError('请选用其他历史结果作为基线')
        candidates = [(previous.name, previous)]
    else:
        candidates = _earlier(folder)
    groups = hardware.groups(profile or {})
    for name, old in candidates:
        if len(matches)==len(items):
            break
        try:
            _, config, previous, _ = _load(old)
            if groups != hardware.groups(config.get('profile') or {}):
                continue
            for idx, item in items.items():
                if idx in matches:
                    continue
                records = ((number, other['entry']['name'], other['data']) for number, other in previous.items()
                           if other['entry'].get('status','PASS')=='PASS')
                match = insights.historical_match(idx, item['entry']['name'], item['data'], records)
                if match:
                    matches[idx]=(name,*match)
        except (OSError, KeyError, TypeError, IndexError, AttributeError, ValueError):
            if baseline:
                raise ValueError('指定的历史基线不可读取或不完整')
    if baseline and len(matches)!=len(items):
        raise ValueError('基线与当前任务的主机、CANN、工具、拓扑、采样或实测指标不一致，或记录不完整')
    return matches


def inspect(source, *, options=None, profile=None, baseline=None):
    folder = locate(source)
    name, config, items, pending = _load(folder)
    opts = health.options({**(config.get('health') or {}), **(options or {})})
    profile = profile or config.get('profile')
    previous = _history(folder,items,profile,baseline)
    parts = []
    for idx,item in items.items():
        report = health.analyze(item['data'],task=item['spec'],profile=profile,options=opts,
                                baseline=previous[idx][2] if idx in previous else None)
        report.update(task=idx, name=item['entry']['name'])
        parts.append(report)
    report = health.combine(parts, name)
    report['options'] = opts
    if report['summary']['pending'] is not None:
        report['summary']['pending'] += pending
    report['baselines'] = [dict(task=i,name=src,source_task=n) for i,(src,n,_) in previous.items()]
    if len(previous)<len(items):
        report['notes'].append('未匹配完整同条件基线的任务跳过历史劣化判定。')
    if not items:
        report['notes'].append('没有可分析的原始样本，请先检查执行状态和日志。')
    for i, finding in enumerate(report['findings'],1):
        item = items[finding['task']]
        valid=bool(finding['jobs'] and item['args'] and item['jobs']) and all(
            isinstance(item['jobs'][j],list) and len(item['jobs'][j])==7 for j in finding['jobs'])
        finding.update(id=str(i), retestable=valid)
    # Batch summary updates display fields such as "actual" after aggregation.
    # Bind IDs to the samples, plans and findings, not mutable UI state or paths.
    source_data = [{k:v for k,v in item.items() if k!='entry'} for item in items.values()]
    raw = json.dumps([source_data, report, profile],sort_keys=True,ensure_ascii=False,default=str).encode()
    report['signature'] = hashlib.sha256(raw).hexdigest()
    return report,items,profile


def save(folder, report):
    """Replace derived files only. Never open a pre-existing file via a symlink."""
    folder = Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        health.write(Path(tmp),report)
        for filename in FILES:
            path = Path(tmp)/filename
            if path.is_file():
                path.replace(folder/filename)


def describe(report):
    s=report['summary']
    rate='未判定' if s['rate'] is None else f"{s['rate']:.2f}%"
    return (f"性能体检 · {s['total']} 项指标 · 异常 {s['anomalies']} · 执行失败 {s['errors']} "
            f"· 达标 {s['passed']} / {s['passed']+s['failed']} · 达标率 {rate}")


def generate(folder):
    report,_,_=inspect(folder)
    save(folder,report)
    print(describe(report),folder/'health.html')
    return report['summary']


def _rebuild(item, wave, groups):
    """Recover typed options, never the command string, output path or automatic selection."""
    args = item['args']
    first = wave[0]
    k,b,m,g,z = first[:5]
    cards = [card for j in wave for card in j[6]]
    if not cards or len(set(cards))!=len(cards) or any(j[:3]!=first[:3] or j[4]!=z for j in wave):
        raise ValueError('原始并发组无效，请核对计划')
    task = {field:args[field] for field in ('cards','repeat','warmup','timeout') if args.get(field) is not None}
    for key in ('target','unit'):
        if key in item['spec']:
            task[key]=item['spec'][key]
    task.update(type=k,execution='serial',name='复测 · '+str(item['entry']['name'])[:85])
    if k=='hccl':
        import diagnostics
        _, mpi, hccl = diagnostics.discover()
        if args.get('mpi_home')!=str(mpi) or args.get('hccl_dir')!=str(hccl):
            raise ValueError('HCCL 工具路径与原记录不一致或未记录，请核对 BENCH_MPI_HOME 和 BENCH_HCCL_DIR')
        for field in ('ranks','hosts','nic','iters','warmup_iters'):
            if args.get(field) is not None:
                task[field]=args[field]
        task.update(op=m,mode=b,dtype=g.split()[1],size=z,execution='auto')
        if args.get('ranks',16)<16:
            task['devices']=cards
        return task
    binary=Path(first[5][0]).name
    edition=args.get('edition')
    if edition not in ('enhanced','commercial'):
        edition='commercial' if binary==environment.STANDARD and k!='p2p' else 'enhanced'
    if environment.tool(k,b,edition)!=binary:
        raise ValueError('找不到与原始计划一致的 DMI 工具')
    task['edition']=edition
    if k=='flops':
        task['precision']=z
    else:
        task.update(backend=b,metric=m)
        if z!='ladder':
            task['size']=str(z)
    if k=='p2p' and len(wave)==1:
        task['pair']=cards
    else:
        task['devices']=cards
        if len(wave)>1:
            task['execution']='parallel'
            if k=='p2p':
                task.update(type='matrix',pairs=[j[3] for j in wave])
        elif dispatch.native(first):
            # A rejected list may have fallen back even if routes.json was lost.
            route=item['routes'].get('|'.join(first[:4]),{}).get('method')
            methods = {dispatch.group_label(mode,cards):mode for mode in ('parallel','native')}
            methods[','.join(cards)]='native'  # legacy list label
            observed = {methods.get(group) for group in groups}
            if len(observed)!=1 or None in observed or (route and route not in observed):
                raise ValueError('原始样本的实测卡组或并发方式与路由记录不一致，请核对原始数据')
            task['execution']=observed.pop()
    return task


def recipe(analysis, ids=None, signature=None):
    import batch
    import bench
    report,items,profile=analysis
    if signature is not None and signature!=report['signature']:
        raise ValueError('体检结果或原计划已更新，请重新查看后选择')
    eligible={f['id']:f for f in report['findings'] if f['retestable']}
    if ids is None:
        ids=list(eligible)
    if not isinstance(ids,list) or not ids or any(type(v) not in (int,str) or str(v) not in eligible for v in ids):
        raise ValueError('没有可复测的异常或所选编号无效，请检查报告和原始计划')
    chosen=[eligible[v] for v in dict.fromkeys(map(str,ids))]
    selected=defaultdict(set)
    for finding in chosen:
        selected[finding['task']].update(finding['jobs'])
    tasks=[]
    expected=[]
    for idx,indices in sorted(selected.items()):
        item=items[idx]
        args=argparse.Namespace(**item['args'])
        jobs=[tuple(j) for j in item['jobs']]
        if not all(type(n)==int and 0<=n<len(jobs) for n in indices):
            raise ValueError('异常项与原始计划不匹配')
        observed=defaultdict(set)
        for row in item['data']['rows']:
            observed[(row[0]-1)%len(jobs)].add(row[5])
        for ids_in_wave in dispatch.waves(args,jobs):
            if indices.intersection(ids_in_wave):
                wave=[jobs[i] for i in ids_in_wave]
                groups=set().union(*(observed[i] for i in ids_in_wave))
                tasks.append(_rebuild(item,wave,groups))
                expected.append({d for job in wave for d in job[6]})
    if len(tasks)>256:
        raise ValueError('复测计划超过 256 个任务，请分批选择异常项')
    cfg=dict(name='异常复测 · '+report['name'][:85],tests=tasks,health=report['options'])
    if profile:
        cfg['profile']=profile
    _,plans=batch.prepare(cfg,argparse.Namespace(devices=None,dry_run=True),bench)
    for scope,(_,_,row) in zip(expected,plans):
        if scope!=set(row['devices'].split(',')):
            raise ValueError('复测设备与原始计划不一致')
    locations=[items[i]['data'].get('location') for i in selected]
    if any(location!=locations[0] for location in locations):
        raise ValueError('不能混用不同 OS 的复测记录')
    if locations[0]:
        cfg['placement']=locations[0]
    note=(f"{len(chosen)} 个异常合并为 {len(tasks)} 个复测任务。"
          "保留原采样次数和实测方式，并发按完整组、阶梯按原命令复测。结果写入新目录。")
    return cfg,note


def from_yaml(config, source, *, platform=None):
    """Resolve file-relative CLI sources or a Web job ID within the authenticated service."""
    import batch
    batch.check_fields(config,{'retest','health'})
    request=config['retest']
    batch.check_fields(request,{'source','ids','signature'})
    if not isinstance(request.get('source'),str) or not request['source'].strip():
        raise ValueError('retest.source 需要原始结果目录')
    if platform is None:
        folder=locate(Path(source).parent/request['source'])
    else:
        import results
        folder=locate(results._folder(platform.root,request['source']))
        job=platform.status()
        if job.get('active') and job.get('id')==request['source']:
            raise ValueError('请等待本批次结束后再体检')
    if 'health' in config:
        health.options(config['health'])
    analysis,signature=_review_for_retest(folder,config.get('health'),request.get('ids'))
    cfg,note=recipe(analysis,request.get('ids'),request.get('signature',signature))
    if platform is None:
        print(note)
    return cfg


def _review_for_retest(root, options, ids, profile=None, baseline=None):
    # Display numbers are relative to an exact report. Never redirect a selected
    # number to another device when rows or the historical reference change.
    saved=_read(root/'health.json',{})
    signature=saved.get('signature') if ids is not None else None
    if not options:
        options=saved.get('options')
    return inspect(root,options=options,profile=profile,baseline=baseline),signature


def cli(argv,app):
    import batch
    command=argv[0]
    p=argparse.ArgumentParser(prog='ascend-bench '+command)
    p.add_argument('source',type=Path,help='单项、批次或 Web 原始结果目录')
    p.add_argument('--baseline',type=Path,help='指定同条件历史结果目录')
    p.add_argument('--profile',help='已保存的硬件规格名')
    p.add_argument('--peer-threshold',type=float)
    p.add_argument('--history-threshold',type=float)
    p.add_argument('--min-peers',type=int)
    p.add_argument('--method',choices=('mad','iqr'))
    p.add_argument('--no-spikes',action='store_true')
    p.add_argument('--output',type=Path)
    if command=='retest':
        p.add_argument('--site',type=Path,help='原任务使用的双 OS 站点')
        p.add_argument('--ids',help='报告中的异常编号，用英文逗号分隔，默认复测全部可复测异常')
        p.add_argument('--save',type=Path,help='仅保存可复用 YAML 方案')
        p.add_argument('--dry-run',action='store_true')
        p.add_argument('--yes',action='store_true')
    args=p.parse_args(argv[1:])
    opts={k:v for k,v in vars(args).items() if k in health.options() and v is not None}
    if args.no_spikes:
        opts['spikes']=False
    root=locate(args.source)
    profile=hardware.load(args.profile) if args.profile else None
    if command=='retest':
        analysis,signature=_review_for_retest(root,opts,args.ids,profile,args.baseline)
    else:
        analysis=inspect(root,options=opts,profile=profile,baseline=args.baseline)
    report=analysis[0]
    print(describe(report))
    for item in report['findings'][:30]:
        print('['+item['id']+']',item['name'],' · '.join(item['key']), ' / '.join(item['reasons']))
    if command=='health':
        dest=args.output or root
        save(dest,report)
        print(dest/'health.html')
        return
    cfg,note=recipe(analysis,[v.strip() for v in args.ids.split(',')] if args.ids is not None else None,signature)
    print(note)
    yaml=batch.dump_config(cfg)
    if args.save:
        with args.save.open('x',encoding='utf-8') as stream:
            stream.write(yaml)
        print(args.save)
        return
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'retest.yaml'
        path.write_text(yaml,encoding='utf-8')
        flags=['--output',str(args.output)] if args.output else []
        if args.site:
            flags+=['--site',str(args.site)]
        if args.dry_run:
            flags.append('--dry-run')
        if args.yes:
            flags.append('--yes')
        batch.cli(['run',str(path),*flags],app)


def menu(app, dry_run=False):
    source=input('单项、批次或 Web 结果目录（回车返回）> ').strip()
    if not source:
        return
    cli(['health',source],app)
    action=input('复测异常编号（逗号分隔，A 全部，回车返回）> ').strip()
    if action:
        cli(['retest',source]+([] if action.lower()=='a' else ['--ids',action])+
            (['--dry-run'] if dry_run else []),app)
