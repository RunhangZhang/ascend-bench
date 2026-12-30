"""Discover the active installation; never modify Toolbox files."""
import os
import shutil
from pathlib import Path

ASCEND = Path('/usr/local/Ascend')


def executable(path):
    return path.is_file() and os.access(path, os.X_OK)


def cann_roots():
    override = os.getenv('BENCH_CANN_HOME')
    if override:
        return [Path(override)]
    roots = [Path(os.environ[k]) for k in ('ASCEND_HOME_PATH','ASCEND_TOOLKIT_HOME','ASCEND_HOME')
             if os.getenv(k)]
    roots += [ASCEND / d for d in ('cann','ascend-toolkit/latest','cann/latest','latest')]
    return list(dict.fromkeys(roots))


STANDARD = 'ascend-dmi'
UB = 'ascend-dmi-ub'


def tool(kind, backend):
    """Matrix jobs also resolve to P2P. HCCL has its own planner."""
    return STANDARD if kind in ('p2p', 'matrix') and backend == 'urma' else UB


def dmi_path(ub=False):
    name = UB if ub else STANDARD
    explicit = os.getenv('BENCH_DMI_DIR')
    if explicit:
        return Path(explicit).expanduser().resolve()/name
    toolbox = Path(os.getenv('BENCH_TOOLBOX_HOME') or ASCEND/'toolbox')
    if not os.getenv('BENCH_TOOLBOX_HOME'):
        path = shutil.which(name)
        if path:
            return Path(path).absolute()
        sibling = shutil.which(STANDARD if ub else UB)
        if sibling and executable(Path(sibling).parent/name):
            return Path(sibling).absolute().parent/name
    for root in (toolbox/'latest', toolbox):
        for directory in ('Ascend-DMI','ASCEND-DMI','ascend-dmi'):
            path = root/directory/'bin'/name
            if executable(path):
                return path.parent.resolve()/name
    matches = {p.parent.resolve()/name for p in toolbox.glob('*/*/bin/'+name)
               if p.parents[1].name.lower()=='ascend-dmi' and executable(p)}
    if len(matches)==1:
        return matches.pop()
    if os.getenv('BENCH_TOOLBOX_HOME'):
        return (toolbox/'latest/Ascend-DMI/bin').resolve()/name
    return None


def command(kind, backend):
    name = tool(kind, backend)
    path = dmi_path(name == UB)
    if path and not (os.getenv('BENCH_DMI_DIR') or os.getenv('BENCH_TOOLBOX_HOME')):
        if shutil.which(name):
            return name
    return str(path) if path else name


def issue(name):
    path = dmi_path(name == UB)
    if not path or not shutil.which(str(path)):
        return f'缺少可执行文件 {path or name}，请加载 Toolbox 或设置 BENCH_DMI_DIR'
    if name == UB:
        standard = dmi_path()
        if standard and standard.is_file() and path.samefile(standard):
            return 'ascend-dmi-ub 必须是独立程序，请勿用 ascend-dmi 代替'
    return ''


def cann_identity():
    """Record the resolved installation and available version, without probing devices."""
    import diagnostics
    cann = diagnostics.discover()[0]
    try:
        path = str(cann.resolve())
    except (OSError, RuntimeError):
        path = str(cann)
    _, _, version = next(diagnostics.versions(cann))
    return {'path': path, 'version': '' if version == '未从常用版本文件识别' else version}
