"""Validated, sequential benchmark suites using the single-job runner."""
import argparse
import csv
import json
import re
import subprocess
import sys
from datetime import datetime
from html import escape
from pathlib import Path

import hccl_report
import insights
import runner
import spikes
import suites
import hardware
import catalog
import dispatch
import environment
import selection
import scenarios
from version import VERSION

TEMPLATES = Path(__file__).resolve().parent / 'templates'
COMMON = {'execution','concurrency','repeat', 'warmup', 'timeout', 'wait', 'cards','edition'} | selection.OPTIONS
FIELDS = {
    'h2d': {'backend', 'metric', 'devices', 'size'},
    'd2h': {'backend', 'metric', 'devices', 'size'},
    'flops': {'devices', 'precision'},
    'p2p': {'pair', 'backend', 'metric', 'size'},
    'matrix': {'devices', 'backend', 'metric', 'size', 'pairs'},
    'hccl': {'devices', 'dtype', 'iters', 'warmup_iters', 'op', 'mode', 'hosts', 'nic', 'ranks', 'size'},
}


def dump_config(config):
    """Expand repeated device lists. load_config deliberately rejects YAML aliases."""
    import yaml

    class SuiteDumper(yaml.SafeDumper):
        def ignore_aliases(self, data):
            return True

    return yaml.dump(config, Dumper=SuiteDumper, allow_unicode=True, sort_keys=False)


def load_config(path):
    # Accept legacy paths to bundled UBMEM templates without listing duplicates.
    if not path.exists() and path.parent.resolve()==TEMPLATES/'developer' and path.suffix=='.yaml':
        path=TEMPLATES/path.name
    if path.suffix.lower()=='.xlsx':
        if path.stat().st_size>350000:
            raise ValueError('方案文件过大')
        return suites.read(path.read_bytes())
    try:
        import yaml
    except ImportError:
        raise ValueError('运行 YAML 需要 PyYAML，请安装 requirements.txt 中的依赖')

    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep)
            if len(mapping) != len(node.value):
                raise ValueError('YAML 中存在重复字段')
            return mapping

    if path.stat().st_size > 262144:
        raise ValueError('配置超过 256 KiB')
    text = path.read_text(encoding='utf-8-sig')
    try:
        if any(isinstance(t, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken)) for t in yaml.scan(text)):
            raise ValueError('请展开 YAML 锚点和别名')
        return yaml.load(text, Loader=Loader)
    except (yaml.YAMLError, RecursionError) as error:
        raise ValueError(f'YAML 格式错误 {error}') from error


def check_fields(obj, allowed):
    if not isinstance(obj, dict):
        raise ValueError('需要 YAML 键值映射')
    unknown = set(obj)-allowed
    if unknown:
        raise ValueError('不支持的字段 '+', '.join(map(str, unknown)))


def label(text):
    if not isinstance(text, str) or not text.strip() or len(text)>100 or not text.isprintable():
        raise ValueError('名称需为 1–100 个可打印字符')
    return text.strip()


def option(key, value):
    if key=='pairs':
        if isinstance(value,str):
            value=value.split(';')
        if not isinstance(value,list) or not 1<=len(value)<=256 or any(
                not isinstance(pair,str) or not re.fullmatch(r'(?:0|[1-9]\d*),(?:0|[1-9]\d*)',pair)
                for pair in value):
            raise ValueError('矩阵复测 pairs 请指定有向卡对，如 ["8,9","10,11"]')
        return value
    if key=='edition':
        if value not in environment.EDITIONS:
            raise ValueError('edition 需要 auto / commercial / enhanced')
        return value
    if key=='strategy':
        if value not in ('first','topology'):
            raise ValueError('strategy 需要 first / topology')
        return value
    if key=='pool':
        return ','.join(sorted(selection.ids(value),key=int))
    if key=='execution':
        if value not in dispatch.MODES:
            raise ValueError('execution 需要 auto / serial / parallel / native')
        return value
    if key in COMMON or key in ('ranks','iters','warmup_iters'):
        lower = 0 if key in ('warmup','wait','warmup_iters') else 1
        if type(value) is not int or not lower <= value <= (256 if key in ('cards','concurrency','count') else 100000):
            raise ValueError('数值越界或不是整数 '+key)
        return value
    values = value if isinstance(value,list) else [value]
    if not values or any(type(v) not in (str,int) or not str(v).strip() for v in values):
        raise ValueError('无效参数 '+key)
    result = ','.join(str(v) for v in values)
    if key in ('devices','pair') and result != 'auto' and not re.fullmatch(r'(?:0|[1-9]\d*)(?:,(?:0|[1-9]\d*))*',result):
        raise ValueError('请指定明确卡号列表或 auto')
    return result


def normalize(config, args=None, *, allowed=None, picker=None):
    """Expand a scene or freeze automatic selections before preview, storage or execution."""
    check_fields(config, {'name','settings','tests','profile','scenario','health'})
    if 'health' in config:
        import health
        health.options(config['health'])
    if 'profile' in config:
        hardware.check(config['profile'])
    settings=config.get('settings',{})
    check_fields(settings, COMMON | {'devices'})
    for key,value in settings.items():
        option(key,value)
    overrides={k:getattr(args,k) for k in (*selection.OPTIONS,'edition','wait','devices')
               if getattr(args,k,None) is not None}
    for key,value in overrides.items():
        option(key,value)
    if picker is None:
        picker=selection.Picker(allowed, getattr(args,'dry_run',True), config.get('profile'))
    if 'scenario' in config:
        check_fields(config, {'scenario','name','settings','profile','health'})
        name=config['scenario']
        spec=next((s for s in scenarios.catalog() if s['id']==name),None)
        if not spec:
            raise ValueError('未知测试场景，请运行 ascend-bench scenes')
        opts={**settings,**overrides}
        if spec['enhanced_only'] and environment.resolve(opts.get('edition','auto'))=='commercial':
            raise ValueError('商用版仅支持串行，多卡并发对照需要增强版 ascend-dmi-ub')
        if opts.get('devices','auto')=='auto':
            opts['devices']=picker.pick(opts,spec['min_cards'])
            for key in selection.OPTIONS:
                opts.pop(key,None)
        elif selection.OPTIONS.intersection(opts):
            raise ValueError('固定卡号不能使用自动选卡参数')
        recipe={k:v for k,v in config.items() if k!='health'}
        expanded=scenarios.expand(dict(recipe,settings=opts))
        if 'health' in config:
            expanded['health']=config['health']
        return expanded
    tasks=suites.flatten(config)
    if not overrides and not any(t.get('devices')=='auto' or t.get('pair')=='auto'
                                 or selection.OPTIONS.intersection(t) for t in tasks):
        return config
    for task in tasks:
        kind=task['type']
        if kind not in FIELDS:
            raise ValueError('未知测试类型')
        if kind in ('p2p','hccl') and 'devices' in overrides:
            raise ValueError('--devices 不能覆盖 p2p 或 hccl，请编辑配置')
        task.update(overrides)
        field='pair' if kind=='p2p' else 'devices'
        if task.get(field)=='auto':
            if 'pairs' in task:
                raise ValueError('复测卡对不能自动换卡')
            if kind=='hccl':
                raise ValueError('HCCL 请指定物理卡号')
            opts={k:option(k,v) for k,v in task.items() if k in COMMON}
            task[field]=picker.pick(opts,2 if kind in ('p2p','matrix') else 1,kind=='p2p')
            for key in selection.OPTIONS:
                task.pop(key,None)
        elif selection.OPTIONS.intersection(task):
            raise ValueError('count、pool 和 strategy 需要 devices: auto 或 pair: auto')
    return {**{k:v for k,v in config.items() if k!='settings'},'tests':tasks}


def prepare(config, args, app):
    return plan_fixed(normalize(config,args),args.dry_run,app)


def plan_fixed(config, dry_run, app, *, quiet=False):
    """Generate commands only after all tasks have explicit, checked device IDs."""
    name = label(config.get('name','Ascend Bench'))
    settings = config.get('settings',{})
    tests = config['tests']
    planned = []
    for index, item in enumerate(tests,1):
        try:
            kind = item.get('type') if isinstance(item,dict) else None
            if not isinstance(kind,str) or kind not in FIELDS:
                raise ValueError('未知测试类型')
            check_fields(item, COMMON | FIELDS[kind] | {'type','name','target','unit'})
            suites.validate(item)
            title = label(item.get('name',kind))
            opts = {**settings, **item}
            if kind in ('hccl','p2p'):
                opts.pop('devices',None)
                if kind=='hccl' and 'devices' in item:
                    if item['devices']=='auto':
                        raise ValueError('HCCL 请指定物理卡号')
                    opts['devices']=item['devices']
            else:
                if 'devices' not in opts:
                    raise ValueError('请指定 devices')
            if kind=='p2p' and 'pair' not in opts:
                raise ValueError('请指定 pair')
            a = app.parser_for_tests().parse_args([kind])
            if quiet:
                a.quiet=True
            for k,v in opts.items():
                if k not in ('name','type','unit','target'):
                    setattr(a,k,option(k,v))
            if kind=='hccl':
                if a.ranks==32 and not a.hosts:
                    raise ValueError('32 卡需要指定 hosts')
                if not dry_run and any(h in ('192.0.2.1','192.0.2.2') for h in a.hosts.split(',')):
                    raise ValueError('请先替换 HCCL 示例地址')
            elif kind!='flops':
                allowed = [(b,m) for t,b,m in app.TESTS if t==('p2p' if kind=='matrix' else kind)]
                for n,key in enumerate(('backend','metric')):
                    val = getattr(a,key)
                    if val!='all' and not set(val.split(',')) <= {t[n] for t in allowed}:
                        raise ValueError('不支持的 '+key)
            jobs = runner.build_jobs(a,app.plan)
            dispatch.waves(a,jobs)
            for idx,attr in [(1,'backend'),(2,'metric')]:
                val = getattr(a,attr)
                if val!='all' and not set(val.split(',')) <= {j[idx] for j in jobs}:
                    raise ValueError('参数组合不匹配 '+attr)
            devices = sorted({d for job in jobs for d in job[6]},key=int)
            row = dict(id=index, name=title, type=kind, devices=','.join(devices),
                       planned=len(jobs)*a.repeat, status='未执行', reason='', path='')
            planned.append((a,jobs,row))
        except ValueError as e:
            raise ValueError(f'第 {index} 项 {e}') from e
    return name, planned


def spreadsheet_safe(row):
    return ["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v for v in row]


def summary(root, state):
    head = ['序号','任务','类型','设备','计划','成功','失败','未完成','状态','说明','子报告','实测方式']
    overview = [head]
    stats = [['序号','任务']+spikes.KEYS+spikes.STATS]
    events = [['序号','任务']+spikes.KEYS+spikes.EVENTS]
    links = []
    collective = {}
    for entry in state['tasks']:
        folder = root/entry['path'] if entry['path'] else None
        ok = bad = 0
        link = ''
        if folder and (folder/'rows.json').is_file():
            data = insights.load(folder)
            ok,bad,_ = insights.counts(data)
            entry['actual']=data['meta']['实测方式']
            tables,_ = spikes.analyze(data['rows'],'mad')
            details=hccl_report.tables(data['rows'])
            parallel=dispatch.summary(data['rows'],data.get('times'))
            if len(parallel)>1:
                details['并发统计']=parallel
            for name, values in details.items():
                target = collective.setdefault(name,[['序号','任务']+values[0]])
                target.extend([[entry['id'],entry['name'],*r] for r in values[1:]])
            for tab,key in [(stats,'性能分布'),(events,'尖峰明细')]:
                tab.extend([[entry['id'],entry['name'],*r] for r in tables[key][1:]])
            if ok+bad==entry['planned'] and entry['status'] in ('暂停','FAIL') and entry['reason'] in ('设备暂不可用','手动中断','请检查子任务日志'):
                entry['status'] = 'FAIL' if bad else 'PASS'
                if not bad:
                    entry['reason'] = ''
            if (folder/'report.html').is_file():
                link = entry['path']+'/report.html'
                links.append(f'<a href="{escape(link)}">{entry["id"]} · {escape(entry["name"])}</a>')
        overview.append([entry[k] for k in ('id','name','type','devices','planned')]+
                        [ok,bad,entry['planned']-ok-bad,entry['status'],entry['reason'],link,entry.get('actual','')])
    if state['tasks'] and all(row['status']=='PASS' for row in state['tasks']):
        state['status']='PASS'
    if state['status']!='运行中':
        import checkup
        state['health']=checkup.generate(root)
        links.insert(0,'<a href="health.html">性能体检与异常明细</a>')
    tables = {'批次汇总':overview,'性能分布':stats,'尖峰明细':events}
    tables.update(collective)
    config = insights.read(root/'config.json') if (root/'config.json').is_file() else None
    if config:
        results,details=suites.assess(config,state,stats)
        tables['验收汇总']=[['序号','任务','目标值','单位']+suites.RESULT]+[
            [e['id'],e['name'],t.get('target'),t.get('unit')]+r
            for e,t,r in zip(state['tasks'],config['tests'],results)]
        tables['验收明细']=details
        state['acceptance']=[r[-1] for r in results]
    for title, rows in tables.items():
        with (root/(title+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
            csv.writer(stream).writerows(map(spreadsheet_safe,rows))
    body = [f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Ascend Bench {VERSION}</title>',
            '<style>body{margin:4%;font:15px system-ui;color:#17314b}a{color:#00786b} .scroll{overflow:auto;max-height:60vh}table{border-collapse:collapse;white-space:nowrap}td,th{padding:9px}th{position:sticky;top:0;background:#17314b;color:white}tr:nth-child(even){background:#edf4fb}.bad{color:#ad3417}</style>',
            f'<h1>{escape(state["name"])} · {escape(state["status"])}</h1>',
            f'<p>Ascend Bench {VERSION} · {len(overview)-1} 项任务 · {len(stats)-1} 组指标 · {len(events)-1} 个尖峰</p>',
            '<p>按计划计数，原生回退整组计一次，预热不计。PASS 表示执行和解析成功。各任务独立统计，默认 MAD，少于 10 条成功样本不判尖峰。</p>',
            ' &nbsp; '.join(links)]
    for title,rows in tables.items():
        body.append('<h2>'+title+'</h2>'+insights.table(rows[0],rows[1:]))
    (root/'report.html').write_text(''.join(body)+'</html>',encoding='utf8')
    try:
        from openpyxl import Workbook
    except ImportError:
        return
    book = Workbook()
    book.remove(book.active)
    for title,rows in tables.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(spreadsheet_safe(row))
        sheet.freeze_panes = 'C2'
        sheet.auto_filter.ref = sheet.dimensions
    if config:
        suites.sheet(book,dict(config,name=state['name']),results)
    book.save(root/'batch.xlsx')


def execute(args, app):
    source = dict(scenario=args.scenario,settings=args.options) if hasattr(args,'scenario') else load_config(args.config)
    if isinstance(source,dict) and 'retest' in source:
        import checkup
        if any(getattr(args,k,None) is not None for k in (*selection.OPTIONS,'edition','devices','profile')):
            raise ValueError('异常复测保留原设备、测试工具和验收线，不能覆盖')
        source=checkup.from_yaml(source,args.config)
    if getattr(args,'os',None) or getattr(args,'site',None) or (isinstance(source,dict) and 'placement' in source):
        import dual_cli
        return dual_cli.batch_run(source,args)
    cfg = normalize(hardware.attach(source,getattr(args,'profile',None)),args)
    if cfg.get('profile'):
        print(hardware.summary(cfg['profile']))
    name, tasks = plan_fixed(cfg, args.dry_run, app)
    print(name, '任务数',len(tasks),'正式计划数',sum(t[2]['planned'] for t in tasks))
    for a,jobs,row in tasks:
        task=cfg['tests'][row['id']-1]
        print(catalog.describe(a.kind,jobs[0][1],jobs[0][2]))
        if 'target' in task:
            print('验收目标',task['target'],task['unit'])
        elif cfg.get('profile'):
            for line in hardware.preview(cfg['profile'],dispatch.scoped_jobs(a,jobs)):
                print(line)
        print(row['id'],row['name'],a.kind,'设备',row['devices'],'预热',a.warmup,'重复',a.repeat,a.edition if a.kind!='hccl' else 'HCCL',dispatch.describe(a,jobs))
        for job in jobs if args.dry_run else jobs[:1]:
            print(dispatch.preview(a,job))
    if args.dry_run:
        return
    # A mixed scene may depend on both DMI executables. Check the whole batch
    # before claiming any devices, and check again in the single-task runner.
    tools={environment.tool(a.kind,j[1],a.edition)
           for a,jobs,_ in tasks if a.kind!='hccl' for j in jobs}
    issues=[msg for tool in sorted(tools) if (msg:=environment.issue(tool))]
    if issues:
        raise ValueError(' / '.join(issues))
    if not args.yes and input('已获得上述全部资源的使用权？输入 y 串行启动 > ')!='y':
        raise SystemExit(2)
    root = args.output/datetime.now().strftime('batch-%Y%m%d-%H%M%S-%f')
    root.mkdir(parents=True,mode=0o700)
    print('批次目录',root,flush=True)
    state = dict(version=VERSION,name=name,status='运行中',tasks=[x[2] for x in tasks])
    runner.save(root/'config.json',cfg)
    runner.save(root/'batch.json',state)
    context=getattr(args,'acceptance',None)
    if getattr(args,'accept_context',None):
        context=insights.read(args.accept_context)
    for a,jobs,row in tasks:
        dest = root/f'{row["id"]:03}-{a.kind}'
        a.output, a.yes = str(dest), True
        row['status'] = '运行中'
        runner.save(root/'batch.json',state)
        rc = 0
        try:
            runner.run(a,app.plan,app.parse,app.report)
        except SystemExit as ex:
            rc = ex.code or 1
            row['reason'] = '设备暂不可用' if rc==2 else '请检查子任务日志'
        except KeyboardInterrupt:
            rc,row['reason'] = 130,'手动中断'
        except (ValueError,OSError,subprocess.TimeoutExpired) as ex:
            rc,row['reason'] = 1,str(ex)[:400]
        finally:
            if not rc and sys.exc_info()[0] is not None:
                rc,row['reason'] = 1,'运行异常'
            folders = sorted(dest.glob('*/rows.json'))
            if folders:
                row['path'] = str(folders[-1].parent.relative_to(root))
            if not rc and not folders:
                rc,row['reason'] = 1,'未生成结果'
            row['status'] = '暂停' if rc in (2,130) else 'FAIL' if rc else 'PASS'
            state['status'] = row['status'] if rc or row is tasks[-1][2] else '运行中'
            runner.save(root/'batch.json',state)
            summary(root,state)
            runner.save(root/'batch.json',state)
        if context and (rc or row is tasks[-1][2]):
            import acceptance
            acceptance.write(context,root/'acceptance',root if any(root.rglob('rows.json')) else None)
        if rc:
            print(row['status'],row['reason'])
            raise SystemExit(rc)
    print('验收结论',state.get('acceptance',[]))
    print(root/'report.html')


def scene_menu(app,opts):
    edition=input('DMI 版本 auto / commercial / enhanced，回车自动 > ').strip() or opts.edition
    choices=list_scenes(edition)
    n=input('选择场景编号，回车返回 > ').strip()
    if not n:
        return
    if not n.isdigit() or not 1<=int(n)<=len(choices):
        raise ValueError('场景编号无效')
    scene=choices[int(n)-1]
    ids=input('已授权卡号，如 8,9，回车自动选择 > ').strip() or 'auto'
    argv=['scene',scene['id'],'--edition',edition,'--devices',ids,'--output',str(opts.output)]
    if ids=='auto':
        selection_args=argparse.Namespace(kind='scene',count=opts.count or scene['min_cards'],
                                         pool=opts.pool,strategy=opts.strategy,wait=opts.wait)
        selection.prompt(selection_args)
        for key in ('pool','count','wait','strategy'):
            if getattr(selection_args,key):
                argv.extend(['--'+key,str(getattr(selection_args,key))])
    if opts.dry_run:
        argv.append('--dry-run')
    cli(argv,app)


def list_scenes(edition):
    active=environment.resolve(edition)
    caps=environment.capabilities()
    print('当前策略',active,'·', ' · '.join(name+(' 缺失或不可用' if spec['issue'] else ' 就绪')
                                      for name,spec in caps['tools'].items()))
    items=scenarios.catalog()
    for i,spec in enumerate(items,1):
        warning='（需增强版）' if spec['enhanced_only'] and active=='commercial' else ''
        print(i,spec['id'],spec['name'],str(spec['min_cards'])+' 卡起',spec['description'],warning)
    return items


def cli(argv,app):
    if argv[0]=='templates':
        for path in sorted(TEMPLATES.glob('*.yaml')):
            print(path)
        return
    parser = argparse.ArgumentParser(prog='ascend-bench '+argv[0])
    if argv[0]=='scenes':
        parser.add_argument('--edition', choices=environment.EDITIONS,default='auto')
        list_scenes(parser.parse_args(argv[1:]).edition)
        return
    if argv[0] in ('suite','run','scene'):
        parser.add_argument('--profile')
    if argv[0]=='suite':
        parser.add_argument('config',type=Path,nargs='?')
        parser.add_argument('--save',type=Path)
        parser.add_argument('--select')
        parser.add_argument('--devices',default='')
        a=parser.parse_args(argv[1:])
        if not a.config:
            return suites.menu(app)
        cfg=hardware.attach(load_config(a.config),a.profile)
        if 'scenario' in cfg:
            cfg=normalize(cfg,argparse.Namespace(devices=a.devices or None,dry_run=True))
            a.devices=''
        check_fields(cfg,{'name','settings','tests','profile','health'})
        ids=list(map(int,a.select.split(','))) if a.select else list(range(1,len(cfg['tests'])+1))
        cfg=suites.select(cfg,ids,a.devices)
        prepare(cfg,argparse.Namespace(devices=None,dry_run=True),app)
        if not a.save or a.save.suffix not in ('.yaml','.xlsx'):
            raise ValueError('请用 --save 指定新的 .yaml 或 .xlsx 文件')
        content=suites.export(cfg) if a.save.suffix=='.xlsx' else dump_config(cfg).encode()
        with a.save.open('xb') as stream:
            stream.write(content)
        print(a.save)
        return
    if argv[0]=='batch-report':
        parser.add_argument('directory',type=Path)
        root = parser.parse_args(argv[1:]).directory
        state = insights.read(root/'batch.json')
        for row in state['tasks']:
            if row['path'] and not re.fullmatch(r'\d{3}-[a-z0-9]+/[0-9-]+',row['path']):
                raise ValueError('子报告路径异常')
        summary(root,state)
        runner.save(root/'batch.json',state)
        print(root/'report.html')
        return
    selection.arguments(parser)
    parser.add_argument('--os',choices=('auto','os1','os2','both','joint'),help='指定双 OS 任务范围')
    parser.add_argument('--site',type=Path,help='注册站点配置文件')
    parser.add_argument('--wait',type=int,help='自动匹配和执行前等待空闲的秒数')
    if argv[0]=='scene':
        parser.add_argument('scenario',choices=[s['id'] for s in scenarios.catalog()])
        parser.add_argument('--warmup',type=int)
        parser.add_argument('--repeat',type=int)
        parser.add_argument('--execution',choices=dispatch.MODES)
    else:
        parser.add_argument('config',type=Path)
    parser.add_argument('--devices')
    parser.add_argument('--output',type=Path,default=Path('results'))
    parser.add_argument('--yes',action='store_true')
    parser.add_argument('--accept-context',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args(argv[1:])
    if argv[0]=='scene':
        args.options={k:getattr(args,k) for k in ('warmup','repeat','execution') if getattr(args,k) is not None}
    execute(args,app)
