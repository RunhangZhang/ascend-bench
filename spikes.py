"""Distribution metrics and one-sided adverse-tail screening for repeated runs."""
import csv
import json
from collections import defaultdict
from html import escape
from math import ceil, floor
from statistics import mean, median, pstdev

from version import VERSION

KEYS = '类型 方式 指标 设备组 设备或卡对 字节或精度 项目 单位'.split()
STATS = '样本数 原始均值 中位数 最小 最大 P01 P05 P90 P95 P99 总体标准差 CV(%) 双侧10%截尾均值 方向 方法 界值 尖峰数 尖峰率(%) 保留数 去尖峰均值'.split()
EVENTS = '序号 轮次 实测值 方向 界值 原始日志'.split()
MIN_COUNT = 10


def quantile(ordered, p):
    index = (len(ordered)-1)*p
    lo, hi = floor(index), ceil(index)
    return ordered[lo] + (ordered[hi]-ordered[lo])*(index-lo)


def summarize(samples, latency, method):
    values = sorted(r[9] for r in samples)
    n = len(values)
    avg, mid, sd = mean(values), median(values), pstdev(values)
    trim = n//10
    stats = [n, avg, mid, values[0], values[-1],
             *(quantile(values, p) for p in (.01, .05, .90, .95, .99)),
             sd, sd/avg*100, mean(values[trim:n-trim])]
    direction = '高时延' if latency else '低性能'
    if n < MIN_COUNT:
        return stats + [direction, '样本不足', None, None, None, None, None], []
    q1, q3 = quantile(values, .25), quantile(values, .75)
    sign = 1 if latency else -1
    if method == 'mad':
        width = 3.5*1.4826*median(abs(x-mid) for x in values)
        center = mid
    else:
        width = 1.5*(q3-q1)
        center = q3 if latency else q1
    label = method.upper()
    if width == 0:
        center, width = mid, mid*.05
        label += '→中位数±5%'
    threshold = center + sign*width
    events, kept = [], []
    for r in samples:
        if sign*(r[9]-threshold) > 0:
            events.append([r[0], r[1], r[9], direction, threshold, r[13]])
        else:
            kept.append(r[9])
    return stats + [direction, label, threshold, len(events), len(events)/n*100,
                    len(kept), mean(kept)], events


def analyze(rows, method):
    if method not in ('mad','iqr'):
        raise ValueError('支持 mad 或 iqr')
    groups = defaultdict(list)
    for r in rows:
        if r[11] == 'PASS':
            groups[tuple(map(str, r[2:9]+[r[10]]))].append(r)
    stats, events, traces = [], [], []
    for key, records in groups.items():
        records.sort(key=lambda r: (r[1], r[0]))
        summary, hits = summarize(records, key[2]=='latency' or key[6]=='时延', method)
        stats.append([*key, *summary])
        events.extend([*key, *event] for event in hits)
        if hits:
            traces.append((summary[-3], key, records, summary[-5]))
    return {'性能分布':[KEYS+STATS]+stats, '尖峰明细':[KEYS+EVENTS]+events}, traces


def chart(key, records, threshold):
    values = [r[9] for r in records]
    low, high = min(values), max(values)
    latency = key[2]=='latency' or key[6]=='时延'
    def y(v):
        return 112-100*(v-low)/(high-low)
    points, dots = [], []
    for i,r in enumerate(records):
        x, v = 10+480*i/(len(records)-1), r[9]
        points.append(f'{x:.2f},{y(v):.2f}')
        hit = v>threshold if latency else v<threshold
        if hit or len(records)<=200:
            label = escape(f'轮次 {r[1]} · {v} {key[-1]}')
            color = '#c25420' if hit else '#00786b'
            dots.append(f'<circle cx="{x:.2f}" cy="{y(v):.2f}" r="{4 if hit else 2}" fill="{color}"><title>{label}</title></circle>')
    return (f'<article><b>{escape(" · ".join(key))}</b><svg viewBox="0 0 500 125" width="100%">'
            f'<path d="M10 {y(threshold)} h480" stroke="#c25420" stroke-dasharray="5 4"/>'
            f'<polyline points="{" ".join(points)}" fill="none" stroke="#00786b"/>'
            +''.join(dots)+f'</svg>最小 {low:.6g} · 界值 {threshold:.6g} · 最大 {high:.6g}</article>')


def render(out, rows, method, table):
    tables, traces = analyze(rows, method)
    for name, data in tables.items():
        with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            csv.writer(f).writerows(data)
    doc = dict(version=VERSION, method=method, min_samples=MIN_COUNT,
               failed_rows=sum(r[11]!='PASS' for r in rows),
               groups=[dict(zip(KEYS+STATS, row)) for row in tables['性能分布'][1:]],
               events=[dict(zip(KEYS+EVENTS, row)) for row in tables['尖峰明细'][1:]])
    (out/'spikes.json').write_text(json.dumps(doc,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    screened = sum(r[-4] is not None for r in tables['性能分布'][1:])
    html = [f'<h2>性能分布与尖峰 · {method.upper()}</h2><p>已判定 {screened} 组，'
            f'其中 {len(traces)} 组有尖峰，共 {len(doc["events"])} 个异常样本。'
            '每组至少 10 条成功样本。时延查高值，带宽和算力查低值。失败与预热不纳入，原始均值和基线不变。</p>'
            '<p>分位数采用线性插值。少于 100 个样本时请谨慎解读 P99。HCCL 统计的是多次命令输出的均值分布。</p>']
    if traces:
        html.append('<p>按尖峰率显示前 8 组。横轴按成功样本顺序，虚线为界值，橙点为尖峰。</p><section>')
        html.extend(chart(k,r,t) for _,k,r,t in sorted(traces,key=lambda x:-x[0])[:8])
        html.append('</section>')
    for name,data in tables.items():
        html.append(f'<h2>{name}</h2><input placeholder="筛选设备、规格或项目">'+table(data[0],data[1:]))
    return ''.join(html), tables
