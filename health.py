"""Offline performance screening. Findings retain the original scheduler job indices."""
import csv
from collections import defaultdict
from html import escape
import json
from pathlib import Path
import re
from statistics import mean, median

import dispatch
import hardware
import insights
import spikes
from version import VERSION


def _validated(raw=None):
    defaults = dict(peer_threshold=10, history_threshold=5, min_peers=3, method='mad', spikes=True)
    if raw is None:
        return defaults
    if not isinstance(raw, dict) or set(raw) - set(defaults):
        raise ValueError('health 仅支持 ' + '、'.join(defaults))
    config = dict(defaults, **raw)
    for key in ('peer_threshold', 'history_threshold'):
        v = config[key]
        if type(v) not in (float, int) or not 0 <= v <= 100:
            raise ValueError(f'health.{key} 需要 0–100 的百分数')
    if type(config['min_peers']) != int or not 3 <= config['min_peers'] <= 256*255:
        raise ValueError('health.min_peers 需要 3–65280 的整数（含自身）')
    if config['method'] not in ('mad', 'iqr') or type(config['spikes']) != bool:
        raise ValueError('health.method 需要 mad 或 iqr，health.spikes 需要 true 或 false')
    return config


options = _validated

def _limit(key, task, profile):
    kind, backend, metric, group, _, size, label, unit = key
    if task.get('unit'):
        if unit == task['unit']:
            value = task.get('target')
            if type(value) not in (int, float) or not 0 < value <= 1e100:
                raise ValueError('请提供有效的验收目标')
            return value, '手工'
        return None, '单位不适用'
    if profile:
        return hardware.match(profile, kind, backend, metric, group, size, label, unit)
    return None, '未设目标'


def _peer_group(key, topology, groups):
    """Each population contains one mean per device or directed pair, not one vote per sample."""
    kind, backend, metric, group, dev, size, label, unit = key
    if kind == 'hccl':
        return None
    if kind == 'p2p':
        link = topology.get(dev)
        if not link and all(card in groups for card in dev.split(',')):
            link = '同组' if len({groups[c] for c in dev.split(',')}) == 1 else '跨组'
        if not link:
            return None
    elif groups:
        if dev not in groups:
            return None
        link = f'规格分组 {groups[dev]}'
    else:
        # A serial row uses its card as group. An actual native or parallel group
        # remains part of the population key, including concurrently tested pairs.
        link = '设备'
    scope = group if dispatch.method(kind, group) != '串行' else '串行'
    return kind, backend, metric, scope, size, label, unit, link


def _deviation(value, reference, latency):
    return round((value / reference - 1) * (100 if latency else -100), 10) or 0.0


def _mark(entry, code, text, deviation=None):
    entry['codes'].append(code)
    entry['reasons'].append(text)
    if deviation is not None:
        entry['severity'] = max(entry['severity'], deviation)


def _relative(entry, code, label, reference, threshold):
    key = entry['key']
    latency = key[2] == 'latency' or key[6] == '时延'
    deviation = _deviation(entry['value'], reference, latency)
    entry[code] = reference
    entry[code + '_delta'] = deviation
    if deviation > threshold:
        _mark(entry, code, f"比{label} {reference:.6g} {key[7]} {'高' if latency else '低'} {deviation:.2f}%", deviation)


def _rate(summary):
    rated = summary['passed'] + summary['failed']
    summary['rate'] = round(summary['passed'] * 100 / rated, 2) if rated else None


def _rank(finding):
    return ('error' not in finding['codes'], -finding['severity'], finding['key'])


def _jobs(records, width):
    if not width:
        return []
    return sorted({(r[0]-1) % width for r in records if type(r[0]) == int and r[0] > 0})


def analyze(data, *, task=None, profile=None, options=None, baseline=None):
    """Screen a single task. History must be chosen from the same host and environment."""
    cfg = _validated(options)
    task = task or {}
    args, meta = data.get('args', {}), data.get('meta', {})
    repeat = args.get('repeat', meta.get('轮次', task.get('repeat', 1)))
    if type(repeat) != int or repeat < 1:
        repeat = task.get('repeat', 1)
    total = data.get('total')
    width = data.get('plan_length') or len(data.get('plan', []))
    if not width and total and total % repeat == 0:
        width = total // repeat
    topology = data.get('topology') or args.get('topology') or {}
    if not isinstance(topology, dict):
        topology = {}
    groups = hardware.groups(profile) if profile else {}
    values, _ = insights.aggregate(data)
    records, failures, peers = defaultdict(list), defaultdict(list), defaultdict(list)
    done, failed = set(), set()
    for r in data['rows']:
        key = tuple(map(str, r[2:9] + [r[10]]))
        done.add(r[0])
        if r[11] == 'PASS':
            records[key].append(r)
        else:
            failures[key].append(r)
            failed.add(r[0])
    history = {}
    if baseline is not None:
        for row in insights.compare(baseline, data, cfg['history_threshold']):
            if row[12] is not None:
                history[tuple(row[:8])] = row[10]
    counts = dict(total=len(values), passed=0, failed=0, unrated=0, incomplete=0,
                  errors=len(failed), pending=max(total-len(done), 0) if total else None)
    notes = set()
    metrics = []
    for key, samples in values.items():
        rows = records[key]
        target, source = _limit(key, task, profile)
        value = mean(samples)
        latency = key[2] == 'latency' or key[6] == '时延'
        entry = dict(key=list(key), jobs=_jobs(rows, width), value=value, target=target,
                     source=source, tool=insights.tool_for(data.get('tools', {}), key),
                     samples=len(rows), status='未设目标', codes=[], reasons=[], severity=0)
        metrics.append(entry)
        if len(rows) < repeat:
            entry['status'] = '缺样'
            counts['unrated'] += 1
            counts['incomplete'] += 1
            notes.add('缺样指标不参与达标率或相对性能判定，请先核查失败和待测命令。')
            continue
        if target is None:
            counts['unrated'] += 1
            if source == '规格冲突':
                notes.add('部分指标匹配到冲突的验收线，请核对硬件规格。')
        elif (value > target if latency else value < target):
            counts['failed'] += 1
            entry['status'] = '未达标'
            delta = _deviation(value, target, latency)
            _mark(entry, 'target', f"{'超过上限' if latency else '低于下限'} {target:.6g} {key[7]}，偏差 {delta:.2f}%", delta)
        else:
            counts['passed'] += 1
            entry['status'] = '达标'
        if key in history:
            _relative(entry, 'history', '历史均值', history[key], cfg['history_threshold'])
        population = _peer_group(key, topology, groups)
        if population:
            peers[population].append(entry)
        elif key[0] == 'p2p':
            notes.add('未分类的 P2P 链路已跳过同类比较。可提供有向卡对拓扑或硬件规格分组。')
        elif key[0] != 'hccl' and groups:
            notes.add('硬件规格中缺少部分设备的拓扑分组，未标注的设备已跳过组内比较。')
        if cfg['spikes'] and len(rows) >= spikes.MIN_COUNT:
            stats, hits = spikes.summarize(rows, latency, cfg['method'])
            if hits:
                entry['spike_count'] = len(hits)
                _mark(entry, 'spike', f"{stats[-6]} 检出 {len(hits)}/{len(rows)} 个尖峰，界值 {stats[-5]:.6g} {key[7]}")
    for population, entries in peers.items():
        if len(entries) < cfg['min_peers']:
            notes.add('部分分组的设备或卡对数量不足，已跳过组内比较。')
            continue
        reference = median(x['value'] for x in entries)
        for entry in entries:
            entry['peer_class'] = population[-1]
            entry['peer_count'] = len(entries)
            _relative(entry, 'peer', '组内中位数', reference, cfg['peer_threshold'])
    findings = [m for m in metrics if m['codes']]
    counts['anomalies'] = len(findings)
    _rate(counts)
    for key, rows in failures.items():
        reasons = list(dict.fromkeys(str(r[12] or '执行失败')[:300] for r in rows))
        findings.append(dict(key=list(key), value=None, target=None, status='执行失败',
                             tool=insights.tool_for(data.get('tools', {}), key), samples=0,
                             reasons=reasons[:3], codes=['error'], jobs=_jobs(rows, width), severity=0))
    return dict(name=task.get('name') or data.get('name', '单项测试'), options=cfg, summary=counts,
                findings=sorted(findings, key=_rank), metrics=metrics, notes=sorted(notes))


def combine(reports, name='批量测试'):
    """Merge presentations only. Never pool samples or average child percentages."""
    reports = list(reports)
    summary = dict(tasks=len(reports))
    for field in ('total','passed','failed','unrated','incomplete','anomalies','errors','pending'):
        values = [r['summary'].get(field, 0) for r in reports]
        summary[field] = None if None in values else sum(values)
    _rate(summary)
    merged = dict(name=name, summary=summary, options=reports[0]['options'] if reports else options(),
                  notes=sorted({note for r in reports for note in r.get('notes', [])}))
    for field in ('findings', 'metrics'):
        merged[field] = [dict(item, task=r.get('task', i), name=r['name'])
                         for i,r in enumerate(reports,1) for item in r.get(field, [])]
    merged['findings'].sort(key=_rank)
    return merged


_ADVICE = {
    'error': '核查命令退出码、设备占用与原始日志，先解决运行错误。',
    'target': '核对验收线、单位与规格匹配范围，按原卡组复测。',
    'history': '检查工具版本、执行方式与预热条件有无变化。',
    'peer': '检查设备负载、NUMA 位置及链路拓扑，复测相同方向和档位。',
    'spike': '查看尖峰明细与原始日志，增加采样轮数，检查预热与并行干扰。'
}
_COLUMNS = ['任务号','任务',*spikes.KEYS,'工具','样本数','原始均值','验收线','目标来源','验收结论',
            '同类中位数','历史均值','尖峰数','异常编号','可复测','异常原因','建议']


def _advice(item):
    return ' '.join(_ADVICE[k] for k in item['codes'] if k in _ADVICE)


def _detail(item, finding=None):
    finding = finding or item
    can_run = finding.get('retestable')
    return [item.get('task',1),item.get('name',''),*item['key'],item.get('tool'),item.get('samples'),
            item['value'],item.get('target'),item.get('source'),item.get('status'),item.get('peer'),
            item.get('history'),item.get('spike_count'),finding.get('id'),
            None if can_run is None else ('是' if can_run else '否'),' / '.join(item['reasons']),_advice(item)]


def _display(v):
    return '—' if v is None else insights.fmt(v)


def _summary(report):
    s = report['summary']
    rate = s.get('rate')
    return [('达标率', '—' if rate is None else f'{rate:.2f}%'), ('达标', s['passed']),
            ('未达标', s['failed']), ('未评定', s['unrated']), ('其中缺样', s.get('incomplete',0)),
            ('异常指标', s['anomalies']), ('失败命令', s['errors']), ('待测命令', _display(s['pending']))]


def _notes(report):
    cfg = report['options']
    yield '达标率按达标数除以已判定指标数计算。缺样与无适用验收线的指标不计入分母。'
    yield '同组比较至少需要 {} 个设备或有向卡对（含自身）。带宽和算力降低、时延升高才提示风险。'.format(cfg['min_peers'])
    yield '卡间比较按同一任务、工具、实测组和档位进行。已声明硬件分组时仅比较同组设备，P2P 按有向链路的拓扑类别比较。'
    yield '相对同组中位数偏差超过 {:g}% 或相对历史均值偏差超过 {:g}% 时标记异常。'.format(
        cfg['peer_threshold'],cfg['history_threshold'])
    if cfg['spikes']:
        yield f"尖峰筛查使用 {cfg['method'].upper()}，每组至少 {spikes.MIN_COUNT} 个成功样本，原始均值保留尖峰。"
    else:
        yield '本次未启用尖峰筛查。'
    if report.get('baselines'):
        for baseline in report['baselines']:
            number = f" 的任务 {baseline['source_task']}" if 'source_task' in baseline else ''
            yield f"任务 {baseline['task']} 的历史参考为 {baseline['name']}{number}。"
    elif not any('history' in m for m in report.get('metrics', [])):
        yield '本次没有可对比的同条件历史值。'
    yield from report.get('notes', [])


def _clean(v):
    if not isinstance(v, str):
        return v
    v = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', v)
    return "'" + v if v.lstrip().startswith(('=', '+', '-', '@')) else v


def _excel(path, report, details):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.utils import get_column_letter
    except ImportError:
        return
    book = Workbook(write_only=True)
    for title, headers, rows in [('体检摘要', ['项目', '结果'], [('任务',report.get('name','')), *_summary(report),
                                                        *(('说明',note) for note in _notes(report))]),
                                 ('异常项', _COLUMNS, map(_detail, report['findings'])),
                                 ('体检明细', _COLUMNS, details)]:
        ws = book.create_sheet(title)
        ws.freeze_panes = 'B2'
        head = []
        for i,h in enumerate(headers, 1):
            cell = WriteOnlyCell(ws, value=h)
            cell.font = Font(color='FFFFFF', bold=True)
            cell.fill = PatternFill('solid', fgColor='163650')
            head.append(cell)
            ws.column_dimensions[get_column_letter(i)].width = (86 if title=='体检摘要' and i==2
                else 64 if h in ('异常原因','建议') else 30 if h in ('设备组','任务') else 16)
        ws.append(head)
        count = 1
        for row in rows:
            ws.append([_clean(v) for v in row])
            count += 1
        ws.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{count}'
    book.save(path)


_STYLE = """
*{box-sizing:border-box}body{margin:0 auto;max-width:1440px;padding:26px 4%;background:#f2f6f9;
font:14px/1.6 system-ui,sans-serif;color:#183750;font-variant-numeric:tabular-nums}
header{padding:22px 26px;color:white;background:#122f46;border-radius:14px}
header small{color:#8ce5d9;font-weight:700}h1{font-size:25px;overflow-wrap:anywhere}h1,p{margin:5px 0}
h2,summary{font-size:18px;font-weight:700}summary{cursor:pointer}h2{margin:22px 0 8px}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:10px;margin:18px 0}
article,details,.scroll{border-radius:10px;border:1px solid #dfe7ee;background:white}
article,details{padding:14px}article{color:#506a7c}strong{display:block;font-size:24px;color:#006f66}
.warn strong{color:#ac421c}details{margin-top:16px}.scroll{overflow:auto;max-height:65vh}table{border-collapse:collapse;width:100%}
th,td{text-align:left;border-bottom:1px solid #e3edf4;padding:10px;white-space:nowrap;vertical-align:top}
th{position:sticky;top:0;background:#e5eef4;font-size:13px}tr:nth-child(even){background:#f7fafc}
td:nth-last-child(-n+2){white-space:normal;min-width:220px;overflow-wrap:anywhere}
small,li{color:#516d80}a{color:#006f66}li{margin-bottom:.4em}button{font:inherit}
@media print{body{padding:0;background:white}header,header small{color:#183750}section{grid-template-columns:repeat(4,1fr)}
.scroll{overflow:visible;max-height:none}td:nth-last-child(-n+2){min-width:0}th,td{position:static;white-space:normal;overflow-wrap:anywhere;font-size:10px;padding:4px}tr{break-inside:avoid}}
"""


def _html(report, details):
    summary = report['summary']
    title = escape(str(report.get('name','')))
    yield f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>性能体检 · {title}</title><style>{_STYLE}</style>
<header><small>Ascend Bench {VERSION}　/　性能体检</small><h1>{title}</h1>
<p>{summary['total']} 组有效指标 · 验收按原始均值判定 · 相对异常仅供排查</p></header><section>'''
    for label,value in _summary(report):
        flag = 'warn' if label in ('未达标','其中缺样','异常指标','失败命令') and value else ''
        yield f'<article class="{flag}">{label}<strong>{escape(str(value))}</strong></article>'
    yield '</section>'
    if report['findings']:
        yield '<h2>优先排查</h2><p>先列执行失败，再按最大不利偏差降序排列。一个指标可有多项原因。</p>'
        def ranked():
            for item in report['findings']:
                kind, backend, metric, group, device, size, label, unit = item['key']
                op = f" · {metric}" if kind == 'hccl' else ''
                yield [item.get('id','—'),item.get('task',1), f"{kind.upper()} · {backend}{op} · {label or metric}",
                       device.replace(',', ' → ') if kind=='p2p' else device, size+' B' if size.isdecimal() else size,
                       _display(item['value'])+' '+unit, ' / '.join(item['reasons']), _advice(item)]
        yield insights.table(['异常编号','任务','测试','设备或卡对','档位','实测均值','异常原因','建议'],ranked())
        ids = [str(f['id']) for f in report['findings'] if f.get('retestable') and 'id' in f]
        if ids:
            example = escape(','.join(ids[:2]))
            yield f'''<h2>复测异常项</h2><article>
<p>在 Web 的「任务与报告」中打开本次结果，勾选异常项并查看复测计划。终端可按异常编号预览，例如</p>
<p><code>./ascend-bench retest &lt;原始结果目录&gt; --ids {example} --dry-run</code></p>
<p>替换目录和编号，沿用原体检的阈值、硬件规格与历史基线。核对设备和资源授权后，移除 <code>--dry-run</code> 执行。
并发任务保留完整卡组，自动阶梯会重测所有档位。结果写入新目录。</p></article>'''
        else:
            yield '<p>缺少可用于复测的原始计划，请保留包含 task.json、plan.json 和 rows.json 的完整结果目录。</p>'
    else:
        yield '<h2>当前有效样本未触发异常规则</h2><p>请结合待测命令、缺样和未评定数量确认测试是否完整。</p>'
    yield '<h2>判定依据</h2><ul>'
    for note in _notes(report):
        yield f'<li>{escape(str(note))}</li>'
    yield '</ul><details><summary>展开全部体检明细</summary>'
    yield insights.table(_COLUMNS,details)
    yield '</details></html>'


def write(out, report):
    """Publish offline artifacts without changing the caller's signatures or finding IDs."""
    out = Path(out)
    out.mkdir(parents=True,exist_ok=True)
    def identity(item):
        return item.get('task', 1), tuple(item['key'])
    by_metric = {identity(f): f for f in report['findings'] if 'error' not in f['codes']}
    details = [_detail(m,by_metric.get(identity(m))) for m in report.get('metrics', [])]
    details.extend(_detail(f) for f in report['findings'] if 'error' in f['codes'] or 'metrics' not in report)
    outputs = ['health.html','health.json','health.xlsx','体检明细.csv']
    if any((out/name).is_symlink() for name in outputs):
        raise ValueError('体检报告输出不能是符号链接')
    (out/'health.json').write_text(json.dumps(report,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    with (out/'体检明细.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(_COLUMNS)
        writer.writerows(map(_clean,row) for row in details)
    (out/'health.html').write_text(''.join(_html(report,details)),encoding='utf-8')
    _excel(out/'health.xlsx',report,details)
