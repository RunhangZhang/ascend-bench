"""Read-only hccn_tool link inventory and offline HCCL evidence matching."""
import json
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path

DEFAULT = ('1:0', '1:1')


def ports(value):
    items = value.split(',')
    if not all(re.fullmatch(r'(?:0|[1-9]\d?):(?:0|[1-9]\d?)', x) for x in items):
        raise ValueError('UB 端口格式为 1:0,1:1')
    return list(dict.fromkeys(items))


def requirements(path, required):
    if not path:
        return {'*': ports(required)} if required else {}
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or not data:
        raise ValueError('UB 配置应为非空 JSON 对象')
    result = {}
    for card, items in data.items():
        if not re.fullmatch(r'\*|0|[1-9]\d{0,3}', card) or not isinstance(items, list):
            raise ValueError('UB 配置需要卡号或 * 和端口数组')
        if any(not isinstance(x, str) or ',' in x for x in items):
            raise ValueError('每个端口应为单独的 unit:port 字符串')
        result[card] = ports(','.join(items)) if items else []
    return result


def query(tool, card, port, timeout):
    unit, number = port.split(':')
    cmd = [tool, '-g', '-link', '-i', card, '-u', unit, '-p', number]
    try:
        r = subprocess.run(cmd, timeout=timeout, text=True, errors='replace', capture_output=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 'UNKNOWN', str(exc)[:160]
    raw = r.stdout + '\n' + r.stderr
    values = set(re.findall(r'(?i)\blink\s+status\s*:\s*(UP|DOWN)\b', raw.upper()))
    if r.returncode or len(values) != 1:
        return 'UNKNOWN', f'rc={r.returncode} '+raw.strip()[:160]
    return values.pop(), ''


def inventory(cards, required):
    tool = shutil.which('hccn_tool')
    if not tool:
        tool = next((str(p) for p in [Path('/usr/local/Ascend/driver/tools/hccn_tool'),
                                        Path('/usr/local/Ascend/driver/bin/hccn_tool')] if p.is_file()), None)
    if not cards:
        yield 'WARN', 'UB', '无可识别设备，未探测'
    if not tool:
        yield 'WARN', 'hccn_tool', '未发现工具，链路状态未知'
    for card in sorted(set(required)-{'*'}-set(cards), key=int):
        if required[card]:
            yield 'WARN', 'UB 配置', '未识别配置中的 NPU '+card
    counts = Counter()
    deadline = time.monotonic()+60
    for card in sorted(set(cards), key=int):
        expected = required.get(card, required.get('*', []))
        for port in dict.fromkeys([*expected, *DEFAULT]):
            remaining = deadline-time.monotonic()
            if not tool or remaining <= 0:
                status, detail = 'UNKNOWN', '无查询工具或已达总时限'
            else:
                status, detail = query(tool, card, port, min(4, remaining))
            counts[status] += 1
            must = port in expected
            level = 'WARN' if status == 'UNKNOWN' else (
                'PASS' if status == 'UP' else 'FAIL' if must else 'INFO')
            label = '必需' if must else '观察'
            yield level, f'UB NPU {card} {port}', f'{status} {label} {detail}'.strip()
    yield 'INFO', 'UB 端口汇总', ' / '.join(f'{s} {counts[s]}' for s in ('UP','DOWN','UNKNOWN'))


SIGNALS = {
    'retcode 9': re.compile(r'\bretcode\s*:\s*9\b', re.I),
    '通道超时': re.compile(r'InitChannelStage.*?\btimeout\b|wait channel ready (?:timeout|timed out)', re.I),
    '链路 DOWN': re.compile(r'link status\s*:\s*DOWN\b|port_link\s*:\s*no link\b', re.I),
}


def correlate(evidence, report):
    if report:
        doc = json.loads(report.read_text())
        if not isinstance(doc, dict) or doc.get('command') != 'doctor' or not isinstance(doc.get('checks'), list):
            raise ValueError('--doctor-report 需要 doctor.json')
        links = [r for r in doc['checks'] if isinstance(r,list) and len(r)==3
                 and str(r[1]).startswith('UB NPU ')]
        down = [r for r in links if str(r[2]).startswith('DOWN 必需') and r[0]=='FAIL']
        yield 'INFO', '链路快照', f"{report} {doc.get('timestamp','')}，共 {len(links)} 个端口，必需端口 DOWN {len(down)}"
        if down:
            evidence.setdefault('链路 DOWN', f'{report} {down[0][1]}（独立快照）')
    if 'retcode 9' not in evidence:
        return
    refs = '；'.join(k+' @ '+v for k,v in evidence.items())
    if len(evidence) == 3:
        hint = '发现建链超时和链路 DOWN，优先核查 UB。请确认同一节点、时间、任务和实际使用端口，不能据此断定硬件故障'
    elif '通道超时' in evidence:
        hint = '存在建链超时，缺少链路 DOWN 证据，请核对实际通信端口'
    else:
        hint = '缺少通道超时证据，不能断定链路故障'
    yield 'WARN', 'HCCL 关联诊断', hint+'。'+refs
