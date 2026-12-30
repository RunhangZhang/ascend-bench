"""Shared recommendations for both interfaces."""
LEVELS={'quick':[0,1],'standard':[2,5],'stable':[5,30]}
HELP={
 'h2d':'主机内存 → NPU HBM，测主机向设备写入数据的速度。',
 'd2h':'NPU HBM → 主机内存，测设备数据回传主机的速度。',
 'p2p':'源 NPU → 目的 NPU，按输入顺序测试一对卡。',
 'matrix':'测试所选 NPU 间所有有向卡对，N 张卡共 N×(N−1) 个方向。',
 'flops':'用所选精度测各卡算力，浮点为 TFLOPS，INT8 为 TOPS，越高越好。',
 'hccl':'测试集合通信。默认 AllReduce 将各卡数据归约并返回每张卡。时延 us 越低越好，算法带宽 GB/s 越高越好。'}
METRICS={'acl:bw':'ACL 自动阶梯带宽，数据量由 ascend-dmi-ub 决定。GB/s 越高越好。',
         'bw':'测传输带宽，GB/s 越高越好。','latency':'测单次传输时延，ns 越低越好。'}
DEFAULTS={'h2d':['acl:bw',''],'d2h':['acl:bw',''],'p2p':['urma:bw','4MB'],
          'matrix':['urma:bw','4MB'],'hccl':['aiv','4KB'],'flops':['fp16','']}
COUNTS={'p2p':2,'matrix':2,'hccl':2}
OPS={'all_reduce':'归约后分发给每张卡','all_gather':'汇集各卡数据并广播给所有卡',
     'reduce_scatter':'归约并按卡切分结果','reduce_scatterv':'归约并不等长切分',
     'reduce':'归约到根卡','all_gatherv':'汇集各卡不等长数据','alltoall':'所有卡互相交换分块',
     'alltoallv':'所有卡交换不等长分块','alltoallvc':'所有卡按计数交换分块',
     'broadcast':'根卡广播到所有卡','scatter':'根卡向各卡分发分块'}


def describe(kind,backend,metric):
    return HELP[kind]+METRICS.get(backend+':'+metric,METRICS.get(metric,''))


def quick(app):
    import batch
    import runner
    import tempfile
    from pathlib import Path
    import yaml
    kinds=list(DEFAULTS)
    for i,k in enumerate(kinds,1):
        print(i,k,HELP[k])
    n=int(input('选择推荐测试，回车 H2D > ') or '1')
    if not 1<=n<=len(kinds):
        raise ValueError('编号无效')
    k=kinds[n-1]
    choice,size=DEFAULTS[k]
    if k in ('h2d','d2h','p2p','matrix') and input('回车带宽，输入 l 测时延 > ').strip()=='l':
        choice='default:latency' if k in ('h2d','d2h') else 'urma:latency'
        size='4KB'
    level=input('quick / standard / stable，回车 quick > ').strip() or 'quick'
    if level not in LEVELS:
        raise ValueError('档位无效')
    warm,repeat=LEVELS[level]
    need=COUNTS.get(k,1)
    ids=input('已获授权的卡号，回车从健康空闲卡中推荐 > ').strip()
    if not ids:
        available=sorted(runner.idle(runner.snapshot()),key=int)
        if len(available)<need:
            raise ValueError('空闲卡不足')
        ids=','.join(available[:need])
    t=dict(type=k,warmup=warm,repeat=repeat)
    t['pair' if k=='p2p' else 'devices']=ids
    if k=='hccl':
        if len(ids.split(','))!=2:
            raise ValueError('推荐 HCCL 使用双卡，其他规模请选择 HCCL 菜单')
        t.update(ranks=2,mode='aiv',op='all_reduce',dtype='fp32')
    elif k=='flops':
        t.update(precision=choice)
    else:
        t['backend'],t['metric']=choice.split(':')
    if size:
        t['size']=size
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'quick.yaml'
        path.write_text(yaml.safe_dump(dict(name=k+' '+level,tests=[t])))
        batch.cli(['run',str(path)],app)
