"""Portable plans. Only allowlisted task fields cross the workbook boundary."""
import io
import math
import zipfile
from pathlib import Path

import batch
import hardware

KEYS = ('name type devices pair backend metric size precision target unit warmup repeat '
        'ranks mode op dtype iters warmup_iters hosts nic cards timeout wait execution concurrency '
        'edition count pool strategy pairs').split()
HEAD = ('任务 类型 设备组 卡对 方式 指标 数据量 精度 目标值 单位 预热 重复 '
        '卡数 模式 算子 数据类型 迭代 迭代预热 主机 网卡 设备上限 超时 等待 执行模式 并发上限 '
        'DMI版本 选卡数量 选卡范围 选卡策略 有向卡对').split()
RESULT = '实际设备 执行状态 最差组均值 达成率(%) 验收结论'.split()
UNITS = ('ns','us','GB/s','TFLOPS','TOPS')


def validate(item):
    if 'target' not in item and 'unit' not in item:
        return
    value = item.get('target')
    if type(value) not in (float,int) or not 0 < value <= 1e100:
        raise ValueError('目标值需为正数，未设置目标时请同时清空单位')
    unit = item.get('unit')
    kind = item['type']
    allowed = {'hccl':('us','GB/s'),'flops':('TFLOPS','TOPS')}.get(kind, ('ns','GB/s'))
    if kind!='hccl' and item.get('metric') in ('latency','bw'):
        allowed = ('ns',) if item['metric']=='latency' else ('GB/s',)
    if unit not in allowed:
        raise ValueError('请核对验收单位 '+', '.join(allowed))


def flatten(cfg):
    batch.check_fields(cfg,{'name','settings','tests','profile','health'})
    batch.check_fields(cfg.get('settings',{}),batch.COMMON|{'devices'})
    if not isinstance(cfg.get('tests'),list) or not 1<=len(cfg['tests'])<=256:
        raise ValueError('需要 1 至 256 项任务')
    rows = []
    for task in cfg['tests']:
        if not isinstance(task,dict) or not isinstance(task.get('type'),str):
            raise ValueError('任务需要 type')
        row = {**cfg.get('settings',{}),**task}
        if task['type'] in ('hccl','p2p') and 'devices' not in task:
            row.pop('devices',None)
        rows.append(row)
    return rows


def values(task):
    return [(';' if k=='pairs' else ',').join(map(str,v)) if isinstance(v,list) else v
            for k,v in zip(KEYS,map(task.get,KEYS))]


def sheet(book,cfg,results=None):
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    if cfg.get('profile'):
        hardware.sheets(book,cfg['profile'])
    ws = book.create_sheet('测试方案',0)
    ws.append(HEAD+RESULT+['方案名'])
    for i,task in enumerate(flatten(cfg)):
        row = values(task)+(results[i] if results else [None]*len(RESULT))+[cfg['name']]
        ws.append(batch.spreadsheet_safe(row))
    ws.freeze_panes='C2'
    ws.auto_filter.ref=ws.dimensions
    for cell in ws[1]:
        ws.column_dimensions[get_column_letter(cell.column)].width=26 if cell.column in (1,7,19,29) else 15
        cell.font=Font(color='FFFFFF',bold=True)
        cell.fill=PatternFill('solid',fgColor='106D65' if cell.value in RESULT else '17314B')


def export(cfg):
    from openpyxl import Workbook
    book=Workbook()
    book.remove(book.active)
    sheet(book,cfg)
    notes=book.create_sheet('填写说明')
    notes.column_dimensions['A'].width=110
    for line in ('一行一项。保留表头，删除不需要的行。设备组、卡对和多档数据量用英文逗号分隔。',
                 '目标值与单位可同时留空。普通时延 ns，HCCL 时延 us，带宽 GB/s，算力 TFLOPS 或 TOPS。',
                 '按单位筛选，各组原始均值分别比较。时延越低越好，其他越高越好。不同目标请分行。',
                 '绿色列由报告生成，导入时忽略。禁止公式。设备组按实际物理拓扑填写，执行前核对授权。'):
        notes.append([line])
    out=io.BytesIO()
    book.save(out)
    return out.getvalue()


def read(raw,profile_only=False):
    from openpyxl import load_workbook
    if len(raw)>350000:
        raise ValueError('方案文件超过 350000 字节')
    stream=io.BytesIO(raw)
    try:
        with zipfile.ZipFile(stream) as z:
            if len(z.filelist)>100 or sum(f.file_size for f in z.filelist)>6000000:
                raise ValueError('工作簿解压后过大')
            for f in z.filelist:
                if f.filename.endswith(('.xml','.rels')) and b'<!DOCTYPE' in z.read(f).upper():
                    raise ValueError('不支持 DTD')
        book=load_workbook(stream,read_only=True,keep_links=False)
        try:
            if profile_only:
                return hardware.frombook(book)
            ws=book['测试方案']
            ws.reset_dimensions()
            rows=ws.iter_rows(max_col=len(HEAD)+len(RESULT)+1)
            headers=[c.value for c in next(rows)]
            # V2.4 and V3.0 templates predate dispatch and automatic selection columns.
            width=next((n for n in (len(HEAD),len(HEAD)-1,len(HEAD)-5,len(HEAD)-7)
                        if headers[:n]==HEAD[:n] and headers[n] in (None,RESULT[0])),None)
            if width is None:
                raise ValueError('表头不匹配，请使用导出的测试方案')
            tasks=[]
            name=None
            for i,row in enumerate(rows,2):
                if i>257:
                    raise ValueError('最多 256 行')
                if any(c.data_type in ('f','e') for c in row):
                    raise ValueError(f'第 {i} 行含公式或错误')
                task={}
                for key,c in zip(KEYS[:width],row):
                    v=c.value
                    if v is None:
                        continue
                    if type(v) not in (str,int,float):
                        raise ValueError(f'第 {i} 行字段类型无效')
                    if isinstance(v,str):
                        v=v.strip()
                        if v.startswith("'") and v[1:2] in ('=','+','-','@'):
                            v=v[1:]
                    task[key]=v
                if task:
                    name=name or row[width+len(RESULT)].value
                    tasks.append(task)
            cfg=dict(name=name or 'Excel 验收',tests=tasks)
            if '硬件规格' in book.sheetnames or '性能规格' in book.sheetnames:
                cfg['profile']=hardware.frombook(book)
            return cfg
        finally:
            book.close()
    except Exception as exc:
        raise ValueError('无法读取标准测试方案表 '+str(exc)[:160]) from exc


def assess(cfg,state,stats):
    details=[['序号','任务','类型','设备组','设备或卡对','字节或精度','项目','单位','目标值','原始均值','达成率(%)','验收结论','目标来源']]
    results=[]
    for task,entry in zip(cfg['tests'],state['tasks']):
        unit,target=task.get('unit'),task.get('target')
        groups=[]
        missing=set()
        profile=cfg.get('profile')
        for i,name,kind,backend,metric,group,device,size,item,u,count,avg,*rest in stats[1:]:
            if i!=entry['id'] or (unit and u!=unit):
                continue
            source='手工' if unit else '未设目标'
            if profile and not unit:
                target,source=hardware.match(profile,kind,backend,metric,group,size,item,u)
                if target is None:
                    missing.add(source)
            ratio=None
            if target and math.isfinite(avg) and avg>0:
                ratio=100*(target/avg if u in ('ns','us') else avg/target)
            if target:
                groups.append((ratio,avg))
            result='未完成' if entry['status']!='PASS' else source if not target else (
                '数据异常' if ratio is None else '达标' if ratio>=100 else '未达标')
            details.append([i,name,kind,group,device,size,item,u,target,avg,ratio,result,source])
        worst=rate=None
        if entry['status']!='PASS':
            verdict='未完成'
        elif '规格冲突' in missing:
            verdict='规格冲突'
        elif not unit and not groups:
            verdict='仅采集' if profile else '未设目标'
        elif not groups or any(r is None for r,_ in groups):
            verdict='缺少有效指标'
        else:
            rate,worst=min(groups)
            verdict='未达标' if rate<100 else '部分仅采集' if missing else '达标'
        results.append([entry['devices'],entry['status'],worst,rate,verdict])
    return results,details


def select(cfg,indices,devices=''):
    rows=flatten(cfg)
    if not indices or any(type(i)!=int or not 1<=i<=len(rows) for i in indices):
        raise ValueError('请选择有效序号')
    tests=[]
    for i in dict.fromkeys(indices):
        task=rows[i-1]
        if devices:
            if task['type']=='hccl' and task.get('ranks',16)>=16:
                raise ValueError('整机 HCCL 不能替换设备组')
            task['pair' if task['type']=='p2p' else 'devices']=devices
        tests.append(task)
    return dict(name=cfg.get('name','Ascend Bench'),tests=tests,
                **{key:cfg[key] for key in ('profile','health') if key in cfg})


def menu(app):
    paths=sorted(batch.TEMPLATES.glob('*.yaml'))
    for i,path in enumerate(paths,1):
        print(i,path.stem,batch.load_config(path)['name'])
    choice=input('预置编号或 YAML/XLSX 文件路径（回车返回）> ').strip()
    if not choice:
        return
    if choice.isdigit() and not 1<=int(choice)<=len(paths):
        raise ValueError('预置编号无效')
    path=paths[int(choice)-1] if choice.isdigit() else Path(choice)
    cfg=batch.load_config(path)
    for i,task in enumerate(flatten(cfg),1):
        print(i,task)
    ids=input('任务序号，逗号分隔，回车全选 > ').strip()
    cfg=select(cfg,list(map(int,ids.split(','))) if ids else list(range(1,len(cfg['tests'])+1)),
               input('设备组或卡对，如 0,1（回车保留）> ').strip())
    if hardware.names():
        print('规格库',hardware.names())
        preferred='' if 'profile' in cfg else hardware.preferred()
        name=input(f'按规格验收，回车使用 {preferred or "原配置"}，- 仅保留手工目标 > ').strip() or preferred
        if name=='-':
            cfg.pop('profile',None)
        else:
            hardware.attach(cfg,name)
    if input('逐项设置验收线？输入 y，回车保留 > ')=='y':
        for t in cfg['tests']:
            val=input(str(t.get('name',t['type']))+' 目标值和单位，如 500 ns 或 20 GB/s（回车保留）> ').split()
            if val:
                if len(val)!=2:
                    raise ValueError('请输入目标值和单位')
                t.update(target=float(val[0]),unit=val[1])
    out=Path(input('另存为新的 .yaml 或 .xlsx 文件 > ').strip())
    if out.suffix not in ('.xlsx','.yaml'):
        raise ValueError('请指定 .xlsx 或 .yaml 文件')
    import argparse
    batch.prepare(cfg,argparse.Namespace(devices=None,dry_run=True),app)
    content=export(cfg) if out.suffix=='.xlsx' else batch.dump_config(cfg).encode()
    with out.open('xb') as f:
        f.write(content)
    flags=['run',str(out)]
    batch.cli(flags+['--dry-run'],app)
    if input('进入执行确认？输入 y > ')=='y':
        batch.cli(flags,app)
