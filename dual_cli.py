"""CLI and one foreground controller for the registered dual-OS server."""
import argparse
import json
from pathlib import Path
import secrets
from datetime import datetime

import batch
import dual
import hardware
import insights
import runner
import selection
import transport
from version import VERSION


def label(distribution):
    return ' ＋ '.join(node.upper()+' ['+(','.join(ids) if ids!=dual.ALL else '0–15')+']'
                      for node,ids in distribution.items())


def stamp():
    return datetime.now().strftime('%Y%m%d-%H%M%S-%f')


def show_status(data):
    print(data['name'],data['updated'],'· 空闲快照不预留设备')
    for node,info in data['nodes'].items():
        print(node.upper(),info.get('host',''),info.get('error') or f"可选 {info['available']} 张")
        if info.get('error'):
            continue
        for start in (0,8):
            print('  '+'  '.join(c['id']+' '+('未授权' if not c['allowed'] else
                   '空闲' if c['idle'] else c['state']) for c in info['cards'][start:start+8]))
    print('检查项 | OS1 | OS2 | 状态')
    for row in data['checks']:
        print(' | '.join(row[k] for k in ('label','os1','os2','status')))


def cli(argv):
    parser=argparse.ArgumentParser(prog='ascend-bench site',description='管理一台服务器上的两套 OS',
        epilog='注册后用 status 查看资源、doctor 详细对照、pick --count 8 推荐卡组。'
               '用 scene health --os auto --count 8 --dry-run 核对实际方案。')
    parser.add_argument('action',choices=('register','show','status','doctor','pick','fetch','remove'))
    parser.add_argument('job',nargs='?',help='fetch 的远端任务编号')
    parser.add_argument('--site',type=Path,help='本机站点 YAML 路径')
    parser.add_argument('--config',type=Path,help='要注册的站点 YAML')
    parser.add_argument('--replace',action='store_true')
    parser.add_argument('--yes',action='store_true')
    parser.add_argument('--json',action='store_true')
    parser.add_argument('--output',type=Path,default=Path('results'))
    parser.add_argument('--os',choices=dual.MODES,default='auto')
    parser.add_argument('--count',type=int,default=1)
    parser.add_argument('--pool')
    fields=parser.add_argument_group('注册字段')
    tips=dict(name='站点名',ssh='OS2 的 SSH 别名或 user@主机',directory='OS2 安装目录的绝对路径',
              allow_os1='OS1 卡号列表或 all，默认只读',allow_os2='OS2 卡号列表或 all，默认只读',
              os1_ip='32P 的 OS1 地址',os2_ip='32P 的 OS2 地址',nic='HCCL 网卡前缀')
    for field,hint in tips.items():
        fields.add_argument('--'+field.replace('_','-'),help=hint)
    a=parser.parse_args(argv)
    if (a.action=='fetch')!=(a.job is not None):
        parser.error('只有 fetch 需要在操作名后提供任务编号')
    file=dual.path(a.site)
    if a.action=='register':
        supplied={k:v for k,v in vars(a).items() if k in dual.FIELDS and v is not None}
        if a.config and supplied:
            parser.error('--config 与命令行站点字段不能混用')
        config=dual.read(a.config) if a.config else supplied
        dual.register(file,config,a.replace)
        print('已保存站点',file,'· 尚未连接，运行 site status 检查两侧')
        return
    config=dual.read(file)
    if a.action=='show':
        print(batch.dump_config(config))
    elif a.action=='remove':
        if not a.yes and input('仅移除本机注册配置 '+str(file)+'？输入 y > ')!='y':
            return
        file.unlink()
        print('已移除站点注册，保留历史结果')
    elif a.action=='fetch':
        job=transport.check_id(a.job)
        folder=a.output/('os2-fetch-'+stamp())
        folder.mkdir(parents=True,mode=0o700)
        rc=transport.remote(config,dict(version=VERSION,node='os2',action='fetch',job=job),folder,folder/'control')
        print('已取回 OS2 结果',folder,'原任务退出码',rc)
    elif a.action=='pick':
        selected=dual.pick(config,a.os,a.count,a.pool)
        print(json.dumps(selected) if a.json else '候选 · '+label(selected)+' · 尚未预留')
    else:
        data=dual.overview(config,a.action=='doctor')
        if a.json:
            print(json.dumps(data,ensure_ascii=False))
        else:
            show_status(data)
        if any(v.get('error') for v in data['nodes'].values()):
            raise SystemExit(2)


def menu(dry):
    while True:
        action=input('双 OS · 1 注册  2 资源  3 环境对照  4 智能选卡  5 运行方案  6 一键带宽测试  回车返回 > ').strip()
        if not action:
            return
        try:
            if action=='1':
                config=input('导入站点 YAML 路径，回车逐项填写 > ').strip()
                if config:
                    cli(['register','--config',config])
                else:
                    raw=dict(name=input('站点名称 > ') or '双 OS 服务器',ssh=input('SSH 别名 > '),
                             directory=input('OS2 安装目录 > '),
                             allow_os1=input('OS1 授权卡号或 all，回车只读 > '),
                             allow_os2=input('OS2 授权卡号或 all，回车只读 > '))
                    if input('保存本机配置？输入 y > ')=='y':
                        dual.register(dual.path(),raw)
            elif action in ('2','3'):
                cli(['status' if action=='2' else 'doctor'])
            elif action=='5':
                import bench
                batch.cli(['run',input('带 placement 的 YAML 路径 > ')]+(['--dry-run'] if dry else []),bench)
            elif action in ('4','6'):
                scope=input('auto / os1 / os2 / both，默认 auto > ') or 'auto'
                count=input('每侧卡数，默认 1 > ') or '1'
                if action=='4':
                    cli(['pick','--os',scope,'--count',count])
                else:
                    execute(dict(placement=dict(os=scope),settings=dict(devices='auto',count=int(count)),
                                 tests=[dict(type='h2d',backend='acl',metric='bw'),
                                        dict(type='d2h',backend='acl',metric='bw')]),
                            argparse.Namespace(dry_run=dry,yes=False,output=Path('results')))
        except (ValueError,OSError,ImportError,SystemExit) as exc:
            print('双 OS',exc)


def frozen(part):
    return dict(part['recipe'],placement=part['location'])


def folders_for(plan, folder, web):
    parts=plan['parts']
    if not web:
        return {node:folder/('joint' if plan['mode']=='joint' else node) for node in parts}
    return {node:folder if i==0 else folder.with_name(folder.name+'-'+node)
            for i,node in enumerate(parts)}


def dispatch(config,plan,folder,web=False,*,site=None,ceilings=None):
    """One consent boundary. Serial independent runs keep separate V3.2 batch layouts."""
    if dual.key(config)!=plan['site']:
        raise ValueError('站点配置或授权已变更，停止启动')
    control=folder/'control'
    transport.before_start(control)
    current=dual.prepare(config,json_to_source(plan['yaml']))
    if plan!=current:
        raise ValueError('可选卡组、节点身份或执行计划已变化，请重新预览')
    destinations=folders_for(plan,folder,web)
    print(plan['name'],label(plan['distribution']),flush=True)
    for node,part in plan['parts'].items():
        transport.before_start(control)
        if site and dual.limited(dual.read(site),ceilings)!=config:
            raise ValueError('站点或授权已变更，停止启动剩余任务')
        dest=destinations[node]
        if dest!=folder:
            dest.mkdir(mode=0o700)
        job=secrets.token_hex(16)
        request=transport.event_request(config,node,part,job)
        runner.save(dest/'placement.json',dict(placement=part['location'],job=job,
                    devices=part['devices'],host_scope=plan['distribution'],signature=part['signature']))
        if web and dest!=folder:
            (dest/'console.log').touch()
            runner.save(dest/'web.json',dict(name=node.upper()+' · '+part['name'],devices=part['devices'],
                        tasks=part['tasks'],total=part['total'],distribution={node:part['devices']},controller=folder.name))
        if dest!=folder:
            (dest/'suite.yaml').write_text(batch.dump_config(frozen(part)),encoding='utf-8')
        print('开始',node.upper(),part['name'],part['devices'],flush=True)
        try:
            if node=='os2':
                rc=transport.remote(config,request,dest,control)
            else:
                checked=transport.checked(request)
                with transport.child(checked,dest,control) as p:
                    rc=p.wait()
        except (OSError,ValueError,KeyboardInterrupt) as exc:
            if web and dest!=folder:
                cancelled=isinstance(exc,KeyboardInterrupt)
                runner.save(dest/'exit.json',dict(rc=130 if cancelled else 1,state='已停止' if cancelled else '失败'))
                with (dest/'console.log').open('a',encoding='utf-8') as log:
                    print(exc,file=log)
            raise
        if web and dest!=folder:
            state={0:'完成',2:'设备不可用',130:'已停止'}.get(rc,'失败')
            runner.save(dest/'exit.json',dict(rc=rc,state=state))
        print(node.upper(),'退出码',rc,'· 结果',dest,flush=True)
        if rc:
            raise SystemExit(rc)


def json_to_source(text):
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)/'request.yaml'
        p.write_text(text,encoding='utf-8')
        return batch.load_config(p)


def web_dispatch(folder):
    data=insights.read(folder/'dispatch.json')
    file=Path(data['site'])
    config=dual.limited(dual.read(file),data['allowed'])
    dispatch(config,data['plan'],folder,True,site=file,ceilings=data['allowed'])


def execute(source,args):
    file=dual.path(getattr(args,'site',None))
    config=dual.read(file)
    if getattr(args,'os',None):
        if 'placement' in source:
            raise ValueError('--os 和 YAML placement 只能选择一个')
        source['placement']=dict(os=args.os)
    if 'placement' not in source and not dual.joint_tasks(source):
        raise ValueError('站点任务需要 --os 或 YAML placement')
    if getattr(args,'accept_context',None):
        raise ValueError('分侧执行请分别验收')
    wait=getattr(args,'wait',None)
    if wait is None:
        wait=source.get('settings',{}).get('wait',0)
    if type(wait) is not int or not 0<=wait<=86400:
        raise ValueError('等待时间需要 0–86400 秒')
    plan=dual.prepare(config,source,0 if args.dry_run else wait)
    print(plan['name'],'·',label(plan['distribution']),'·',plan['total'],'个正式计划')
    print(plan['commands'])
    if args.dry_run:
        return
    if not args.yes and input('已获准使用以上各 OS 的全部目标卡？输入 y 启动 > ')!='y':
        raise SystemExit(2)
    folder=Path(args.output)/('dual-'+stamp())
    folder.mkdir(parents=True,mode=0o700)
    print('结果目录',folder,flush=True)
    runner.save(folder/'distribution.json',plan['distribution'])
    dispatch(dual.read(file),plan,folder,site=file)


def batch_run(source,args):
    batch.check_fields(source,{'name','settings','tests','scenario','placement','health','profile'})
    source=hardware.attach(source,getattr(args,'profile',None))
    batch.check_fields(source.get('settings',{}),batch.COMMON | {'devices'})
    opts={k:getattr(args,k) for k in (*selection.OPTIONS,'edition','devices') if getattr(args,k,None) is not None}
    if opts:
        if 'scenario' in source:
            source.setdefault('settings',{}).update(opts)
        else:
            if not isinstance(source.get('tests'),list):
                raise ValueError('需要有效的测试列表')
            for item in source['tests']:
                if not isinstance(item,dict):
                    raise ValueError('每个测试需要 type 和参数')
                if 'devices' in opts and item.get('type') in ('p2p','hccl'):
                    raise ValueError('P2P 与 HCCL 请在各任务中指定设备')
                item.update(opts)
    execute(source,args)


def direct(args,argv):
    if args.kind not in batch.FIELDS or args.directory or args.report or args.topology:
        raise ValueError('双 OS 单项仅支持本地测试类型、矩阵和 HCCL，或使用 run / scene')
    provided={token.split('=')[0][2:].replace('-','_') for token in argv if token.startswith('--')}
    allowed=batch.FIELDS[args.kind] | (batch.COMMON-selection.OPTIONS) | selection.OPTIONS
    unknown=provided-allowed-{'os','site','yes','output','profile','dry_run'}
    if unknown:
        raise ValueError('双 OS 不支持此单项参数 '+','.join(sorted(unknown)))
    task={k:getattr(args,k) for k in provided & allowed if getattr(args,k,None) is not None}
    task['type']=args.kind
    if args.kind=='p2p':
        task.setdefault('pair','auto')
    elif args.kind!='hccl':
        task.setdefault('devices','auto')
    if args.profile:
        task['warmup'],task['repeat']={'quick':(0,1),'standard':(2,5),'stable':(5,30)}[args.profile]
    task.pop('wait',None)
    execute(dict(tests=[task]),args)
