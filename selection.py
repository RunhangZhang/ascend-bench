"""One policy for selecting local, healthy, idle devices. Never reserves cards."""
import re
import time

import hardware


OPTIONS = {'pool', 'count', 'strategy'}


def arguments(parser):
    parser.add_argument('--count', type=int, help='自动选择的卡数，普通测试 1，卡对和矩阵 2')
    parser.add_argument('--pool', help='自动选卡范围，如 8,9,10,11')
    parser.add_argument('--strategy', choices=('first', 'topology'), help='按编号选择或优先同一规格分组')
    parser.add_argument('--edition', choices=('auto', 'commercial', 'enhanced'),
                        help='自动识别、商用版串行或增强版')


def ids(value):
    parts = value if isinstance(value, list) else str(value).split(',')
    if not parts or any(type(x) not in (str, int) or not re.fullmatch(r'0|[1-9]\d*', str(x)) for x in parts):
        raise ValueError('选卡范围应为非空卡号列表，如 8,9,10,11')
    result = set(map(str, parts))
    if len(result) != len(parts):
        raise ValueError('选卡范围不能包含重复编号')
    return result


def group_map(profile=None):
    if not profile:
        name = hardware.preferred()
        if not name:
            return {}
        profile = hardware.load(name)
    return hardware.groups(profile)


def choose(free, *, count, cards=16, pool=None, allowed=None, strategy='first', profile=None):
    if type(cards) != int or not 1 <= cards <= 256 or type(count) != int or not 1 <= count <= cards:
        raise ValueError('选卡数量必须为正整数且不超过设备编号上限')
    if strategy not in ('first', 'topology'):
        raise ValueError('strategy 需要 first 或 topology')
    scope = set(map(str, range(cards)))
    if allowed is not None:
        scope &= set(allowed)
    if pool is not None:
        requested = ids(pool)
        if not requested <= scope:
            raise ValueError('选卡范围越界或超出授权卡组')
        scope = requested
    if count > len(scope):
        raise ValueError('所需卡数超过候选范围，请检查授权和 pool')
    available = sorted(scope.intersection(free), key=int)
    selected = available[:count] if len(available) >= count else []
    same_group = False
    if strategy == 'topology' and selected:
        groups = group_map(profile)
        by_group = {}
        for card in available:
            if card in groups:
                by_group.setdefault(groups[card], []).append(card)
        group = next((g for g in by_group.values() if len(g) >= count), None)
        if group:
            selected = group[:count]
            same_group = True
    return dict(devices=selected, available=len(available), same_group=same_group)


class Picker:
    """Use one snapshot for a batch. Refresh only while waiting, never swap confirmed IDs."""
    def __init__(self, allowed=None, preview=False, profile=None):
        self.allowed, self.preview, self.profile = allowed, preview, profile
        self.free = None

    def pick(self, opts, minimum, pair=False):
        import runner
        count = opts.get('count', minimum)
        if type(count) != int or count < minimum or (pair and count != 2):
            raise ValueError('P2P 必须选择两张卡' if pair else f'至少需要 {minimum} 张卡')
        wait = opts.get('wait', 0)
        if type(wait) != int or wait < 0:
            raise ValueError('等待秒数应为非负整数')
        deadline = time.monotonic() + (0 if self.preview else wait)
        while True:
            if self.free is None:
                self.free = runner.idle(runner.snapshot())
            result = choose(self.free, count=count, cards=opts.get('cards', 16),
                            pool=opts.get('pool'), allowed=self.allowed,
                            strategy=opts.get('strategy', 'first'), profile=self.profile)
            if result['devices']:
                return result['devices']
            remaining = deadline - time.monotonic()
            status = f"空闲卡不足，需 {count} 张，当前可用 {result['available']} 张"
            if remaining <= 0:
                raise ValueError(status)
            print(status, '等待中…', flush=True)
            time.sleep(min(5, remaining))
            self.free = None


def bind(args, picker):
    field = 'pair' if args.kind == 'p2p' else 'devices'
    opts = {k: v for k, v in vars(args).items() if v is not None}
    if args.kind == 'hccl' and (args.devices == 'auto' or args.pair != '2,3'):
        raise ValueError('HCCL 请指定物理卡号')
    if args.kind != 'p2p' and args.pair == 'auto':
        raise ValueError('--pair auto 仅适用于 P2P')
    if getattr(args, field) != 'auto':
        if OPTIONS.intersection(opts):
            raise ValueError('count、pool 和 strategy 仅用于自动选卡，请指定 devices: auto 或 pair: auto')
        return
    if args.kind == 'all':
        raise ValueError('全测包含独立卡对，请用 scene basic 指定自动选卡范围')
    devices = picker.pick(opts, 2 if args.kind in ('matrix', 'p2p') else 1, args.kind == 'p2p')
    setattr(args, field, ','.join(devices))
    for key in OPTIONS:
        setattr(args, key, None)


def prompt(a):
    if a.kind != 'p2p':
        a.count = int(input('需要几张卡（回车使用默认）> ') or a.count or (2 if a.kind=='matrix' else 1))
    a.pool = input('授权范围如 8,9,10,11，回车不额外限制 > ').strip() or a.pool
    a.strategy = input('策略 first / topology，回车按编号 > ').strip() or a.strategy or 'first'
    a.wait = int(input('卡不足时最多等待几秒，回车立即退出 > ') or a.wait)
