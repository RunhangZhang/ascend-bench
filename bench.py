from version import VERSION
import environment
import selection
import dispatch
import argparse, csv, json, math, os, re, shlex, shutil, socket, statistics, subprocess, sys
from pathlib import Path
from datetime import datetime
from collections import defaultdict

SMALL=[512<<i for i in range(9)]
BIG=[1024*i for i in [1,4,16,64,256,512,1024,4096,8192,16384,32768]]
UB_P2P_BW=SMALL  # ascend-dmi-ub p2p 带宽仅支持 512B~128KB（实测 262144 报 size out of range）
TOPO=['0','0,1','0,2','0,1,2,3','0,2,4,6','0,1,6,7','0,1,2,3,4,5,6,7','0,2,4,6,8,10,12,14']
PREC='fp16 bf16 fp32 hf32 int8 hif8 mxfp4 fp8 mxfp8'.split()
KINDS=['p2p','h2d','d2h','flops']
TESTS=[('p2p',b,m) for b in ['ubmem','urma'] for m in ['bw','latency']]
for direction in ['h2d','d2h']:
    TESTS += [(direction,'ubmem','bw'),(direction,'acl','bw'),(direction,'default','latency')]
TESTS.append(('flops','compute','flops'))

def size(v):
    m=re.fullmatch(r'([1-9]\d*)([km]?)(?:i?b)?',v.lower())
    if not m: raise ValueError('数据量示例 512B,4KB,1MB')
    return int(m[1])*{'':1,'k':1024,'m':1048576}[m[2]]

def pretty(n):
    return str(n//1048576)+'MB' if n%1048576==0 else str(n//1024)+'KB' if n%1024==0 else str(n)+'B'

def choose(title,values,custom=False):
    while True:
        print('\n'+title)
        print('  '.join(f'[{i}] {v}' for i,v in enumerate(values,1)))
        s=input('[A] 本层全测  [B] 返回  [Q] 退出  '+('[C] 自定义  ' if custom else '')+'> ').strip().lower()
        if s=='q': sys.exit()
        if s=='b': return None
        if s=='a': return 'all'
        if title=='测试类型' and (',' in s or '-' in s):
            print('主菜单请单选或使用 A'); continue
        if ('方式' in title or '指标' in title or '设备组' in title or '目的卡' in title) and (',' in s or '-' in s):
            print('此层请单选或全测'); continue
        if s=='c' and custom: return input('输入自定义值 > ').strip()
        if s.isdigit() and 1<=int(s)<=len(values): return values[int(s)-1]
        if ',' in s or '-' in s:
            ids=[]
            for piece in s.split(','):
                if not re.fullmatch(r'\d+(-\d+)?',piece): break
                n=list(map(int,piece.split('-')))
                if not 1<=n[0]<=n[-1]<=len(values): break
                ids.extend(range(n[0]-1,n[-1]))
            else: return ','.join(values[i] for i in dict.fromkeys(ids))
        print('请输入有效编号')

def menu(a):
    stages=[('kind','测试类型',KINDS+['matrix','hccl','环境诊断 doctor','测试方案与表格验收','硬件与组网','硬件规格库','推荐参数测试','性能验收报告','场景一键测试','性能体检与异常复测','双 OS 管理'])]
    commercial=environment.resolve(a.edition)=='commercial'
    i=0
    while i<len(stages):
        key,title,opts=stages[i]
        if key=='metric' and len(opts)==1:
            v=opts[0]
        else:
            v=choose(title,opts,key in ['size','devices','pair'])
        if v is None:
            if i==0: continue
            i-=1
            if stages[i][0]=='metric' and len(stages[i][2])==1: i-=1
            continue
        if key=='kind':
            a.backend=a.metric=a.size=a.precision='all'
            a.devices=None
            a.pair='2,3'
            stages=stages[:1]
            if v=='双 OS 管理':
                import dual_cli
                dual_cli.menu(a.dry_run)
                continue
            if v=='性能体检与异常复测':
                import checkup
                try:
                    checkup.menu(sys.modules[__name__],a.dry_run)
                except (ValueError,OSError,ImportError) as ex:
                    print('体检错误',ex)
                continue
            if v=='场景一键测试':
                import batch
                try:
                    batch.scene_menu(sys.modules[__name__],a)
                except (ValueError,OSError,ImportError) as ex:
                    print('场景错误',ex)
                continue
            if v=='性能验收报告':
                import acceptance
                acceptance.menu(sys.modules[__name__])
                continue
            if v in ('硬件与组网','硬件规格库','推荐参数测试'):
                import catalog,hardware
                try:
                    if v=='推荐参数测试':
                        catalog.quick(sys.modules[__name__],a.edition)
                    elif v=='硬件与组网':
                        print(hardware.names())
                        profile=input('规格名称（回车只探测）> ').strip()
                        hardware.cli(['network']+(['--profile',profile] if profile else []))
                    else:
                        print('本机规格库',hardware.names(),'推荐规格',hardware.preferred())
                        path=input('导入文件路径，输入 + 导出示例，* 设置推荐，回车返回 > ').strip()
                        if path=='+':
                            hardware.cli(['profiles','--export',input('新文件名 .xlsx 或 .yaml > ')])
                        elif path=='*':
                            hardware.cli(['profiles','--default',input('推荐规格名，回车清空 > ').strip()])
                        elif path:
                            hardware.cli(['profiles','--import',path])
                except (ValueError,OSError,ImportError) as ex:
                    print(ex)
                continue
            if v=='测试方案与表格验收':
                import suites
                try:
                    suites.menu(sys.modules[__name__])
                except (OSError,ValueError,KeyError,TypeError,ImportError) as exc:
                    print('方案错误',exc)
                continue
            if v=='环境诊断 doctor':
                import diagnostics
                targets=['all','h2d','d2h','p2p','flops','hccl']
                print('诊断目标：回车查全部，或输入 '+', '.join(targets))
                target=input('目标 > ').strip().lower() or 'all'
                if target not in targets:
                    print('未知诊断目标')
                    continue
                try:
                    diagnostics.cli(['doctor','--target',target]+(['--edition',a.edition] if a.edition!='auto' else []))
                except SystemExit as exc:
                    if exc.code!=1: raise
                continue
            if v in KINDS+['hccl','matrix']:
                import catalog
                print(catalog.HELP[v])
            if v=='hccl':
                import hccl
                return hccl.menu(a,choose)
            if v=='matrix':
                backend='urma' if commercial else choose('矩阵方式',['urma','ubmem'])
                if backend is None: continue
                metric='bw' if commercial else choose('矩阵指标',['bw','latency'])
                if metric is None: continue
                a.kind,a.backend,a.metric='matrix',backend,metric
                a.devices=input('矩阵设备 ID 如 8,9,10 或 auto > ').strip()
                a.size=input('共同数据量 512B~128KB，回车默认 4KB，全部输入 all > ').strip() or '4KB'
                return
            if v=='flops':
                stages += [('precision','精度',PREC),('devices','设备 ID',list(map(str,range(a.cards))))]
            elif v in KINDS:
                choices=['urma'] if v=='p2p' else ['acl','default']
                if commercial: choices=choices[:1]
                else: choices.append('ubmem')
                title='P2P 方式' if v=='p2p' else '方式（acl 测带宽）' if commercial else '方式（acl 测带宽，default 测时延）'
                stages += [('backend',title,choices)]
        elif key=='backend':
            a.metric=a.size='all'; a.devices=None; a.pair='2,3'
            stages=stages[:2]
            if v!='all':
                stages.append(('metric','指标',list(dict.fromkeys(m for k,b,m in TESTS if k==a.kind and b in v.split(',') and environment.supports(k,b,m,a.edition)))))
        elif key=='metric':
            a.size='all'; a.devices=None; a.pair='2,3'
            stages=stages[:3]
            if v!='all':
                if a.kind=='p2p': stages.append(('pair','源卡,目的卡（自定义如 0,8，全测用默认卡对）',['2,3','auto']))
                elif v=='latency': stages.append(('devices','时延设备 ID（可多选，默认自动调度）',list(map(str,range(a.cards)))))
                elif a.backend=='acl': stages.append(('devices','ACL 阶梯设备 ID（默认自动调度，可多选）',list(map(str,range(a.cards)))))
                else: stages.append(('devices','设备组（自定义如 0,2,4；多组用分号分隔）',topologies(a)))
        elif key in ('devices','pair'):
            a.size='all'; stages=stages[:i+1]
            if key=='pair' and v=='all': a.pair='2,3'; break
            if a.kind!='flops' and not ('acl' in a.backend and 'bw' in a.metric):
                sizes=(UB_P2P_BW if a.backend=='ubmem' else BIG) if a.kind=='p2p' and a.metric=='bw' else SMALL
                stages.append(('size','数据量，可多选 1,3 或 1-4',[pretty(x) for x in sizes]))
        elif key=='precision':
            a.devices=None
            stages=stages[:2]+[('devices','设备 ID',list(map(str,range(a.cards))))]
        if v=='all' and key=='devices': a.size='all'
        setattr(a,key,v)
        if v=='all': break
        i+=1

def topologies(a):
    return [v for v in TOPO if max(map(int,v.split(',')))<a.cards]

def plan(a):
    jobs=[]
    edition=environment.resolve(getattr(a,'edition','auto'))
    if edition=='commercial' and getattr(a,'execution','auto') not in ('auto','serial'):
        raise ValueError('商用版仅支持串行测试，请使用 auto 或 serial')
    def match(k,x): return x=='all' or k in x.split(',')
    for k,b,m in TESTS:
        if not (match(k,a.kind) and match(b,a.backend) and match(m,a.metric)): continue
        if not environment.supports(k,b,m,edition):
            if (a.backend!='all' and b in ('ubmem','default')) or (m=='latency' and a.metric!='all'):
                raise ValueError('商用版不支持 UBMEM 或独立时延，请使用 ACL 带宽、URMA 带宽或算力')
            continue
        exe=environment.command(k,b,edition)
        if k=='p2p': groups=[a.pair]
        elif m=='latency': groups=list(map(str,range(a.cards))) if a.devices in (None,'all') else list(dict.fromkeys(re.split('[,;]',a.devices)))
        elif k=='flops': groups=list(map(str,range(a.cards))) if a.devices in (None,'all') else a.devices.split(',')
        elif b=='acl' and m=='bw':
            raw=topologies(a) if a.devices in (None,'all') else a.devices.split(';')
            groups=list(dict.fromkeys(d for g in raw for d in g.split(',')))
        else: groups=topologies(a) if a.devices in (None,'all') else a.devices.split(';')
        if b=='ubmem' and k in ('h2d','d2h') and m=='bw' and getattr(a,'execution','auto') in ('serial','parallel') and not getattr(a,'legacy',False):
            groups=list(dict.fromkeys(d for g in groups for d in g.split(',')))
        if edition!='commercial' and k in ('h2d','d2h','flops') and not getattr(a,'legacy_schedule',False):
            mode=getattr(a,'execution','auto')
            if mode in ('auto','native'):
                if a.devices not in (None,'all'):
                    groups=a.devices.split(';')
                elif b!='ubmem':
                    groups=[','.join(groups)]
                groups=dispatch.partition(groups,getattr(a,'concurrency',None) if mode=='auto' else None)
        if m=='flops': sizes=PREC if a.precision=='all' else a.precision.split(',')
        elif b=='acl' and m=='bw':
            if a.size!='all': raise ValueError('ACL 阶梯带宽由工具自动生成档位，请用 --size all')
            sizes=['ladder']
        elif a.size!='all': sizes=list(dict.fromkeys(map(size,a.size.split(','))))
        elif k=='p2p' and m=='bw':
            sizes=UB_P2P_BW if b=='ubmem' else BIG
        else: sizes=SMALL
        if a.kind in ['p2p'] and b=='ubmem' and m=='bw' and any(not 512<=z<=131072 for z in sizes):
            raise ValueError('ascend-dmi-ub p2p 带宽只允许 512B~128KB')
        for g in groups:
            ids=g.split(',')
            if not all(x.isdigit() and 0<=int(x)<a.cards for x in ids) or len(set(map(int,ids)))!=len(ids): raise ValueError('设备编号重复或越界 '+g)
            if k=='p2p' and len(ids)!=2: raise ValueError('需要两个不同设备 ID')
            for z in sizes:
                if m=='flops':
                    if z not in PREC: raise ValueError('精度无效')
                    cmd=[exe,'-f','-t',z,'-d',g,'-fmt','json','-q']
                else:
                    cmd=[exe,'--bw' if m=='bw' else '-l','-t',k]
                    if k=='p2p': cmd+=['--ds',ids[0],'--dd',ids[1]]
                    else: cmd+=['-d',g]
                    if z!='ladder': cmd+=['-s',str(z)]
                    if b=='ubmem' and m=='bw': cmd+=['--ms','UBMemory']
                    if b=='urma' and m=='latency': cmd+=['--ms','URMA']
                    if m=='latency' and not 512<=z<=131072: raise ValueError('时延只允许 512B~128KB')
                    if k=='p2p' or m=='latency': cmd+=['--fmt' if k!='p2p' else '-fmt','json']
                    cmd+=['-q']
                devs=[ids[0],ids[1]] if k=='p2p' else g.split(',')
                jobs.append((k,b,m,g,z,cmd,devs))
    if not jobs: raise ValueError('没有匹配的测试组合')
    return jobs

TRANSFER_DIRECTIONS = {
    'host to device test':'h2d', 'host to device':'h2d', 'h2d':'h2d',
    'device to host test':'d2h', 'device to host':'d2h', 'd2h':'d2h',
}


def check_transfer(kind, label):
    # Some tool versions omit the direction. Reject an explicit conflicting label.
    if kind not in ('h2d','d2h'):
        return
    value=' '.join(str(label).lower().split())
    reported=TRANSFER_DIRECTIONS.get(value)
    if reported and reported!=kind:
        raise ValueError(f'传输方向不一致，计划 {kind}，返回 {reported}')


def parse(job,text):
    k,b,m,g,z=job[:5]
    rows=[]
    multi=k in ('h2d','d2h','flops') and ',' in g
    if multi and m in ('latency','flops'):
        # ID-based binding only. Never infer card identity from result ordering.
        obj=json.loads(text)
        if isinstance(obj,dict):
            obj=obj.get('computing_power',obj) if m=='flops' else obj.get('Latency',obj.get('latency',obj))
        entries=obj if isinstance(obj,list) else [obj]
        by_device={}
        for entry in entries:
            if not isinstance(entry,dict):
                raise ValueError('原生多卡需要逐卡 JSON 记录')
            payload=entry.get('computing_power',entry) if m=='flops' else entry
            if not isinstance(payload,dict):
                raise ValueError('原生多卡记录格式无效')
            card=str(entry.get('device_id',payload.get('device_id',''))).strip()
            if card not in g.split(',') or card in by_device:
                raise ValueError('原生多卡设备号缺失、越界或重复')
            if m=='flops' and 'device_id' in payload and str(payload['device_id']).strip()!=card:
                raise ValueError('算力设备号不一致')
            if m=='flops' and not any(key.lower()==('tops_int8' if z=='int8' else 'tflops_'+z) for key in payload):
                raise ValueError('原生多卡缺少指定精度 '+z)
            single=[entry] if m=='latency' else payload
            by_device[card]=parse((k,b,m,card,z),json.dumps(single))
        if set(by_device)!=set(g.split(',')):
            raise ValueError('原生多卡设备结果不全')
        return [row for card in g.split(',') for row in by_device[card]]
    if m=='flops':
        want=('tops_int8' if z=='int8' else 'tflops_'+z)
        def fields(o):
            if isinstance(o,dict):
                for key,val in o.items():
                    if re.search('tflops|tops',key,re.I) and isinstance(val,(int,float,str)):
                        yield (key.lower(),float(val))
                    yield from fields(val)
            elif isinstance(o,list):
                for item in o: yield from fields(item)
        obj=json.loads(text)
        payload=obj.get('computing_power',obj) if isinstance(obj,dict) else obj
        if isinstance(payload,dict) and 'device_id' in payload and str(payload['device_id']).strip()!=str(g):
            raise ValueError('算力设备号不一致')
        found=list(fields(obj))
        hit=[v for k2,v in found if k2==want]
        if len(hit)!=1: raise ValueError('未找到唯一算力字段 '+want)
        rows=[(g,z,'算力',hit[0],'TOPS' if 'tops' in want else 'TFLOPS')]
    elif m=='latency':
        obj=json.loads(text)
        entries=obj.get('Latency',obj.get('latency',[])) if isinstance(obj,dict) else obj
        if isinstance(entries,dict): entries=[entries]
        for entry in entries:
            if k in ('h2d','d2h'):
                check_transfer(k,entry.get('type',''))
                if 'device_id' in entry and str(entry['device_id']).strip()!=str(g):
                    raise ValueError(f"时延设备不一致，计划 {g}，返回 {entry['device_id']}")
            if 'size' in entry and int(str(entry['size']).split()[0])!=z: raise ValueError('返回大小不匹配')
            val,unit=entry['latency'].split()
            rows.append((g,z,'时延',float(val)*{'ns':1,'us':1000,'µs':1000,'ms':1e6}[unit],'ns'))
        if len(rows)!=1: raise ValueError('时延记录不唯一')
    elif k=='p2p':
        for item in json.loads(text)['bandwidths']:
            name=item['type'].split()[0].lower()
            if name not in ['unidirectional','bidirectional']: continue
            for field,card in zip(('source_device_id','target_device_id'),g.split(',')):
                if field in item and str(item[field])!=card:
                    raise ValueError('P2P 返回卡对与计划不一致')
            point,=item['results']
            if 'size' in point and int(str(point['size']).split()[0])!=z:
                raise ValueError('P2P 带宽返回大小不匹配')
            val,u=point['bandwidth'].split()
            if u!='GB/s': raise ValueError(u)
            rows.append((g,z,'单向' if name=='unidirectional' else '双向',float(val),u))
        if len(rows)!=2 or len(set(r[2] for r in rows))!=2: raise ValueError('缺少或重复单向、双向带宽')
    else:
        dev=g if ',' not in g else None
        for line in text.splitlines():
            check_transfer(k,line)
            a=line.split()
            match=re.match(r'\s*Device\s+(\d+):',line)
            if match: dev=match[1]
            if len(a)<4 or not a[0].isdigit() or not a[1].isdigit(): continue
            if b=='ubmem':
                if int(a[1])!=z:
                    raise ValueError('带宽返回大小不匹配')
                rows.append((a[0],z,'带宽',float(a[3]),'GB/s'))
            elif dev is not None: rows.append((dev,int(a[0]),'带宽',float(a[2]),'GB/s'))
        if len({r[:2] for r in rows})!=len(rows):
            raise ValueError('同卡同档带宽记录重复')
        if set(r[0] for r in rows)!=set(g.split(',')): raise ValueError('设备结果不全，检查原始日志或改用单卡')
        if multi and len({frozenset(r[1] for r in rows if r[0]==card) for card in g.split(',')})!=1:
            raise ValueError('原生多卡返回档位不一致')
    if not rows or any(not math.isfinite(r[3]) or r[3]<=0 for r in rows): raise ValueError('无有效结果')
    return rows

def report(out,rows,method='mad',source=None):
    import insights
    if source is None and (out/'rows.json').is_file() and not (out.parent.parent/'batch.json').exists():
        import checkup
        checkup.generate(out)
    extra=insights.page(out,source or insights.load(out,rows),method=method)
    head=['序号','轮次','测试','方式','指标','设备组','设备或卡对','字节或精度','方向/项目','值','单位','状态','原因','原始日志']
    groups=defaultdict(list)
    for r in rows:
        if r[11]=='PASS': groups[tuple(r[2:9]+[r[10]])].append(r[9])
    stats=[list(key)+[len(v),statistics.mean(v),min(v),max(v),dispatch.method(key[0],key[3])] for key,v in groups.items()]
    tables={'统计':[head[2:9]+['单位','成功次数','平均','最小','最大','实测方式']]+stats,'明细':[head]+rows}
    tables.update(extra)
    for name,data in tables.items():
        with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            csv.writer(f).writerows(data)
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font,PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        print('已保存 CSV；如需 Excel 请安装 openpyxl 后使用 --report 目录')
        return
    book=Workbook()
    book.properties.title='Ascend Bench '+VERSION
    book.remove(book.active)
    for name,data in tables.items():
        sheet=book.create_sheet(name)
        for row in data: sheet.append(row)
        for cell in sheet[1]:
            cell.font=Font(bold=True,color='FFFFFF')
            cell.fill=PatternFill('solid',fgColor='16445A')
        sheet.freeze_panes='D2'
        sheet.auto_filter.ref=sheet.dimensions
        for j in range(1,len(data[0])+1):
            sheet.column_dimensions[get_column_letter(j)].width=40 if j in [4,6,13] else 17
    book.save(out/'benchmark.xlsx')

def parser_for_tests():
    p=argparse.ArgumentParser(description=f'Ascend Bench {VERSION} · 不带测试类型进入菜单',epilog='网页平台：web [--port 8080] | 性能验收：accept --help | 方案管理：suite | 批量测试：run 配置.yaml/.xlsx [--dry-run] | templates | 性能分析：analyze 结果目录 [--method mad|iqr] | 环境检查：doctor [--target hccl] | 日志诊断：diagnose 文件或目录 | 离线子命令：report 目录 | baseline save 名称 目录 | compare 基线 当前 [--threshold 5]')
    p.add_argument('--version', action='version', version='Ascend Bench '+VERSION)
    p.add_argument('--os',choices=('auto','os1','os2','both','joint'),help='双 OS 调度，默认仅本机')
    p.add_argument('--site',help='双 OS 站点 YAML，配合 --os 使用')
    p.epilog+=' | 双 OS 管理：site --help'
    p.epilog+=' | 场景列表：scenes | 一键测试：scene health --devices 8 --dry-run | 性能体检：health 结果目录 | 异常复测：retest 结果目录 --dry-run'
    selection.arguments(p)
    p.set_defaults(edition='auto')
    p.add_argument('kind',nargs='?',choices=KINDS+['all','status','resume','retry','matrix','hccl'])
    for opt in ['backend','metric','size','precision']: p.add_argument('--'+opt,default='all')
    p.add_argument('--pair',default='2,3')
    p.add_argument('--devices')
    p.add_argument('--execution',choices=dispatch.MODES,default='auto',help='auto 原生优先，明确拒绝列表才回退；native 仅原生；parallel 多进程；serial 串行')
    p.add_argument('--concurrency',type=int,help='auto 每组卡数或 parallel 最大进程数，强制 native 保留整组')
    p.add_argument('--cards',type=int,default=16)
    p.add_argument('--repeat',type=int,default=1)
    p.add_argument('--timeout',type=int,default=300)
    p.add_argument('--dry-run',action='store_true')
    p.add_argument('--yes',action='store_true')
    p.add_argument('--output',default='results')
    p.add_argument('directory',nargs='?')
    p.add_argument('--profile',choices=['quick','standard','stable'])
    p.add_argument('--wait',type=int,default=0)
    p.add_argument('--warmup',type=int,default=0)
    p.add_argument('--report',type=Path)
    p.add_argument('--topology')
    p.add_argument('--threshold',type=float,default=10)
    import hccl
    hccl.arguments(p)
    return p

def main():
    import insights
    if sys.argv[1:2]==['site']:
        import dual_cli
        return dual_cli.cli(sys.argv[2:])
    if sys.argv[1:]==['_node']:
        import transport
        return transport.worker()
    if sys.argv[1:2]==['_dispatch'] and len(sys.argv)==3:
        import dual_cli
        return dual_cli.web_dispatch(Path(sys.argv[2]))
    if sys.argv[1:2] in (['health'],['retest']):
        import checkup
        return checkup.cli(sys.argv[1:],sys.modules[__name__])
    # Older launchers passed this switch before or after a subcommand.
    sys.argv[1:]=[arg for arg in sys.argv[1:] if arg!='--developer']
    if sys.argv[1:2]==['report-template']:
        import report_templates
        return report_templates.cli(sys.argv[2:])
    if sys.argv[1:2]==['accept']:
        import acceptance
        return acceptance.cli(sys.argv[2:],sys.modules[__name__])
    if sys.argv[1:2] in (['network'],['profiles']):
        import hardware
        return hardware.cli(sys.argv[1:])
    if sys.argv[1:2]==['web']:
        import webapp
        return webapp.cli(sys.argv[2:])
    if sys.argv[1:2]==['analyze']:
        parser=argparse.ArgumentParser(prog='ascend-bench analyze')
        parser.add_argument('source',type=Path)
        parser.add_argument('--method',choices=['mad','iqr'],default='mad')
        parser.add_argument('--output',type=Path)
        a=parser.parse_args(sys.argv[2:])
        source=insights.load(a.source)
        if not insights.aggregate(source)[0]:
            parser.error('无成功样本')
        out=a.output or Path('reports')/datetime.now().strftime('analysis-%Y%m%d-%H%M%S-%f')
        if out.resolve()==(a.source if a.source.is_dir() else a.source.parent).resolve():
            parser.error('请指定独立输出目录，避免覆盖原始报告')
        out.mkdir(parents=True,exist_ok=True)
        report(out,source['rows'],a.method,source)
        return
    if sys.argv[1:2] in (['doctor'], ['diagnose']):
        import diagnostics
        return diagnostics.cli(sys.argv[1:])
    if sys.argv[1:2] in (['baseline'],['compare'],['report']):
        return insights.cli(sys.argv[1:])
    if sys.argv[1:2] in (['run'],['suite'],['templates'],['batch-report'],['scene'],['scenes']):
        import batch
        return batch.cli(sys.argv[1:],sys.modules[__name__])
    p=parser_for_tests()
    a=p.parse_args()
    if a.os or a.site:
        import dual_cli
        return dual_cli.direct(a,sys.argv[1:])
    if a.threshold<0 or not math.isfinite(a.threshold): p.error('阈值必须为非负数')
    if a.report:
        report(a.report,json.loads((a.report/'rows.json').read_text()))
        return
    if min(a.repeat,a.cards,a.timeout)<1: p.error('卡数、轮次、超时必须是正数')
    if a.kind=='p2p' and a.devices: p.error('P2P 使用 --pair 源卡,目的卡')
    if a.kind in ['h2d','d2h'] and a.backend=='all' and a.metric=='all' and a.size!='all':
        p.error('指定大小时请选择 --metric latency，ACL 带宽由工具自动生成档位')
    if not a.kind:
        print(f'Ascend Bench {VERSION}   bw 带宽 / latency 时延 / flops 算力')
        print('[7] 环境诊断 · [13] 场景一键测试 ·',environment.resolve(a.edition))
        menu(a)
        if (a.devices=='auto' or a.pair=='auto') and not (a.dry_run or a.yes):
            selection.prompt(a)
        if a.devices and (',' in a.devices or a.devices in ('auto','all')) and not (a.dry_run or a.yes) and a.kind!='hccl' and environment.resolve(a.edition)!='commercial':
            modes='auto 自动配对' if a.kind=='matrix' else 'auto 原生优先 / native 仅原生'
            a.execution=input(f'调度 {modes} / parallel 多进程 / serial 串行，回车保留 > ').strip() or a.execution
            if a.execution in ('auto','parallel'):
                unit='每组卡数' if a.execution=='auto' and a.kind!='matrix' else '同时命令数'
                cap=input(unit+'上限，回车保留 > ').strip()
                if cap: a.concurrency=int(cap)
    import runner
    runner.run(a,plan,parse,report)

if __name__=='__main__':
    try: main()
    except (KeyboardInterrupt,EOFError): sys.exit(130)
    except (ValueError,OSError) as e: sys.exit(str(e))
