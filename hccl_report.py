"""Derived HCCL throughput and matched AIV vs CCU latency comparisons."""
import csv
import re
from collections import defaultdict
from statistics import mean

DETAIL = ['模式','算子','规模与配置','字节','成功轮数','时延均值(us)','AlgBW(GB/s)','BusBW估算(GB/s)']
COMPARE = ['算子','规模与配置','字节','AIV轮数','CCU轮数','AIV(us)','CCU(us)','AIV相对CCU时延降低(%)','建议']


def busbw(op, ranks, bandwidth):
    # Normalized bus traffic, not a hardware counter. Variable-split ops excluded.
    if ranks < 2 or bandwidth is None:
        return None
    factor = (ranks-1)/ranks
    if op == 'all_reduce':
        return bandwidth*2*factor
    if op in ('reduce_scatter','all_gather','alltoall'):
        return bandwidth*factor
    if op in ('broadcast','reduce'):
        return bandwidth
    return None


def tables(rows):
    samples = defaultdict(lambda:defaultdict(dict))
    failures = set()
    for row in rows:
        if row[2]!='hccl':
            continue
        mode,op,group = row[3:6]
        if row[11]!='PASS':
            failures.add((mode,op,group))
            continue
        if row[8] in ('时延','算法带宽'):
            samples[op,group,int(row[7]),mode][row[1]][row[8]] = row[9]
    detail = [DETAIL]
    pairs = defaultdict(dict)
    for (op,group,size,mode), rounds in sorted(samples.items()):
        match = re.match(r'^(\d+)P\b',group)
        ranks = int(match[1]) if match else 0
        times = {k:r['时延'] for k,r in rounds.items() if '时延' in r}
        rates = [r['算法带宽'] for r in rounds.values() if '算法带宽' in r]
        avg = mean(times.values()) if times else None
        bw = mean(rates) if rates else None
        detail.append([mode,op,group,size,len(times),avg,bw,busbw(op,ranks,bw)])
        if mode in ('aiv','ccu_sched'):
            pairs[op,group,size][mode] = times
    comparison = [COMPARE]
    for (op,group,size),modes in pairs.items():
        a,c = modes.get('aiv',{}),modes.get('ccu_sched',{})
        av = mean(a.values()) if a else None
        cv = mean(c.values()) if c else None
        gain = None
        if any((m,op,group) in failures for m in ('aiv','ccu_sched')):
            advice = '含失败'
        elif not a or not c:
            advice = '缺少对照'
        elif a.keys()!=c.keys():
            advice = '轮次不匹配'
        else:
            gain = (cv-av)/cv*100
            if len(a)<3:
                advice = '样本不足'
            elif abs(gain)<3:
                advice = '差异较小'
            else:
                advice = 'AIV' if gain>0 else 'CCU'
        comparison.append([op,group,size,len(a),len(c),av,cv,gain,advice])
    result = {}
    if len(detail)>1:
        result['HCCL性能'] = detail
    if len(comparison)>1:
        result['AIV与CCU对比'] = comparison
    return result


def render(out, rows, table):
    result = tables(rows)
    html = []
    if result:
        html.append('<p>BusBW 为标准通信量模型估算，空白表示不适用。模式为请求值。'
                    '按同轮次成功样本的平均时延比较，正数表示 AIV 更快。至少 3 轮且差异达到 3% 时给出建议，仅供复测参考。</p>')
    for title,records in result.items():
        with (out/(title+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
            csv.writer(stream).writerows(records)
        html.append('<h2>'+title+'</h2><input placeholder="筛选算子、规模或模式">'+table(records[0],records[1:]))
    return ''.join(html),result
