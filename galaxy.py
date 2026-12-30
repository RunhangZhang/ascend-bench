"""Patch numeric result cells in supported Galaxy PR workbooks without reserializing WPS XML."""
from collections import defaultdict
from statistics import mean
from functools import lru_cache
import io
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET


def archive(raw):
    if len(raw)>8*1024**2:
        raise ValueError('Excel 原表不能超过 8 MiB')
    try:
        z=zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError('需要未加密的 .xlsx 原表') from exc
    names=z.namelist()
    if len(names)>1500 or len(names)!=len(set(names)) or sum(i.file_size for i in z.infolist())>64*1024**2:
        raise ValueError('工作簿过大或包含重复条目')
    if any(i.flag_bits&1 or i.filename.lower().endswith('vbaproject.bin') for i in z.infolist()):
        raise ValueError('不支持宏或加密工作簿')
    return z


def xml(z,path):
    raw=z.read(path)
    if b'<!DOCTYPE' in raw.upper() or b'\x00' in raw:
        raise ValueError('不支持 DTD 或非 UTF-8 XML')
    return ET.fromstring(raw)


def sheets(z):
    rel={e.get('Id'):posixpath.normpath(posixpath.join('xl',e.get('Target',''))).lstrip('/')
         for e in xml(z,'xl/_rels/workbook.xml.rels')}
    for s in xml(z,'xl/workbook.xml').findall('.//{*}sheet'):
        path=rel[s.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')]
        if path.startswith('xl/worksheets/'):
            yield s.get('name'),path


def rows(z,path,strings):
    out={}
    for row in xml(z,path).findall('.//{*}sheetData/{*}row'):
        n=int(row.get('r'))
        record={}
        for c in row.findall('{*}c'):
            col=c.get('r').rstrip('0123456789')
            v=c.findtext('{*}v') or ''
            if c.get('t')=='s' and v:
                v=strings[int(v)]
            if c.get('t')=='inlineStr':
                v=''.join(c.itertext())
            record[col]=v.strip()
        out[n]=record
    return out


def group(label):
    if re.fullmatch(r'单卡\s*d\d+',label):
        return label.split('d')[-1]
    m=re.search(r'[(（]([^）)]+)[)）]',label)
    if m:
        ids=m[1].replace(' ','').replace('，',',')
        if ids=='偶数卡' and label.startswith('8卡'):
            return '0,2,4,6,8,10,12,14'
        if ids=='0-7':
            return '0,1,2,3,4,5,6,7'
        if re.fullmatch(r'\d+(,\d+)+',ids):
            return ids
    return ''


def size(s):
    m=re.fullmatch(r'(\d+)([KMG]?)B?',s.upper())
    return str(int(m[1])*1024**' KMG'.index(m[2] or ' ')) if m else ''


def mapped(title,table,values):
    # Key: type, backend, metric, device group, device, bytes/precision, item, unit.
    import bench
    header=table.get(1,{})
    @lru_cache(maxsize=None)
    def sources(k,b,m,g,z,item,unit):
        suffix='+'.join(sorted(g.split(','),key=int))
        # Never combine different sources in a single template cell.
        scopes=['native:'+suffix,'parallel:'+suffix]
        if b=='ubmem':
            scopes.append(g)  # V2.5.1 and older grouped output
        return [s for s in scopes if any((k,b,m,s,d,z,item,unit) in values for d in g.split(','))]

    def lookup(k,b,m,g,d,z,item,unit):
        if ',' in g:
            # Partial results from different modes must not form a complete group.
            hits=sources(k,b,m,g,z,item,unit)
            if len(hits)>1:
                return '多种并发方式，未写入'
            if not hits:
                return None
            g=hits[0]
        return values.get((k,b,m,g,d,z,item,unit))

    def bandwidth(k,b,g,d,z):
        return lookup(k,b,'bw',g,d,z,'带宽','GB/s')
    k='h2d' if 'H2D' in title.upper() else 'd2h' if 'D2H' in title.upper() else None
    if k and ('UBMEM' in title.upper() or '阶梯' in title):
        b='ubmem' if 'UBMEM' in title.upper() else 'acl'
        for start in ('ABCD','HIJK'):
            a,d,z,col=start
            if header.get(a)!='拓扑' or header.get(d)!='设备ID' or header.get(z)!='大小(B)' or header.get(col)!='带宽(GB/s)':
                continue
            for n,r in table.items():
                g=group(r.get(a,''))
                if not g:
                    continue
                yield n,col,bandwidth(k,b,g,r.get(d),r.get(z))
    if 'HCCL' in title.upper():
        for cols in ('ABCDEF','DEFGHI'):
            a,b,c,d,e,f=cols
            if [header.get(x) for x in cols]!=['卡数','算子','展开方式','数据量(B)','平均耗时(us)','算法带宽(GB/s)']:
                continue
            for n,r in table.items():
                if r.get(a) not in ('16P','32P'):
                    continue
                g=r[a]+' fp32'
                key=('hccl',r.get(c),r.get(b),g,g,r.get(d))
                yield n,e,values.get(key+('时延','us'))
                yield n,f,values.get(key+('算法带宽','GB/s'))
    if title!='性能规格数据':
        return
    def get(n,c):
        return table.get(n,{}).get(c,'')
    if get(2,'A')=='精度' and '实测' in get(2,'E') and '实测' in get(2,'F'):
        for n in range(3,12):
            precision=get(n,'A').lower()
            if precision not in bench.PREC:
                continue
            g=','.join(map(str,range(16)))
            samples=[lookup('flops','compute','flops',g,str(i),precision,'算力',
                            'TOPS' if precision=='int8' else 'TFLOPS') for i in range(16)]
            if any(isinstance(v,str) for v in samples):
                yield n,'E','多种并发方式，未写入'
                yield n,'F','多种并发方式，未写入'
            elif all(samples):
                yield n,'E',sum(samples)
                yield n,'F',mean(samples)
    for head,k,b in [(16,'h2d','ubmem'),(28,'d2h','ubmem'),(41,'h2d','acl'),(52,'d2h','acl')]:
        if get(head,'A')!='拓扑' or k.upper() not in (get(head-2,'A')+get(head-1,'A')).upper():
            continue
        for n in range(head+1,head+9):
            g=group(get(n,'A'))
            if not g:
                continue
            for col in 'BCDEFGHIJKLMNOPQR':
                z=size(get(head,col))
                if z:
                    samples=[bandwidth(k,b,g,d,z) for d in g.split(',')]
                    if any(isinstance(v,str) for v in samples):
                        yield n,col,'多种并发方式，未写入'
                    elif all(samples):
                        yield n,col,mean(samples)
    pairs=defaultdict(list)
    for (kind,b,m,g,d,z,item,u),v in values.items():
        if kind=='p2p' and g==d and u==('ns' if m=='latency' else 'GB/s'):
            pairs[b,m,z,item].append(v)
    for head,first,last,b,m,zcol,cols in [
            (62,64,76,'urma','bw','A',{'单向':'B','双向':'D'}),
            (62,64,76,'ubmem','bw','G',{'单向':'H','双向':'J'}),
            (77,79,87,'urma','latency','E',{'时延':'F'}),
            (77,79,87,'ubmem','latency','A',{'时延':'B'})]:
        if b not in get(head,zcol).lower().replace('.','') or 'P2P' not in get(head,zcol).upper():
            continue
        for n in range(first,last+1):
            for item,col in cols.items():
                nums=pairs[b,m,size(get(n,zcol)),item]
                if nums:
                    yield n,col,nums[0] if len(nums)==1 else '多卡对，未写入'
    if '1G' in get(127,'A').upper() and get(128,'A')=='算子':
        for n,r in table.items():
            if n<=128:
                continue
            for ranks,cols in [('16P','CE'),('32P','DF')]:
                g=ranks+' fp32'
                key=('hccl',r.get('B'),r.get('A'),g,g,str(2**30))
                for col,item,u in zip(cols,['时延','算法带宽'],['us','GB/s']):
                    if ranks in get(128,col) and u in get(128,col):
                        yield n,col,values.get(key+(item,u))


ROW=re.compile(r'<row\b[^>]*\br="(\d+)"[^>]*>.*?</row>',re.S)
CELL=re.compile(r'<c\b([^>]*?\br="([A-Z]+)\d+"[^>]*?)(?:/>|>(.*?)</c>)',re.S)


def patch(text,changes):
    def edit(match):
        n=int(match[1])
        row=match[0]
        if n not in changes:
            return row
        for col,value in sorted(changes[n].items()):
            cells=list(CELL.finditer(row))
            cell=next((c for c in cells if c[2]==col),None)
            attrs=re.sub(r'\s+t="[^"]*"','',cell[1]) if cell else f' r="{col}{n}"'
            new=f'<c{attrs} t="n"><v>{value:.15g}</v></c>'
            start=cell.start() if cell else next((c.start() for c in cells if (len(c[2]),c[2])>(len(col),col)),row.index('</row>'))
            row=row[:start]+new+row[cell.end() if cell else start:]
        return row
    return ROW.sub(edit,text)


def append_collectives(title,table,values,text,log):
    import hccl
    head=table.get(1,{})
    cols=next((s for s in ('ABCDEF','DEFGHI') if [head.get(c) for c in s]==
               ['卡数','算子','展开方式','数据量(B)','平均耗时(us)','算法带宽(GB/s)']),None)
    if not cols or 'HCCL' not in title.upper():
        return text
    a,b,c,d,e,f=cols
    present={tuple(row.get(x) for x in cols[:4]) for row in table.values()}
    ranks={row.get(a) for row in table.values()} & {'16P','32P'}
    extra=[]
    for key,value in sorted(values.items()):
        kind,mode,op,g,device,z,item,unit=key
        rank=g.split(' ')[0]
        if (kind!='hccl' or rank not in ranks or g!=rank+' fp32' or device!=g or
                op not in hccl.OPS or mode not in hccl.MODES or not z.isdigit() or
                item!='时延' or unit!='us' or (rank,op,mode,z) in present):
            continue
        bw=values.get(key[:6]+('算法带宽','GB/s'))
        if not bw:
            continue
        n=max(table)+len(extra)+1
        cells=''.join(f'<c r="{x}{n}" t="inlineStr"><is><t>{v}</t></is></c>'
                      for x,v in zip(cols,[rank,op,mode]))
        cells+=''.join(f'<c r="{x}{n}" t="n"><v>{v:.15g}</v></c>'
                       for x,v in zip(cols[3:],[int(z),value,bw]))
        extra.append(f'<row r="{n}">{cells}</row>')
        for col,v in [(e,value),(f,bw)]:
            log.append([title,col+str(n),'',v,'新增明细'])
    if not extra:
        return text
    text=text.replace('</sheetData>',''.join(extra)+'</sheetData>',1)
    return re.sub(r'(<(?:dimension|autoFilter) ref="[A-Z]+[0-9]+:[A-Z]+)'+str(max(table))+r'"',
                  lambda m:m[1]+str(max(table)+len(extra))+'"',text)


def fill(raw,values,overwrite=False):
    try:
        return _fill(raw,values,overwrite)
    except (ET.ParseError,zipfile.BadZipFile,KeyError,IndexError,RuntimeError,TypeError,AttributeError) as exc:
        raise ValueError('无法解析银河 PR 工作簿，请检查文件与表头') from exc


def _fill(raw,values,overwrite=False):
    log=[['工作表','单元格','原值','本次均值','处理']]
    output=io.BytesIO()
    with archive(raw) as z,zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as out:
        strings=[''.join(e.itertext()) for e in xml(z,'xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in z.namelist() else []
        updates={}
        recognized=False
        for title,path in sheets(z):
            if title!='性能规格数据' and not any(k in title.upper() for k in ('H2D','D2H','HCCL')):
                continue
            table=rows(z,path,strings)
            changes=defaultdict(dict)
            rawxml=z.read(path).decode('utf8')
            formulas={c.get('r') for c in ET.fromstring(rawxml).iterfind('.//{*}c') if c.find('{*}f') is not None}
            for n,col,value in mapped(title,table,values):
                recognized=True
                if value is None:
                    continue
                address=col+str(n)
                old=table[n].get(col,'')
                reason='写入'
                if isinstance(value,str):
                    reason,value=value,None
                elif address in formulas:
                    reason='保留公式'
                elif old and (not overwrite or not re.fullmatch(r'[+-]?[0-9.]+(?:[Ee][+-]?\d+)?',old)):
                    reason='保留原值'
                else:
                    changes[n][col]=value
                log.append([title,address,old,value,reason])
            updated=patch(rawxml,changes) if changes else rawxml
            updated=append_collectives(title,table,values,updated,log)
            if updated!=rawxml:
                updated=updated.encode()
                ET.fromstring(updated)
                updates[path]=updated
        if not recognized:
            raise ValueError('未识别银河 PR 模板表头，请核对工作簿')
        for name in z.namelist():
            out.writestr(name,updates[name] if name in updates else z.read(name))
    return output.getvalue(),log
