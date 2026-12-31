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
EDITIONS = ('auto', 'commercial', 'enhanced')


def resolve(edition='auto'):
    """Select a routing policy. Missing tools must still allow offline previews."""
    if edition not in EDITIONS:
        raise ValueError('edition 需要 auto / commercial / enhanced')
    if edition == 'auto':
        return capabilities()['edition']
    return edition


def supports(kind, backend, metric, edition='auto'):
    """Restrict an otherwise valid recipe by edition, independently of installed files."""
    if kind == 'hccl' or resolve(edition) == 'enhanced':
        return True
    if kind in ('p2p', 'matrix'):
        return backend == 'urma' and metric == 'bw'
    if kind in ('h2d', 'd2h'):
        return backend == 'acl' and metric == 'bw'
    return kind == 'flops'


def tool(kind, backend, edition='auto'):
    """Matrix jobs also resolve to P2P. HCCL has its own planner."""
    if resolve(edition) == 'commercial' or (kind in ('p2p', 'matrix') and backend == 'urma'):
        return STANDARD
    return UB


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


def command(kind, backend, edition='auto'):
    name = tool(kind, backend, edition)
    path = dmi_path(name == UB)
    if path and not (os.getenv('BENCH_DMI_DIR') or os.getenv('BENCH_TOOLBOX_HOME')):
        if shutil.which(name):
            return name
    return str(path) if path else name


def _issue(name, path, standard):
    if not path or not shutil.which(str(path)):
        return f'缺少可执行文件 {path or name}，请加载 Toolbox 或设置 BENCH_DMI_DIR'
    if name == UB and standard and standard.is_file() and path.samefile(standard):
        return 'ascend-dmi-ub 必须是独立程序，请勿用 ascend-dmi 代替'
    return ''


def issue(name):
    standard = dmi_path()
    return _issue(name, dmi_path(True) if name == UB else standard, standard)


def capabilities():
    """Inspect file identities only. Never run DMI or touch devices during discovery."""
    paths = {STANDARD: dmi_path(), UB: dmi_path(True)}
    tools = {name: dict(path=str(path or ''), issue=_issue(name, path, paths[STANDARD]))
             for name, path in paths.items()}
    standard = not tools[STANDARD]['issue']
    ub = not tools[UB]['issue']
    # With neither binary installed, keep the complete legacy plan for dry runs.
    edition = 'commercial' if standard and not ub else 'enhanced'
    return dict(edition=edition, standard=standard, ub=ub, tools=tools)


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
