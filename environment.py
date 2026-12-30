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


def dmi_dir():
    explicit = os.getenv('BENCH_DMI_DIR')
    if explicit:
        return Path(explicit).expanduser().resolve()
    path = shutil.which('ascend-dmi')
    if not os.getenv('BENCH_TOOLBOX_HOME') and path and Path(path).is_absolute():
        return Path(path).resolve().parent
    toolbox = Path(os.getenv('BENCH_TOOLBOX_HOME') or ASCEND/'toolbox')
    names = ('Ascend-DMI','ASCEND-DMI','ascend-dmi')
    for root in (toolbox/'latest', toolbox):
        for name in names:
            directory = root/name/'bin'
            if executable(directory/'ascend-dmi'):
                return directory.resolve()
    matches = {p.parent.resolve() for p in toolbox.glob('*/*/bin/ascend-dmi')
               if p.parents[1].name.lower()=='ascend-dmi' and executable(p)}
    if len(matches)==1:
        return matches.pop()
    if os.getenv('BENCH_TOOLBOX_HOME'):
        return (toolbox/'latest/Ascend-DMI/bin').resolve()
    return None


def dmi_path(ub=False):
    directory = dmi_dir()
    return directory/('ascend-dmi-ub' if ub else 'ascend-dmi') if directory else None


def developer_issue():
    standard = dmi_path()
    if not standard or not executable(standard):
        return '找不到标准 ascend-dmi，请加载 Toolbox 或设置 BENCH_DMI_DIR 指向 Ascend-DMI/bin'
    extension = standard.with_name('ascend-dmi-ub')
    if not executable(extension):
        return f'准备开发者环境时需提供匹配的可执行文件 {extension}，不会自动安装'
    if extension.samefile(standard) or extension.resolve().parent != standard.resolve().parent:
        return 'ascend-dmi-ub 必须是标准 ascend-dmi 同目录的独立程序'
    return ''


def require_developer(enabled):
    if not enabled:
        raise ValueError('UBMEM 仅限开发者模式。请先准备同目录的 ascend-dmi-ub，再加 --developer')
    reason = developer_issue()
    if reason:
        raise ValueError(reason)


def command(backend):
    if backend == 'ubmem':
        require_developer(True)
    path = dmi_path(backend=='ubmem')
    if backend!='ubmem' and not os.getenv('BENCH_DMI_DIR') and not os.getenv('BENCH_TOOLBOX_HOME'):
        # Preserve commands and saved plans when the active Toolbox is on PATH.
        if shutil.which('ascend-dmi'):
            return 'ascend-dmi'
    if path:
        return str(path)
    return 'ascend-dmi-ub' if backend == 'ubmem' else 'ascend-dmi'
