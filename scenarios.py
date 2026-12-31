"""Resolve a named scenario to ordinary, inspectable batch tasks on fixed cards."""
import environment
import selection


def catalog():
    """One catalog for the Web workbench, interactive menu and command line."""
    return [
        dict(id='health', name='快速健康检查', min_cards=1, enhanced_only=False, warmup=0, repeat=1,
             description='H2D、D2H 阶梯带宽与 FP16 算力，默认采样一次。'),
        dict(id='basic', name='整机基础性能', min_cards=2, enhanced_only=False, warmup=1, repeat=3,
             description='所选卡的 H2D、D2H、FP16 算力及 32 MiB URMA 有向矩阵。'),
        dict(id='fabric', name='卡间互联矩阵', min_cards=2, enhanced_only=False, warmup=1, repeat=3,
             description='逐方向测量所选卡之间的 32 MiB P2P URMA 带宽。'),
        dict(id='concurrency', name='多卡并发对照', min_cards=2, enhanced_only=True, warmup=1, repeat=3,
             description='使用相同卡组分别测量串行、仅原生和多进程 H2D、D2H 带宽。'),
        dict(id='compute', name='算力专项', min_cards=1, enhanced_only=False, warmup=1, repeat=3,
             description='FP16、BF16、FP32、FP8 与 INT8，按精度分别统计。'),
        dict(id='hccl', name='HCCL 专项', min_cards=2, enhanced_only=False, warmup=0, repeat=3,
             description='单机 2、4、8 或 16 卡，AIV 与 CCU 的 FP32 AllReduce 小用例。'),
        dict(id='acceptance', name='项目交付验收', min_cards=2, enhanced_only=False, warmup=1, repeat=3,
             description='双向拷贝、URMA 矩阵和多精度算力，增强版加测时延。可配硬件规格。'),
    ]


def _bandwidth():
    return [dict(type=d, backend='acl', metric='bw', name=d.upper() + ' 阶梯带宽') for d in ('h2d', 'd2h')]


def _tasks(scenario, ids, commercial):
    import batch

    if scenario in ('health', 'basic', 'fabric'):
        tasks = [] if scenario == 'fabric' else _bandwidth() + [dict(type='flops', precision='fp16', name='FP16 算力')]
        if scenario != 'health':
            tasks.append(dict(type='matrix', backend='urma', metric='bw', size='32MB', name='URMA 带宽矩阵'))
        return tasks
    if scenario == 'compute':
        return [dict(type='flops', precision=p, name=p.upper() + ' 算力')
                for p in ('fp16', 'bf16', 'fp32', 'fp8', 'int8')]
    if scenario == 'concurrency':
        return [dict(task, name=task['type'].upper() + ' · ' + label, execution=mode)
                for mode, label in [('serial', '串行'), ('native', '仅原生'), ('parallel', '多进程')]
                for task in _bandwidth()]
    if scenario == 'hccl':
        n = len(ids)
        if n not in (2, 4, 8, 16) or ids != sorted(ids) or ids[-1] > 15:
            raise ValueError('HCCL 专项需要 2、4、8 或 16 张升序排列的 0–15 号卡')
        # Replace the example's cards. The 16-rank launcher uses the entire host.
        task, = batch.load_config(batch.TEMPLATES/'hccl_pair.yaml')['tests']
        task.pop('devices', None)
        task.update(ranks=n, name=f'{n} 卡 AllReduce · AIV 与 CCU')
        if n < 16:
            task['devices'] = ids.copy()
        return [task]
    if scenario == 'acceptance':
        tasks = batch.load_config(batch.TEMPLATES/'acceptance.yaml')['tests']
        if any('devices' in t or 'pair' in t for t in tasks):
            raise ValueError('验收模板不得覆盖场景选卡')
        available = []
        for task in tasks:
            if commercial and task.get('metric') == 'latency':
                continue
            kind = task['type']
            if kind == 'flops':
                task['name'] = '多精度算力'
            else:
                label = 'URMA 矩阵' if kind == 'matrix' else kind.upper()
                task['name'] = label + (' 带宽' if task['metric'] == 'bw' else ' 时延')
            available.append(task)
        return available
    raise ValueError('未知测试场景')


def expand(cfg):
    """Freeze one scenario after the caller has selected and authorized its cards."""
    import batch

    batch.check_fields(cfg, {'scenario', 'name', 'settings', 'profile'})
    scenario = cfg.get('scenario')
    spec = next((item for item in catalog() if item['id'] == scenario), None)
    if not spec:
        raise ValueError('未知测试场景，可选 ' + ', '.join(item['id'] for item in catalog()))
    settings = cfg.get('settings', {})
    batch.check_fields(settings, (batch.COMMON - selection.OPTIONS) | {'devices'})
    validated = {key: batch.option(key, value) for key, value in settings.items()}
    if validated.get('devices', 'auto') == 'auto':
        raise ValueError('场景展开前必须确定 settings.devices 卡号')
    ids = [int(v) for v in validated['devices'].split(',')]
    if len(ids) != len(set(ids)) or max(ids) >= settings.get('cards', 16):
        raise ValueError('场景设备编号重复或越界')
    if len(ids) < spec['min_cards']:
        raise ValueError(f"{spec['name']}至少需要 {spec['min_cards']} 张卡")
    edition = environment.resolve(settings.get('edition', 'auto'))
    commercial = edition == 'commercial'
    mode = settings.get('execution', 'auto')
    if commercial and spec['enhanced_only']:
        raise ValueError('商用版仅支持串行，多卡并发对照需要增强版 ascend-dmi-ub')
    if scenario == 'concurrency':
        if mode != 'auto' or settings.get('concurrency', len(ids)) < len(ids):
            raise ValueError('并发对照需要完整卡组，请保留 execution 为 auto 并取消并发上限')
    elif commercial and scenario != 'hccl':
        if mode not in ('auto', 'serial'):
            raise ValueError('商用版场景仅支持串行执行')
        mode = 'serial'
    options = {'warmup': spec['warmup'], 'repeat': spec['repeat'], **settings}
    options.update(devices=ids, edition=edition, execution=mode)
    result = dict(name=batch.label(cfg.get('name', spec['name'])), settings=options,
                  tests=_tasks(scenario, ids, commercial))
    if 'profile' in cfg:
        result['profile'] = cfg['profile']
    return result
