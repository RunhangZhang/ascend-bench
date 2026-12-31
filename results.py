"""Web job catalogue, drill-down and like-for-like historical comparisons."""
from collections import Counter
from itertools import islice
import math
from pathlib import Path
import re

import diagnostics
import insights


def _regular(file):
    return file.resolve() == file and file.is_file()


def _json(path, default=None):
    return insights.read(path) if _regular(path) else default


def _folder(root, name):
    if not isinstance(name, str) or not re.fullmatch(r'web-[a-zA-Z0-9_-]+', name):
        raise ValueError('任务编号无效')
    folder = root/name
    if not _regular(folder/'web.json'):
        raise ValueError('任务不存在')
    return folder


def _paths(root):
    return sorted((p for p in root.glob('web-*') if _regular(p/'web.json')),
                  key=lambda p: p.name, reverse=True)


def _batch(folder):
    return next((p.parent for p in sorted(folder.glob('batch-*/batch.json')) if _regular(p)), None)


def _summary(folder, current):
    web = insights.read(folder/'web.json')
    batch = _batch(folder)
    record = insights.read(batch/'batch.json') if batch else {}
    status = {'PASS':'完成', 'FAIL':'失败', '暂停':'已中断'}.get(record.get('status'), '未完成')
    status = _json(folder/'exit.json', {}).get('state', status)
    if current.get('id') == folder.name:
        status = current['state']
    sibling=None
    name,devices,tasks=web['name'],web['devices'],web.get('tasks',1)
    if web.get('mode')=='both' and not (current.get('id')==folder.name and current.get('active')):
        part=web['parts']['os1']
        name,devices,tasks='OS1 · '+part['name'],part['devices'],part['tasks']
        if _regular(folder.with_name(folder.name+'-os2')/'web.json'):
            sibling=folder.name+'-os2'
            if record.get('status')=='PASS':
                status='完成'
    elif web.get('controller') and folder.name.endswith('-os2'):
        sibling=folder.name[:-4]
        if current.get('active') and current.get('id')==sibling:
            status='运行中'
    return dict(id=folder.name, name=name, devices=devices, state=status, sibling=sibling,
                time=(folder/'web.json').stat().st_mtime, tasks=tasks,
                actual=sorted({t['actual'] for t in record.get('tasks', []) if t.get('actual')}),
                reusable=_regular(folder/'suite.yaml'))


def _files(root, folder):
    from webapp import REPORTS, DOWNLOADS
    if folder and folder.resolve() == folder and folder.is_dir():
        return [str(p.relative_to(root)) for p in sorted(folder.iterdir())
                if p.name in REPORTS | DOWNLOADS and _regular(p)]
    return []


def _read(batch, task):
    path = task.get('path')
    if not path:
        return None
    if not isinstance(path, str) or Path(path).is_absolute() or '..' in Path(path).parts:
        raise ValueError('子报告路径无效')
    folder = batch/path
    if folder.resolve() != folder or any((folder/name).is_symlink() for name in
            ('rows.json', 'environment.txt', 'plan.json', 'task.json')):
        raise ValueError('结果目录中不允许符号链接')
    if not _regular(folder/'rows.json'):
        return None
    data = insights.load(folder)
    data['folder'] = folder
    return data


def _baseline(root, folder, task, data):
    """Bound automatic matching. Manual comparison remains available for older reports."""
    import hardware
    if not data['rows'] or data['meta'].get('CANN 版本') in (None, '', '未记录'):
        return None
    groups = hardware.groups(_json(_batch(folder)/'config.json', {}).get('profile') or {})
    for other in islice((p for p in _paths(root) if p.name < folder.name), 20):
        try:
            batch = _batch(other)
            if not batch or _json(other/'exit.json', {}).get('rc', 0) != 0:
                continue
            state = insights.read(batch/'batch.json')
            if state['status'] != 'PASS' or groups != hardware.groups(_json(batch/'config.json', {}).get('profile') or {}):
                continue
            candidates = ((i, old.get('name'), _read(batch, old)) for i, old in enumerate(state['tasks'], 1)
                          if old.get('status') == 'PASS' and old['devices'] == task['devices'])
            match = insights.historical_match(task.get('id'), task.get('name'), data, candidates)
            if match:
                return other, match[0]-1, match[1]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
            # An incomplete older record cannot prevent viewing the current one.
            continue
    return None


def _metrics(root, folder, task, data, limit):
    groups, _ = insights.aggregate(data)
    result = dict(meta=data['meta'], counts=insights.counts(data), total=len(groups),
                  fallback=False, details=_files(root, data['folder']), baseline=None)
    routes = _json(data['folder']/'routes.json', {})
    result['fallback'] = any(r.get('method') == 'parallel' and r.get('rejected')
                             for r in routes.values() if isinstance(r, dict))
    old = _baseline(root, folder, task, data)
    if old:
        other, i, baseline = old
        rows = list(insights.compare(baseline, data, limit))
        result['baseline'] = dict(id=other.name, task=i, meta=baseline['meta'],
                                  files=_files(root, baseline['folder']),
                                  counts=dict(Counter(r[-1] for r in rows)))
    else:
        rows = list(islice(insights.compare(dict(rows=[]), data, limit), 4096))
    result['rows'] = rows[:4096]
    result['issues'] = list(dict.fromkeys(str(r[12])[:260] for r in data['rows']
                                         if r[11] != 'PASS'))[:8]
    return result


def _detail(root, folder, current, index, limit):
    item = _summary(folder, current)
    batch = _batch(folder)
    data = insights.read(batch/'batch.json') if batch else {}
    tasks = data.get('tasks', [])
    if type(index) is not int or index < 0 or (index and index >= len(tasks)):
        raise ValueError('子任务编号无效')
    item.update(index=index, items=tasks, files=_files(root, batch), assessment=data.get('acceptance', []))
    if batch:
        dest = batch/'acceptance'
        item['acceptance'] = _files(root, dest)
        if _regular(dest/'acceptance.json'):
            item['summary'] = insights.read(dest/'acceptance.json').get('summary')
    if tasks:
        task = tasks[index]
        raw = _read(batch, task)
        if raw:
            item.update(_metrics(root, folder, task, raw, limit))
    log = folder/'console.log'
    if _regular(log):
        with log.open('rb') as stream:
            stream.seek(max(0, log.stat().st_size - 32000))
            item['log'] = stream.read().decode(errors='replace')
    if item['state'] in ('失败', '设备不可用', '未完成') or item.get('issues'):
        try:
            item['diagnosis'] = list(islice((f'{title} · {message}'.replace(str(folder)+'/', '')
                                              for level, title, message in diagnostics.diagnose(folder)
                                              if level in ('FAIL', 'WARN')), 8))
        except (OSError, ValueError):
            item['diagnosis'] = []
    return item


def handle(app, data):
    """Authenticated POST /api/results. No path or command supplied by the browser."""
    action = data.get('action', 'list')
    if action == 'list':
        current = app.status()
        rows = []
        for folder in _paths(app.root):
            try:
                rows.append(_summary(folder, current))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
                continue
        return rows
    folder = _folder(app.root, data.get('id'))
    if action in ('health','retest'):
        import batch as suites_batch
        import checkup
        current=app.status()
        if current.get('id')==folder.name and current.get('active'):
            raise ValueError('请等待本批次结束后再体检')
        path=_batch(folder)
        if not path:
            raise ValueError('未生成批次，暂无可分析的结果')
        analysis=checkup.inspect(path)
        report=analysis[0]
        if action=='retest':
            if not isinstance(data.get('signature'),str) or not data.get('ids'):
                raise ValueError('请在体检报告中选择异常项')
            cfg,note=checkup.recipe(analysis,data['ids'],data['signature'])
            return dict(yaml=suites_batch.dump_config(cfg),note=note)
        with app.lock:
            saved=_json(path/'health.json',{})
            if saved.get('signature')!=report['signature'] or not _regular(path/'health.html'):
                checkup.save(path,report)
        report.pop('metrics',None)
        report['files']=[str((path/f).relative_to(app.root)) for f in checkup.FILES if _regular(path/f)]
        return report
    if action == 'reuse':
        file = folder/'suite.yaml'
        if not _regular(file) or file.stat().st_size > 262144:
            raise ValueError('找不到可复用的原始配置')
        return dict(yaml=file.read_text(encoding='utf-8'))
    if action == 'detail':
        limit = float(data.get('threshold', 5))
        if not math.isfinite(limit) or limit < 0:
            raise ValueError('请输入非负阈值')
        return _detail(app.root, folder, app.status(), data.get('index', 0), limit)
    raise ValueError('未知任务操作')
