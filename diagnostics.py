"""Local, non-benchmarking environment checks and offline log triage."""
import argparse
import html
import json
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from version import VERSION
import ub
import environment

def executable(path):
    return path.is_file() and os.access(path, os.X_OK)

def discover():
    env = os.environ
    roots = environment.cann_roots()
    cann = next((p for p in roots if p.is_dir()), roots[0])
    dirs = [p / 'tools/hccl_test' for p in roots]
    hccl = next((p for p in dirs if executable(p / 'bin/all_reduce_test')), dirs[0])
    mpi = Path(env.get('MPI_HOME') or '/usr/local/mpich')
    launcher = shutil.which('mpirun')
    if not executable(mpi / 'bin/mpirun') and launcher and Path(launcher).is_absolute():
        mpi = Path(launcher).parent.parent
    return cann, Path(env.get('BENCH_MPI_HOME') or mpi), Path(env.get('BENCH_HCCL_DIR') or hccl)

def devices(text):
    health = dict(re.findall(r'(?m)^\s*\|\s*(\d+)\s*\|\s*(?!\s*\d+\s*\|)[^|\n]+\|\s*([^|\n]+?)\s*\|', text))
    busy = set(re.findall(r'(?m)^\s*\|\s*(\d+)\s*\|\s*\d+\s*\|', text))
    free = set(re.findall(r'No running processes found in NPU\s+(\d+)\b', text))
    for card in sorted(health.keys() | busy | free, key=int):
        state = health.get(card, '未知')
        usage = '占用' if card in busy else '空闲' if card in free else '未知'
        level = 'FAIL' if state not in ('OK', '未知') else (
            'PASS' if state == 'OK' and usage == '空闲' else 'WARN')
        yield level, 'NPU ' + card, state + ' / ' + usage

def libraries(cann, mpi, target, binaries=()):
    paths = [Path(p) for p in os.getenv('LD_LIBRARY_PATH', '').split(':') if p]
    paths += [cann/'lib64', cann/(platform.machine()+'-linux')/'lib64',
              mpi/'lib', Path('/usr/lib64'), Path('/lib64'), Path('/usr/lib'),
              Path('/usr/lib')/(platform.machine()+'-linux-gnu'), Path('/usr/local/Ascend/driver/lib64')]
    libs = ['libascendcl.so']
    if target in ('all', 'hccl'):
        libs.append('libhccl.so')
    if target in ('all', 'hccl', 'p2p'):
        libs.append('liburma.so')
    for lib in libs:
        matches = [p/lib for p in paths if (p/lib).is_file()]
        if matches:
            yield 'PASS', lib, str(matches[0].resolve())
        else:
            versioned = next((f for p in paths for f in p.glob(lib+'.*') if f.is_file()), None)
            yield 'WARN', lib, ('仅发现版本文件 '+str(versioned) if versioned else '常用路径未发现，检查动态库搜索路径')

    # Static inspection avoids running binaries just to inspect their dependencies.
    if not binaries:
        return
    reader = shutil.which('readelf')
    if not reader:
        yield 'WARN', 'readelf', '未安装，跳过 ELF 直接依赖检查'
        return
    for binary in binaries:
        try:
            result = subprocess.run([reader, '-d', str(binary.resolve())], capture_output=True,
                                    text=True, errors='replace', timeout=5,
                                    env=dict(os.environ, LC_ALL='C'))
        except (OSError, subprocess.TimeoutExpired) as exc:
            yield 'WARN', binary.name, str(exc)
            continue
        needed = re.findall(r'\(NEEDED\).*?\[(.*?)\]', result.stdout)
        if result.returncode or not needed:
            yield 'WARN', binary.name, '未解析到 ELF 直接依赖'
            continue
        missing = [lib for lib in needed if not any((p/lib).is_file() for p in paths)]
        yield ('WARN' if missing else 'PASS', binary.name+' 直接依赖',
               '搜索路径未找到 '+', '.join(missing) if missing else f'已找到 {len(needed)} 项')

def doctor(a):
    import hccl
    edition = environment.resolve(getattr(a, 'edition', 'auto')) if a.target != 'hccl' else None
    yield 'PASS', '系统', platform.system()+' '+platform.release()+' '+platform.machine()
    yield 'PASS', 'Python', platform.python_version()
    cann, mpi, root = discover()
    mpi, root = Path(a.mpi_home or mpi), Path(a.hccl_dir or root)
    yield 'PASS' if cann.is_dir() else 'WARN', 'CANN', str(cann.resolve())
    yield from versions(cann)
    cards = []
    try:
        r = subprocess.run(['npu-smi','info'], capture_output=True, text=True,
                           errors='replace', timeout=15)
        cards = list(devices(r.stdout)) if not r.returncode else []
        if not cards:
            yield 'FAIL', 'npu-smi', r.stderr.strip()[:200] or '无可识别的设备表，请检查驱动及权限'
        else:
            count = sum(c[0]=='PASS' for c in cards)
            yield 'PASS' if count == len(cards) else 'WARN', '健康且空闲', f'{count}/{len(cards)}'
            yield from cards
    except (OSError, subprocess.TimeoutExpired) as e:
        yield 'FAIL', 'npu-smi', str(e)
    binaries = []
    tools=[]
    if edition == 'commercial':
        yield 'INFO', 'DMI 策略', '商用版 · H2D / D2H 带宽、P2P URMA 带宽、算力逐卡或逐卡对串行'
        tools.append(environment.STANDARD)
    elif edition == 'enhanced':
        yield 'INFO', 'DMI 策略', '增强版 · P2P URMA 使用 ascend-dmi，其余 DMI 测试使用 ascend-dmi-ub'
        if a.target in ('all','p2p'):
            tools.append(environment.STANDARD)
        tools.append(environment.UB)
    for name in tools:
        issue=environment.issue(name)
        if issue:
            yield 'FAIL', name, issue
        else:
            path=environment.dmi_path(name==environment.UB)
            binaries.append(path)
            yield 'PASS', name, str(path)
    if a.target in ('all','hccl'):
        if not a.skip_ub:
            yield from ub.inventory([row[1].split()[-1] for row in cards], a.required_ports)
        for path in [mpi/'bin/mpirun'] + [root/'bin'/(op+'_test') for op in hccl.OPS]:
            if executable(path):
                binaries.append(path)
            yield 'PASS' if executable(path) else 'FAIL', path.name, str(path)
        if not (mpi/'bin/hydra_pmi_proxy').is_file():
            yield 'WARN', 'MPI', '未发现 hydra_pmi_proxy，请确认 mpirun 支持 MPICH Hydra 参数'
    yield from libraries(cann, mpi, a.target, binaries)

RULES = [
    (r'retcode\s*:\s*(?!0\b)\d+|hccl_op_base execute failed', 'HCCL', '对照首个失败 Rank 的 plog、通道超时与链路证据；仅有 retcode 9 不能断定链路故障'),
    (r'error while loading shared libraries|cannot open shared object file', '动态库', '检查缺失库及 LD_LIBRARY_PATH'),
    (r'MPI_ABORT|BAD TERMINATION|execvp error', 'MPI', '核对各 Rank 首条错误、MPI 路径与执行权限'),
    (r'timed?\s+out|(?<![A-Za-z0-9_])timeout\b(?!\s*=)|timeoutexpired|connection refused', '连接或超时', '检查节点地址、通信网卡、端口、通道建链及超时设置'),
    (r'link status:\s*DOWN|port_link:\s*no link|link_down_err\s*[:=]\s*0x[1-9a-f]', 'UB 链路', '设备侧 UB 链路未 UP，检查光模块、线缆与交换机端口；结合 plog 通道超时与 retcode 综合判定'),
    (r'device (?:is )?busy|BUSY_ABORT', '占用', '核对调度与 npu-smi info，等待资源空闲'),
    (r'check_result\s*[:=]\s*fail|^\s*\d+\s*\|.*\|\s*fail|校验失败', '校验', '检查输入、数据类型和算子结果'),
    (r'size out of range|档位不符', '数据量', '核对支持范围和实际输出档位'),
    (r'\[FAIL\]|\berror\b|\bfailed\b|Traceback', '其他异常', '查看上下文及对应 stderr'),
]

def diagnose(path, report=None):
    evidence = {}
    if path.is_file():
        files = [path]
    elif path.is_dir():
        files = sorted(f for f in path.rglob('*') if f.suffix in ('.err','.log','.txt')
                       and f.is_file() and not f.is_symlink())
        if (path/'rows.json').is_file() and not (path/'rows.json').is_symlink():
            files.append(path/'rows.json')
    else:
        raise ValueError('找不到日志或结果目录')
    if not files:
        raise ValueError('目录无可诊断文件')
    for f in files:
        seen = set()
        with f.open(errors='replace') as stream:
            if f.name == 'rows.json':
                rows = json.load(stream)
                if not isinstance(rows, list) or any(not isinstance(r,list) or len(r)!=14 for r in rows):
                    raise ValueError('rows.json 需要 14 列明细')
                for i,r in enumerate(rows,1):
                    if r[11] == 'FAIL':
                        yield 'FAIL', f'{f} 第{i}项', f'{r[13]} {r[12]}'[:350]
                continue
            for n,line in enumerate(stream,1):
                for signal, regex in ub.SIGNALS.items():
                    if signal not in evidence and regex.search(line):
                        evidence[signal] = f'{f}:{n}'
                for pattern,kind,hint in RULES:
                    if re.search(pattern,line,re.I):
                        if kind not in seen:
                            seen.add(kind)
                            yield 'FAIL', f'{f}:{n} · {kind}', line.strip()[:240]+' → '+hint
                        break
    yield from ub.correlate(evidence, report)
    yield 'INFO', '扫描文件数', str(len(files))+'，未匹配规则不代表测试通过'

def export(folder, name, rows):
    folder.mkdir(parents=True, exist_ok=True)
    doc = dict(timestamp=datetime.now().astimezone().isoformat(), version=VERSION, command=name, checks=rows)
    (folder/(name+'.json')).write_text(json.dumps(doc, ensure_ascii=False, indent=2),encoding='utf8')
    body = ''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in row)+'</tr>' for row in rows)
    header = f'Ascend Bench {VERSION} · {name}'
    (folder/(name+'.html')).write_text(f"""<!doctype html><meta charset="utf-8"><title>{header}</title>
<style>body{{font:16px system-ui;margin:4%;color:#16354e}}td,th{{padding:10px;text-align:left;overflow-wrap:anywhere}}
tr:nth-child(even){{background:#edf4fb}}table{{width:100%}}</style>
<h1>{header}</h1><table><tr><th>状态</th><th>检查项 / 来源</th><th>证据与建议</th></tr>{body}</table>""",encoding='utf8')

def cli(argv):
    name = argv[0]
    p = argparse.ArgumentParser(prog='ascend-bench '+name)
    p.add_argument('--output', type=Path)
    if name == 'doctor':
        p.add_argument('--details',action='store_true')
        p.add_argument('--edition', choices=environment.EDITIONS, default='auto',
                       help='DMI 策略，默认自动识别商用版或增强版')
        p.add_argument('--target', choices=['all','p2p','h2d','d2h','flops','hccl'], default='all')
        p.add_argument('--mpi-home')
        p.add_argument('--hccl-dir')
        group = p.add_mutually_exclusive_group()
        group.add_argument('--skip-ub', action='store_true')
        group.add_argument('--ub-required', help='所有卡必需的端口，例如 1:0,1:1')
        group.add_argument('--ub-config', type=Path, help='按卡指定必需端口的 JSON')
    else:
        p.add_argument('path', type=Path)
        p.add_argument('--doctor-report', type=Path)
    a = p.parse_args(argv[1:])
    if name == 'doctor':
        if a.target not in ('all','hccl') and (a.ub_required or a.ub_config):
            p.error('UB 检查仅适用于 all 和 hccl')
        a.required_ports = ub.requirements(a.ub_config, a.ub_required)
    rows = list(doctor(a) if name=='doctor' else diagnose(a.path, a.doctor_report))
    if name=='doctor':
        groups=grouped(rows)
        for title,status in capabilities(groups).items():
            print(title,status)
        for group in groups:
            print(group['status'],group['name'],group['count'])
            if a.details:
                for item in group['rows']:
                    print('   ',*item)
    else:
        for row in rows:
            print(*row,sep='  ')
    folder = a.output or Path('reports')/datetime.now().strftime(name+'-%Y%m%d-%H%M%S-%f')
    export(folder, name, rows)
    print('报告目录', folder)
    if any(row[0]=='FAIL' for row in rows):
        raise SystemExit(1)


def grouped(rows):
    groups={}
    for row in rows:
        level,label,desc=row
        if '_test' in label or label.startswith('libhccl'):
            key='HCCL 打流工具'
        elif label.startswith(('UB','hccn')):
            key='UB 链路'
        elif label.startswith(('健康','NPU','npu-smi','驱动','固件')):
            key='NPU 设备'
        elif label.startswith('ascend-dmi-ub'):
            key='ASCEND-DMI-UB'
        elif label.startswith('ascend-dmi'):
            key='ASCEND-DMI'
        elif label.startswith(('mpirun','MPI')):
            key='MPI 环境'
        elif label.startswith('liburma'):
            key='URMA 环境'
        elif label.startswith(('CANN','libascend')):
            key='CANN 环境'
        else:
            key='系统环境'
        groups.setdefault(key,[]).append(row)
    result=[]
    for name,items in groups.items():
        status=min((r[0] for r in items),key=['FAIL','WARN','PASS','INFO'].index)
        tested=[r for r in items if r[0]!='INFO']
        if name=='HCCL 打流工具':
            tested=[r for r in items if r[1].endswith('_test') and r[2].endswith('_test')]
        result.append(dict(name=name,status=status,rows=items,
                           count=f"{sum(r[0]=='PASS' for r in tested)}/{len(tested)}"+(' 算子' if name=='HCCL 打流工具' else ' 检查')))
    return result


def capabilities(groups):
    status={g['name']:g['status'] for g in groups}
    base=['NPU 设备','CANN 环境']
    commercial='ASCEND-DMI' in status and 'ASCEND-DMI-UB' not in status
    dmi=base+['ASCEND-DMI' if commercial else 'ASCEND-DMI-UB']
    def ready(keys):
        if any(status.get(k)=='FAIL' for k in keys):
            return '存在失败项'
        if not all(k in status for k in keys):
            return '未检查完整'
        return '需复核' if any(status[k]!='PASS' for k in keys) else '依赖通过'
    return {'H2D / D2H':ready(dmi),'P2P URMA':ready(base+['ASCEND-DMI','URMA 环境']),
            'UBMEM':'商用版不支持' if commercial else ready(dmi),'算力':ready(dmi),
            '单机 HCCL':ready(base+['HCCL 打流工具','MPI 环境','UB 链路','URMA 环境']),
            '双机 HCCL':'需另查对端及 SSH'}


def versions(cann):
    for label, paths in [
        ('CANN 版本', [cann/'version.cfg', cann/'version.info',
                       cann/(platform.machine()+'-linux')/'ascend_toolkit_install.info']),
        ('驱动版本', [Path('/usr/local/Ascend/driver/version.info')]),
        ('固件版本', [Path('/usr/local/Ascend/firmware/version.info')]),
    ]:
        for path in paths:
            try:
                with path.open(errors='replace') as stream:
                    match = re.search(r'(?im)^\s*(?:version|version_dir|package_version)\s*[:=]\s*([^\r\n]+)',stream.read(32768))
            except OSError:
                continue
            if match:
                yield 'INFO', label, match[1].strip()[:100]
                break
        else:
            yield 'INFO', label, '未从常用版本文件识别'
