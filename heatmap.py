from html import escape
from statistics import median,mean

def render(out,data,ids,topo,threshold):
    parts=['''<!doctype html><html lang="zh"><meta charset="utf-8"><title>Ascend · P2P</title>
<style>body{background:#f4f7fa;color:#183452;font:15px system-ui;margin:4%}article{background:white;padding:20px;margin:20px 0;overflow:auto;border-radius:14px}table{border-spacing:4px}th,td{padding:10px;text-align:right;font-variant-numeric:tabular-nums}td{background:#ecf1f6}small{color:#466887}h2{font-size:17px}</style>
<h1>Ascend Bench · P2P 通信矩阵</h1><p>行是源卡，列是目的卡。空白表示未取得有效值。数值取成功轮次均值。</p>''']
    parts.append(f'<p>仅比较相同方式、指标、大小和拓扑分类的有向卡对。至少 3 个卡对时，较组内中位数劣化超过 {threshold:g}% 标橙，其他标青。灰色未评估。颜色仅供排查。</p>')
    for (backend,metric,size,unit),values in data.items():
        groups={}
        for pair,v in values.items():
            group=topo.get(','.join(pair))
            if group: groups.setdefault(group,[]).append(mean(v))
        title=escape(f'{backend.upper()} · {metric} · {size} B · {unit}')
        parts.append('<article><h2>'+title+'</h2><table><tr><th>源 / 目的</th>'+''.join(f'<th>{i}</th>' for i in ids)+'</tr>')
        for src in ids:
            parts.append(f'<tr><th>{src}</th>')
            for dst in ids:
                if (src,dst) not in values:
                    parts.append('<td></td>')
                    continue
                value=mean(values[src,dst])
                group=topo.get(src+','+dst,'')
                ref=groups.get(group,[])
                color='#ecf1f6'
                label=group or '未分类'
                if len(ref)>=3:
                    delta=100*(value/median(ref)-1)*(1 if unit=='ns' else -1)
                    color='#ffbf85' if delta>threshold else '#bce9df'
                    label+=f' · 中位数 {median(ref):.3f} · 劣化 {delta:.2f}%'
                parts.append(f'<td style="background:{color}" title="{escape(label)}">{value:.3f}</td>')
            parts.append('</tr>')
        parts.append('</table></article>')
    (out/'matrix.html').write_text(''.join(parts)+'</html>',encoding='utf8')
