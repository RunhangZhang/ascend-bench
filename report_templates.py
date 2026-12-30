"""Local report library. An acceptance job carries an immutable template snapshot."""
import argparse
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3

import galaxy

FIELDS = ('kind','backend','metric','group','device','size','item','unit')


def validate_name(name):
    if not isinstance(name,str) or not re.fullmatch(r'[\w][\w .-]{0,63}',name) or name.strip()!=name:
        raise ValueError('模板名限 1–64 位文字、数字、空格、点、横线和下划线')


def custom(raw, rules, values, overwrite=False):
    from openpyxl import load_workbook
    from openpyxl.cell.cell import MergedCell
    from openpyxl.utils.cell import coordinate_to_tuple
    from io import BytesIO
    if not isinstance(rules,list) or not 1<=len(rules)<=1000:
        raise ValueError('自定义模式需要 1–1000 条映射')
    try:
        with galaxy.archive(raw) as z:
            for path in z.namelist():
                if path.endswith(('.xml','.rels')) and b'<!DOCTYPE' in z.read(path).upper():
                    raise ValueError('不支持 DTD')
        book=load_workbook(BytesIO(raw))
    except Exception as exc:
        raise ValueError('自定义模板需要 openpyxl 可读的标准 xlsx 文件') from exc
    log=[['工作表','单元格','原值','本次均值','处理']]
    seen=set()
    for i,rule in enumerate(rules,1):
        if not isinstance(rule,dict) or set(rule)-set(FIELDS)-{'sheet','cell'} or any(
                not isinstance(v,str) or len(v)>256 for v in rule.values()):
            raise ValueError(f'映射 {i} 字段无效，所有值请用字符串')
        sheet,addr=rule.get('sheet'),rule.get('cell','').upper()
        if sheet not in book.sheetnames or not re.fullmatch('[A-Z]{1,3}[1-9][0-9]{0,6}',addr):
            raise ValueError(f'映射 {i} 工作表不存在或单元格无效')
        row,col=coordinate_to_tuple(addr)
        if row>1048576 or col>16384 or (sheet,addr) in seen:
            raise ValueError(f'映射 {i} 单元格越界或重复')
        seen.add((sheet,addr))
        cell=book[sheet][addr]
        if isinstance(cell,MergedCell):
            raise ValueError(f'{sheet}!{addr} 请选择合并区域左上角')
        if not all(rule.get(k,'').strip() for k in ('kind','metric','unit')):
            raise ValueError(f'映射 {i} 需要类型、指标和单位')
        if values is None:
            continue
        hits=[v for key,v in values.items() if all(not rule.get(k) or rule[k]==str(x)
                                                  for k,x in zip(FIELDS,key))]
        old=cell.value
        value=hits[0] if len(hits)==1 else None
        if not hits:
            reason='无有效样本'
        elif len(hits)>1:
            reason='匹配多组，请细化条件'
        elif cell.data_type=='f':
            reason='保留公式'
        elif old is not None and not (overwrite and type(old) in (int,float)):
            reason='保留原值'
        else:
            cell.value=value
            reason='写入'
        log.append([sheet,addr,str(old) if old is not None else '',value,reason])
    if values is None:
        return
    out=BytesIO()
    book.save(out)
    return out.getvalue(),log


def manage(req):
    root=Path(os.getenv('BENCH_REPORT_TEMPLATES','~/.ascend-bench/report-templates')).expanduser()
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    op=req.get('op','list')
    name=req.get('name','')
    if op not in ('list','clear','resolve') or name:
        validate_name(name)
    with closing(sqlite3.connect(root/'library.db')) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS library(name TEXT PRIMARY KEY, raw BLOB, rules TEXT, chosen INTEGER)')
        db.execute('BEGIN IMMEDIATE')
        def fetch(target):
            row=db.execute('SELECT raw,rules FROM library WHERE name=?',(target,)).fetchone()
            if not row:
                raise ValueError('找不到模板 '+target)
            return row[0],json.loads(row[1])
        if op=='save':
            if req.get('file'):
                raw=base64.b64decode(req['file'],validate=True)
            else:
                raw,_=fetch(req.get('source') or name)
            rules=req.get('rules')
            if rules is None:
                galaxy.fill(raw,{})
            else:
                custom(raw,rules,None)
            if db.execute('SELECT 1 FROM library WHERE name=?',(name,)).fetchone():
                if req.get('replace') is not True:
                    raise ValueError('模板已存在，请另存或确认替换')
                db.execute('UPDATE library SET raw=?,rules=? WHERE name=?',(raw,json.dumps(rules),name))
            else:
                db.execute('INSERT INTO library VALUES(?,?,?,0)',(name,raw,json.dumps(rules)))
        elif op=='delete':
            fetch(name)
            db.execute('DELETE FROM library WHERE name=?',(name,))
        elif op=='show':
            raw,rules=fetch(name)
            with galaxy.archive(raw) as z:
                return dict(name=name,rules=rules,sheets=[s for s,_ in galaxy.sheets(z)])
        elif op=='resolve':
            if name is None:
                name=next((r[0] for r in db.execute('SELECT name FROM library WHERE chosen=1')), '')
            if not name:
                return '',None,''
            raw,rules=fetch(name)
            return base64.b64encode(raw).decode(),rules,name
        elif op not in ('list','default','clear'):
            raise ValueError('未知模板操作')
        if op=='default' or (op=='save' and req.get('default') is True):
            fetch(name)
            db.execute('UPDATE library SET chosen=(name=?)',(name,))
        elif op=='clear':
            db.execute('UPDATE library SET chosen=0')
        return dict(items=[dict(name=n,default=bool(d),count=len(json.loads(r) or []))
                          for n,d,r in db.execute('SELECT name,chosen,rules FROM library ORDER BY name')])


def cli(argv):
    p=argparse.ArgumentParser(prog='ascend-bench report-template')
    sub=p.add_subparsers(dest='op',required=True)
    for op in ('list','save','show','delete','default','clear'):
        cmd=sub.add_parser(op)
        if op not in ('list','clear'):
            cmd.add_argument('name')
        if op=='save':
            cmd.add_argument('xlsx',type=Path)
            cmd.add_argument('--mapping',type=Path)
            cmd.add_argument('--default',action='store_true')
            cmd.add_argument('--replace',action='store_true')
    req=vars(p.parse_args(argv))
    if req['op']=='save':
        if req['xlsx'].stat().st_size>8*1024**2:
            p.error('模板最大 8 MiB')
        req['file']=base64.b64encode(req['xlsx'].read_bytes())
        if req['mapping']:
            req['rules']=json.loads(req['mapping'].read_text(encoding='utf-8-sig'))
    print(json.dumps(manage(req),ensure_ascii=False,indent=2))
