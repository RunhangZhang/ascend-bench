"""Saved Web acceptance projects. Inspection never starts a task or emits a report."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import tempfile
import time

import acceptance
import batch
import bench
import environment
import insights
import report_templates


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[\w][\w .·-]{0,63}', value) or value.strip() != value:
        raise ValueError('项目名限 1–64 位文字、数字、空格、点、横线和下划线')
    return value


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('项目不存在或不可读取')
    obj = insights.read(path)
    if obj['project']['name'] != path.stem:
        raise ValueError('请核对项目名称和大小写')
    return obj


def _list(folder):
    fields = ('name', 'updated', 'devices', 'tasks', 'profile', 'library', 'auto')
    items = []
    for path in folder.glob('*.project'):
        if path.is_symlink() or not path.is_file():
            continue
        project = _read(path)['project']
        items.append({k: project[k] for k in fields})
    return sorted(items, key=lambda item: item['updated'], reverse=True)


def _save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    stream = tempfile.NamedTemporaryFile('w', dir=path.parent, encoding='utf8', delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(obj, stream, ensure_ascii=False)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _history(root, rel):
    if not isinstance(rel, str) or Path(rel).is_absolute() or '..' in Path(rel).parts:
        raise ValueError('历史来源必须位于结果目录内')
    path = root / rel
    if path.resolve() != path or path.name not in ('batch.json', 'rows.json') or not path.is_file():
        raise ValueError('请指定可读取的批次或单项原始结果')
    return path


def _create(platform, data, previous):
    import yaml
    history = data.get('history', [])
    if not isinstance(history, list):
        raise ValueError('历史来源应为列表')
    paths = [str(_history(platform.root, rel).relative_to(platform.root)) for rel in history]
    request = {'yaml': data['yaml']}
    if 'selection' in data:
        request['selection'] = data['selection']
    if data.get('profile'):
        request['profile'] = data['profile']
    text = platform.suite(request)['yaml']
    plan = platform.plan(text)
    cfg = yaml.safe_load(text)
    pair = data.get('pair', '')
    if not isinstance(pair, str):
        raise ValueError('请指定有效的有向卡对')
    for key in ('overwrite', 'auto', 'keepTemplate'):
        if key in data and type(data[key]) is not bool:
            raise ValueError('项目开关需要布尔值')
    library = data.get('library', '')
    snapshot = {'library': '', 'template': '', 'rules': None}
    if data.get('keepTemplate'):
        source = previous
        if data.get('templateSource'):
            source = _read(platform.root / '.ascend-projects' / (_name(data['templateSource']) + '.project'))
        if not source or library != source['project']['library']:
            raise ValueError('请核对原项目和已保存的模板')
        snapshot = source['snapshot']
    elif library != '':
        blob, rules, label = report_templates.manage({'op': 'resolve', 'name': library})
        snapshot.update(library=label, template=blob, rules=rules)
    if data.get('overwrite') and not snapshot['template']:
        raise ValueError('更新副本数据前请先选择报告模板')
    acceptance.prepare(cfg, [], 'test', bench, pair=pair, conditions={})
    project = dict(name=data['name'], yaml=text, devices=plan['devices'], tasks=plan['tasks'],
                   profile=cfg.get('profile', {}).get('name', ''), library=snapshot['library'],
                   pair=pair, overwrite=data.get('overwrite', False), auto=data.get('auto', True),
                   history=list(dict.fromkeys(paths)), updated=time.time())
    return dict(project=project, snapshot=snapshot,
                project_id=previous['project_id'] if previous else secrets.token_hex(16))


def _metadata(path, current, explicit):
    task = path.parent / 'task.json'
    if task.is_symlink():
        raise ValueError('任务文件是链接')
    meta = insights.read(task) if task.is_file() else {}
    if (meta.get('location') or {}).get('os') in ('os2','joint'):
        raise ValueError('双 OS 结果需在原侧验收，不自动并入本机项目')
    if meta.get('host') not in (None, '', '未知', socket.gethostname()):
        raise ValueError('来自其他主机')
    if not explicit and meta.get('host') != socket.gethostname():
        raise ValueError('主机未记录，请人工核对后指定')
    recorded = meta.get('cann')
    if recorded is not None:
        if recorded != current:
            raise ValueError('CANN 路径或版本不同')
    else:
        # V2.6 only recorded ASCEND_HOME_PATH on the last line.
        env = path.parent / 'environment.txt'
        if env.is_symlink():
            raise ValueError('环境文件是链接')
        lines = env.read_text(errors='replace').strip().splitlines() if env.is_file() else []
        old = lines[-1] if lines else ''
        if old not in ('', 'None', current['path']) and not (
                old == os.getenv('ASCEND_HOME_PATH') and str(Path(old).resolve()) == current['path']):
            raise ValueError('CANN 路径不同')
        if not explicit and (not old or old == 'None' or current['version']):
            raise ValueError('旧数据缺少环境记录，请人工核对后指定')
    args = meta.get('args', {})
    if not explicit and 'warmup' not in args:
        raise ValueError('未记录预热次数，请人工核对后指定')
    return args, recorded is None


def _compatible(path, spec, current, explicit):
    args, legacy = _metadata(path, current, explicit)
    record, = acceptance.collect([path], complete_groups=True)
    compatible = []
    tool_mismatch = False
    for sample in record['samples']:
        key = tuple(sample[0])
        if key not in spec:
            continue
        warmup, hosts, nic, tool = spec[key]
        if insights.tool_for(record['tools'], key) != tool:
            tool_mismatch = True
            continue
        if args.get('warmup', 0) != warmup:
            continue
        if key[0] == 'hccl' and (args.get('hosts') != hosts or args.get('nic') != nic):
            continue
        compatible.append(sample)
    if not compatible:
        if tool_mismatch:
            raise ValueError('测试工具不同或未记录，请核对商用版与增强版 DMI')
        raise ValueError('无相符的有效数据，请核对实测方式、设备组、档位和预热')
    record['samples'] = compatible
    return record, legacy


def _discover(platform, doc, conditions):
    root = platform.root
    project = doc['project']
    explicit = set()
    sources, records = [], []
    for rel in project['history']:
        try:
            source = _history(root, rel)
            if source.name == 'batch.json':
                files = [p for p in source.parent.rglob('rows.json') if p.resolve() == p and p.is_file()]
                if not files:
                    raise ValueError('此批次没有可复用的原始结果')
                explicit.update(files)
            else:
                explicit.add(source)
        except (ValueError, OSError) as exc:
            sources.append(dict(path=rel, used=False, reason=str(exc)))
    current = environment.cann_identity()
    candidates = [item for item in platform.sources() if Path(item['path']).name == 'rows.json']
    for item in candidates:
        rel = item['path']
        src = dict(path=rel, used=False, reason='')
        try:
            path = _history(root, rel)
            selected = path in explicit
            web = root / Path(rel).parts[0] / 'web.json'
            owner = None
            if web.is_symlink():
                raise ValueError('项目任务信息是链接')
            if web.is_file():
                owner = insights.read(web).get('project_id')
            if not selected and owner != doc['project_id']:
                if not project['auto']:
                    continue
                if owner:
                    raise ValueError('其他验收项目的数据，请人工核对后指定')
            record, legacy = _compatible(path, conditions, current, selected)
            src.update(used=True, reason='手动指定' if selected else '本项目' if owner else '自动匹配')
            if legacy:
                src['reason'] += ' · 旧版未记录 CANN 版本'
            elif not current['version']:
                src['reason'] += ' · CANN 路径相同，版本未识别'
            records.append(record)
        except (ValueError, OSError, TypeError, IndexError, KeyError, AttributeError, OverflowError) as exc:
            src['reason'] = str(exc)[:160]
        sources.append(src)
    return records, sources


def _evaluate(platform, doc, full):
    import yaml
    project = doc['project']
    # Revalidate stored YAML through the Web planner before processing it.
    platform.plan(project['yaml'])
    cfg = yaml.safe_load(project['yaml'])
    conditions = {}
    context, todo, _ = acceptance.prepare(cfg, [], 'test', bench, conditions=conditions)
    records, sources = ([], []) if full else _discover(platform, doc, conditions)
    if records:
        context, todo, _ = acceptance.prepare(cfg, records, 'missing', bench)
    context.update(doc['snapshot'], overwrite=project['overwrite'], pair=project['pair'],
                   project=project['name'], project_id=doc['project_id'])
    targets = {tuple(k): v for k, v in context['targets']}
    # Once auto has been pinned to a route, do not count or cite the other route.
    used = []
    source_by_path = {s['path']: s for s in sources if s['used']}
    for record in records:
        record['samples'] = [s for s in record['samples'] if tuple(s[0]) in targets]
        if record['samples']:
            used.append(record)
        else:
            rel = str((Path(record['path']) / 'rows.json').relative_to(platform.root))
            source_by_path[rel].update(used=False, reason='已优先使用原生多卡结果')
    context['records'] = used
    values, _ = acceptance.index(used)
    assessed = {}
    rates = acceptance.rate_summary(targets, values, cfg.get('profile'), details=assessed)
    gaps, failures = [], []
    for key, point in assessed.items():
        if point['verdict'] not in ('缺样','未达标'):
            continue
        kind, backend, op, group, device, size, item, unit = key
        row = dict(metric=' · '.join((kind.upper(), backend, op, item)), group=group,
                   device=device, size=size, unit=unit, required=point['required'], have=point['have'])
        if point['verdict']=='缺样':
            gaps.append(dict(row, need=point['required']-point['have']))
        else:
            deviation = 100 * (point['mean'] / point['limit'] - 1)
            failures.append(dict(row, mean=point['mean'], limit=point['limit'],
                                 source=point['source'], deviation=deviation))
    failures.sort(key=lambda row: -abs(row['deviation']))
    text = batch.dump_config(todo) if todo else None
    plan = platform.plan(text) if text else None
    note = acceptance.rate_text(rates) + f' · 采用 {len(used)} 个来源'
    result = dict(name=project['name'], updated=project['updated'], total=rates['total'], covered=rates['covered'],
                  rates=rates, failures=failures, missing=rates['missing'],
                  pending=plan['tasks'] if plan else 0, devices=project['devices'],
                  issues=plan['issues'] if plan else [], note=note, gaps=gaps, sources=sources, plan=plan)
    signature = json.dumps([project['updated'], doc['project_id'], full, text, plan, used], sort_keys=True)
    result['signature'] = hashlib.sha256(signature.encode()).hexdigest()
    return result, text, context


def _invalidate(platform, project_id):
    # Call under platform.lock. Other tabs' unrelated previews stay usable.
    for ticket, (_, _, _, context) in list(platform.previews.items()):
        if context and context.get('project_id') == project_id:
            del platform.previews[ticket]


def handle(platform, data):
    """POST /api/projects. Only an explicit prepare may issue a ticket or write a report."""
    action = data['action']
    folder = platform.root / '.ascend-projects'
    if folder.is_symlink():
        raise ValueError('项目目录不能是符号链接')
    with platform.lock:
        if action == 'list':
            return dict(items=_list(folder))
        path = folder / (_name(data.get('name')) + '.project')
        doc = _read(path) if path.exists() or path.is_symlink() else None
        if 'updated' in data and (not doc or doc['project']['updated'] != data['updated']):
            raise ValueError('项目已更改，请重新加载')
        if action == 'save':
            if doc and data.get('replace') is not True:
                raise ValueError('项目已存在，请另存或确认替换')
            doc = _create(platform, data, doc)
            _save(path, doc)
            _invalidate(platform, doc['project_id'])
            return dict(project=doc['project'], items=_list(folder))
        if not doc:
            raise ValueError('找不到验收项目')
        if action == 'load':
            return dict(project=doc['project'])
        if action == 'delete':
            path.unlink()
            _invalidate(platform, doc['project_id'])
            return dict(items=_list(folder))
    if action not in ('coverage', 'prepare'):
        raise ValueError('未知项目操作')
    result, text, context = _evaluate(platform, doc, data.get('full') is True)
    if action == 'coverage':
        return result
    if 'signature' in data and data['signature'] != result['signature']:
        raise ValueError('方案或历史数据有变化，请刷新覆盖情况并重新确认')
    with platform.lock:
        if _read(path)['project']['updated'] != doc['project']['updated']:
            raise ValueError('项目已更改，请重新加载')
        if text:
            return dict(note=result['note'], plan=platform.prepare(text, context))
    dest = acceptance.folder(platform.root)
    summary = acceptance.write(context, dest)
    files = [str(file.relative_to(platform.root)) for file in sorted(dest.iterdir()) if file.is_file()]
    return dict(note=result['note'], summary=summary, rates=result['rates'], files=files)
