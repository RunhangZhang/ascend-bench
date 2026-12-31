"""Loopback-only UI for a trusted, user-owned Ascend Bench workspace."""
import argparse
import ipaddress
import dispatch
import json
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import batch
import catalog
import hardware
import bench
import diagnostics
import environment
import hccl
import insights
import runner
import scenarios
import selection
from version import VERSION

BASE = Path(__file__).resolve().parent
STATIC = {'/': ('index.html','text/html'), '/app.js': ('app.js','text/javascript'),
          '/app.css': ('app.css','text/css')}
for module in ('projects', 'results', 'dual', 'hccl'):
    for extension, mime in [('js','text/javascript'), ('css','text/css')]:
        asset = f'{module}.{extension}'
        STATIC['/'+asset] = (asset,mime)
REPORTS = {'report.html','matrix.html','comparison.html','doctor.html','health.html'}
DOWNLOADS = {'matrix.csv','并发统计.csv','routes.json','acceptance.xlsx','project.xlsx','galaxy.xlsx','acceptance.json','doctor.json','batch.xlsx','benchmark.xlsx','comparison.csv','性能分布.csv','尖峰明细.csv',
             'health.xlsx','health.json','体检明细.csv',
             '验收明细.csv','验收汇总.csv','批次汇总.csv','统计.csv','明细.csv','HCCL性能.csv','AIV与CCU对比.csv'}
MODES = {'pause':'pause','resume':'run','stop':'stop'}


def cardset(value):
    if value=='all':
        return set(map(str,range(16)))
    if not value:
        return set()
    parts = value.split(',')
    if len(parts)!=len(set(parts)) or not set(parts)<=set(map(str,range(16))):
        raise ValueError('授权卡号需为 all 或 0–15，逗号分隔且不能重复')
    return set(parts)


def stamp():
    return datetime.now().strftime('%Y%m%d-%H%M%S-%f')


def existing(root, name):
    if not isinstance(name,str) or not name or name.startswith('/') or '..' in Path(name).parts:
        raise ValueError('文件路径无效')
    path = root/name
    if path.resolve()!=path or not path.is_file():
        raise ValueError('结果文件不存在或不是普通文件')
    return path


class Platform:
    def __init__(self,root,allowed,peer=None,*,site=None,remote_allowed=None,ssh=None,directory=None):
        self.root = root.resolve()
        self.allowed = allowed
        self.peer = peer
        self.registry=None
        if site is not None:
            import dual_web
            self.registry=dual_web.Registry(site,allowed,remote_allowed,ssh,directory,peer)
        self.doctor_lock = threading.Lock()
        self.lock = threading.RLock()
        self.child = self.folder = None
        self.previews = {}
        self.token = secrets.token_urlsafe(32)
        self.session = secrets.token_urlsafe(32)
        self.templates = {p.stem:p.read_text() for p in sorted(batch.TEMPLATES.glob('*.yaml'))}
        self.monitor_lock = threading.Lock()
        self.cache = (0, {})
        self.closed = False

    def doctor(self,data):
        target = data.get('target','all')
        if target not in ('all','p2p','h2d','d2h','flops','hccl'):
            raise ValueError('未知诊断目标')
        if not self.doctor_lock.acquire(blocking=False):
            raise ValueError('已有环境诊断正在执行')
        try:
            opts = argparse.Namespace(target=target,mpi_home=None,edition=data.get('edition','auto'),
                                      hccl_dir=None,skip_ub=data.get('skip_ub') is True,required_ports={})
            checks=list(diagnostics.doctor(opts))
            folder=self.root/('doctor-'+stamp())
            folder.mkdir(mode=0o700,parents=True)
            diagnostics.export(folder,'doctor',checks)
            groups=diagnostics.grouped(checks)
            return dict(checks=checks,groups=groups,capabilities=diagnostics.capabilities(groups),path=folder.name+'/doctor.html')
        finally:
            self.doctor_lock.release()

    def monitor(self):
        with self.monitor_lock:
            if time.monotonic()-self.cache[0]<4 and self.cache[1]:
                return self.cache[1]
            try:
                text = runner.snapshot()
                free = runner.idle(text)
                cards = [{'id':label.split()[-1], 'state':desc, 'status':level,
                          'idle':label.split()[-1] in free, 'allowed':label.split()[-1] in self.allowed}
                         for level,label,desc in diagnostics.devices(text)]
                error = '' if cards else '无法识别设备表，禁止启动测试'
            except (ValueError,OSError,subprocess.TimeoutExpired) as e:
                cards,error = [],str(e)
            data = dict(cards=cards,error=error,updated=datetime.now().strftime('%H:%M:%S'))
            self.cache = (time.monotonic(),data)
            return data

    def pick(self,data):
        status=self.monitor()
        if status['error']:
            raise ValueError(status['error'])
        idle={c['id'] for c in status['cards'] if c['idle'] and c['allowed']}
        return selection.choose(idle, count=data.get('count'),pool=data.get('pool'),
                                strategy=data.get('strategy','first'),allowed=self.allowed)

    def suite(self,data):
        import base64
        import suites
        if 'file' in data:
            cfg=suites.read(base64.b64decode(data['file'],validate=True))
        else:
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'suite.yaml'
                path.write_text(data['yaml'])
                cfg=batch.load_config(path)
        if isinstance(cfg,dict) and 'retest' in cfg:
            import checkup
            if 'selection' in data:
                raise ValueError('复测使用原卡组，请关闭跟随选卡')
            cfg=checkup.from_yaml(cfg,None,platform=self)
        if isinstance(cfg,dict) and 'placement' in cfg:
            raise ValueError('请在快速测试或 YAML 中直接编辑分侧方案，不能覆盖 OS 和设备范围')
        if 'profile' in data and isinstance(cfg,dict):
            cfg.pop('profile',None)
            hardware.attach(cfg,data.get('profile'))
        cfg=batch.normalize(cfg,allowed=self.allowed)
        if 'indices' in data:
            cfg=suites.select(cfg,data['indices'],data.get('devices',''))
            for item,limit in zip(cfg['tests'],data.get('limits',[])):
                item.pop('target',None)
                item.pop('unit',None)
                if limit:
                    item.update(target=limit[0],unit=limit[1])
        if 'selection' in data:
            ids=data['selection']
            if not isinstance(ids,list) or not ids or any(type(x)!=str or x not in self.allowed for x in ids):
                raise ValueError('请选择已授权的设备')
            cardset(','.join(ids))
            tasks=suites.flatten(cfg)
            for i,task in enumerate(tasks,1):
                kind=task['type']
                if kind=='p2p' and len(ids)!=2:
                    raise ValueError(f'第 {i} 项 P2P 需按源卡、目的卡顺序选择两张卡')
                if kind=='matrix' and len(ids)<2:
                    raise ValueError(f'第 {i} 项矩阵至少需要两张卡')
                if kind=='hccl':
                    ranks=task.get('ranks')
                    if ranks in (16,32):
                        raise ValueError('整机或双机 HCCL 请关闭跟随工作台选卡，核对原方案')
                    if ranks!=len(ids) or ids!=sorted(ids,key=int):
                        raise ValueError(f'第 {i} 项 HCCL 需要按升序选择 {ranks} 张卡')
            cfg=suites.select(cfg,list(range(1,len(tasks)+1)),','.join(ids))
        text=batch.dump_config(cfg)
        plan=self.plan(text)
        response=dict(yaml=text,rows=suites.flatten(cfg),name=plan['name'])
        if data.get('export'):
            response['file']=base64.b64encode(suites.export(dict(cfg,name=plan['name']))).decode()
        return response

    def plan(self, text):
        if not isinstance(text,str) or not text.strip() or len(text.encode())>262144:
            raise ValueError('请输入不超过 256 KiB 的配置')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'test.yaml'
            path.write_text(text)
            cfg = batch.load_config(path)
        if isinstance(cfg,dict) and 'retest' in cfg:
            import checkup
            cfg=checkup.from_yaml(cfg,None,platform=self)
            text=batch.dump_config(cfg)
        import dual
        if isinstance(cfg,dict) and ('placement' in cfg or self.registry and dual.joint_tasks(cfg)):
            if not self.registry:
                raise ValueError('双 OS 管理未开启，请指定 web --dual 或 --site')
            return self.registry.plan(cfg)
        frozen=batch.normalize(cfg,allowed=self.allowed)
        if frozen is not cfg:
            cfg=frozen
            text=batch.dump_config(cfg)
        if isinstance(cfg,dict) and isinstance(cfg.get('tests'),list):
            for item in [cfg.get('settings',{}),*cfg['tests']]:
                if not isinstance(item,dict):
                    continue
                if 'cards' in item and (type(item['cards']) is not int or not 1<=item['cards']<=16):
                    raise ValueError('网页只允许每机 1 至 16 卡')
                for key in ('devices','pair'):
                    if key in item:
                        selection=batch.option(key,item[key])
                        if selection=='auto':
                            raise ValueError('网页执行需固定具体卡号，请将 auto 改为设备列表')
                        cardset(selection)
        name,tasks = batch.plan_fixed(cfg,True,bench)
        commands,ids,issues = [],set(),[]
        tools = set()
        total = 0
        if cfg.get('profile'):
            commands.append(hardware.summary(cfg['profile']))
        for a,jobs,row in tasks:
            devices=a.pair.replace(',', ' → ') if a.kind=='p2p' else row['devices']
            policy=a.edition if a.kind!='hccl' else 'HCCL'
            commands.append(f"{row['name']} · 设备 {devices} · 预热 {a.warmup} · 重复 {a.repeat} · {policy} · {dispatch.describe(a,jobs)}")
            commands.append(catalog.describe(a.kind,jobs[0][1],jobs[0][2]))
            if a.kind=='hccl' and a.ranks==32:
                commands.append('OS1 0–15 ＋ OS2 0–15 · 32 卡联合通信')
                if not self.peer or a.hosts.split(',')[1]!=self.peer:
                    issues.append('双机任务需要服务启动时明确指定 --peer 对端 IP')
            for job in jobs:
                ids.update(job[6])
                if a.kind!='hccl':
                    tools.add(environment.tool(a.kind,job[1],a.edition))
            total += row['planned']
            item=cfg['tests'][row['id']-1]
            if 'target' in item:
                commands.append(f"验收目标 {item['target']} {item['unit']}")
            elif cfg.get('profile'):
                commands.extend(hardware.preview(cfg['profile'],dispatch.scoped_jobs(a,jobs)))
            commands.extend(dispatch.preview(a,j) for j in jobs[:50])
            if len(jobs)>50:
                commands.append(f'仅展示前 50 种，共 {len(jobs)} 种命令')
        if not ids<=self.allowed:
            issues.append('超出本服务授权卡组，请核对 --allow-devices')
        return dict(name=name,yaml=text,devices=sorted(ids,key=int),total=total,commands='\n'.join(commands),
                    issues=issues, tasks=len(tasks),
                    toolIssues=[e for tool in sorted(tools) if (e:=environment.issue(tool))])

    def acceptance(self,data):
        import acceptance
        import yaml
        paths=[]
        for rel in data.get('history',[]):
            path=existing(self.root,rel)
            if path.name not in ('batch.json','rows.json'):
                raise ValueError('请选择批次或单项原始结果')
            paths.append(path.parent if path.name=='batch.json' else path)
        if data.get('action')=='test' and paths:
            raise ValueError('全测请清除历史选择')
        cfg=None
        if data.get('yaml'):
            req={k:data[k] for k in ['yaml','selection','profile'] if k in data}
            cfg=yaml.safe_load(self.suite(req)['yaml'])
        action=data.get('action')
        if not cfg and action!='merge':
            raise ValueError('请先选择测试方案')
        ctx,todo,note=acceptance.prepare(cfg,acceptance.collect(paths),action,bench,
                                         data.get('template',''),data.get('overwrite') is True,data.get('pair',''),data.get('library',''))
        if not cfg and data.get('profile'):
            ctx['config']=dict(profile=hardware.load(data['profile']))
        if todo:
            plan=self.prepare(batch.dump_config(todo),ctx)
            return dict(note=note,plan=plan)
        folder=acceptance.folder(self.root)
        result=acceptance.write(ctx,folder)
        return dict(note=note,summary=result,files=[str(p.relative_to(self.root))
                    for p in sorted(folder.iterdir()) if p.name in DOWNLOADS|REPORTS])

    def sources(self):
        result=[]
        for name in ('batch.json','rows.json'):
            for p in self.root.rglob(name):
                if p.is_file() and p.resolve()==p:
                    result.append(dict(path=str(p.relative_to(self.root)),time=p.stat().st_mtime))
        return sorted(result,key=lambda r:-r['time'])

    def prepare(self, text,context=None):
        plan = self.plan(text)
        if context and plan.get('distribution'):
            raise ValueError('分侧任务请在快速测试或 YAML 中发起，在各侧结果中单独验收')
        with self.lock:
            key = secrets.token_urlsafe(18)
            # Tickets belong to a single frozen plan, not to the last tab to preview.
            now = time.monotonic()
            self.previews = {k:v for k,v in self.previews.items() if now-v[0]<=300}
            if len(self.previews) >= 16:
                self.previews.pop(next(iter(self.previews)))
            self.previews[key] = (now,plan['yaml'],plan,context)
            return dict(plan, ticket=key)

    def start(self, data):
        with self.lock:
            if self.closed or (self.child and self.child.poll() is None):
                raise ValueError('已有任务执行中或服务正在退出')
            key = data.get('ticket')
            if data.get('confirm') is not True or not isinstance(key,str) or key not in self.previews:
                raise ValueError('请重新预览并明确确认使用权')
            created,text,plan,context = self.previews.pop(key)
            if time.monotonic()-created>300 or plan!=self.plan(text):
                raise ValueError('预览已过期或配置已变化，请重新预览')
            if plan['issues']:
                raise ValueError(' / '.join(plan['issues']))
            if not plan.get('distribution') and not set(plan['devices'])<=runner.idle(runner.snapshot()):
                raise ValueError('目标卡占用、异常或状态不明，未启动')
            if plan['toolIssues']:
                raise ValueError(' / '.join(plan['toolIssues']))
            folder = self.root/('web-'+stamp())
            folder.mkdir(mode=0o700,parents=True)
            cfg = folder/'suite.yaml'
            cfg.write_text(self.registry.reusable(plan) if plan.get('distribution') else text,encoding='utf-8')
            metadata = {k:context[k] for k in ('project','project_id') if context and k in context}
            runner.save(folder/'web.json',dict(plan,**metadata))
            env = dict(os.environ, ASCEND_BENCH_CONTROL=str(folder/'control'),
                       ASCEND_BENCH_SCOPE=','.join(plan['devices']))
            extra=[]
            if context:
                runner.save(folder/'accept-input.json',context)
                extra=['--accept-context',str(folder/'accept-input.json')]
            command=(self.registry.command(folder,plan) if plan.get('distribution') else
                     ['run',str(cfg),'--yes','--output',str(folder)]+extra)
            with (folder/'console.log').open('wb') as log:
                self.child = subprocess.Popen([sys.executable,'-u',str(BASE/'bench.py'),*command],stdout=log,stderr=subprocess.STDOUT,
                                              stdin=subprocess.DEVNULL,env=env,start_new_session=True)
            self.folder = folder
            return self.status()

    def control(self, action, job_id):
        with self.lock:
            if not self.child or self.child.poll() is not None or self.folder.name!=job_id:
                raise ValueError('当前任务不存在')
            ctrl = self.folder/'control'
            if ctrl.exists() and ctrl.read_text()=='stop':
                raise ValueError('任务正在停止')
            tmp = ctrl.with_suffix('.tmp')
            tmp.write_text(MODES[action])
            tmp.replace(ctrl)
            return self.status()

    def status(self):
        with self.lock:
            if not self.child:
                return {'state':'空闲','active':False,'log':''}
            folder = self.folder
            rc = self.child.poll()
            ctrl = folder/'control'
            action = ctrl.read_text() if ctrl.exists() else 'run'
            if rc is None:
                state = {'run':'运行中','pause':'已暂停' if (folder/'paused').exists() else '等待暂停',
                         'stop':'等待停止'}[action]
            else:
                state = {0:'完成',2:'设备不可用',130:'已停止'}.get(rc,'失败')
            if rc is not None and not (folder/'exit.json').exists():
                runner.save(folder/'exit.json',dict(rc=rc,state=state))
            with (folder/'console.log').open('rb') as f:
                f.seek(max(0,os.fstat(f.fileno()).st_size-32000))
                log = f.read().decode(errors='replace')
            plan = insights.read(folder/'web.json')
            def completed(directory):
                count=sum(1 for _ in directory.glob('batch-*/*/*/state/*.json'))
                progress=directory/'remote-progress.json'
                if rc is None and progress.is_file():
                    count=max(count,insights.read(progress)['completed'])
                return count
            done=completed(folder)
            if plan.get('mode')=='both':
                done+=completed(folder.with_name(folder.name+'-os2'))
            return dict(state=state,active=rc is None,id=folder.name,log=log,rc=rc,
                        done=min(done,plan['total']),total=plan['total'],name=plan['name'],devices=plan['devices'])

    def history(self):
        results=[]
        for p in self.root.rglob('*.html'):
            if p.name not in REPORTS or p.resolve()!=p or not p.is_file():
                continue
            rel = str(p.relative_to(self.root))
            results.append(dict(path=rel, time=p.stat().st_mtime,
                                rows=p.name=='report.html' and (p.parent/'rows.json').is_file(),
                                files=[str(q.relative_to(self.root)) for q in sorted(p.parent.iterdir())
                                       if q.name in DOWNLOADS and q.is_file()]))
        return sorted(results,key=lambda item:-item['time'])

    def compare(self,data):
        def read(key):
            report = existing(self.root,data.get(key))
            if report.name!='report.html':
                raise ValueError('仅支持有原始数据的单项报告')
            existing(self.root,str(report.relative_to(self.root).with_name('rows.json')))
            for name in ('environment.txt','task.json','plan.json'):
                if (report.parent/name).is_symlink():
                    raise ValueError('不读取链接')
            return insights.load(report.parent)
        base,current = read('base'),read('current')
        threshold = float(data.get('threshold',5))
        if not math.isfinite(threshold) or threshold<0:
            raise ValueError('请输入非负阈值')
        if not insights.aggregate(base)[0] or insights.counts(base)[1] or insights.counts(base)[2] not in (0,'未知'):
            raise ValueError('请选择完整成功的基线')
        dest = self.root/('compare-'+stamp())
        dest.mkdir(parents=True,mode=0o700)
        insights.page(dest,current,base,threshold)
        return {'path':dest.name+'/comparison.html'}

    def close(self):
        with self.lock:
            self.closed = True
            self.previews.clear()
            if self.child and self.child.poll() is None:
                try:
                    self.control('stop',self.folder.name)
                except ValueError:
                    pass
        if self.child:
            self.child.wait()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,data,kind='application/json',code=200,headers=None):
        if not isinstance(data,bytes):
            data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        for k,v in (headers or {}).items():
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self,post):
        app = self.server.app
        host = self.headers.get('Host','')
        if not re.fullmatch(r'(?:127\.0\.0\.1|localhost)(?::\d+)?',host):
            return self.respond({'error':'仅限本机地址'},code=403)
        url = unquote(urlsplit(self.path).path)
        if not post and url in STATIC:
            file,kind=STATIC[url]
            return self.respond((BASE/'web'/file).read_bytes(),kind+'; charset=utf-8',
                                headers={'Content-Security-Policy':"default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"})
        if post:
            if self.headers.get('Origin','http://'+host)!='http://'+host or self.headers.get_content_type()!='application/json':
                return self.respond({'error':'请求来源或类型错误'},code=403)
            size = int(self.headers.get('Content-Length','0'))
            if not 0<size<=(12*1024**2 if url in ('/api/accept','/api/report-templates') else 524288):
                raise ValueError('无效请求长度')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError('需要 JSON 对象')
            if url=='/api/login':
                if not secrets.compare_digest(str(data.get('token','')).encode(),app.token.encode()):
                    return self.respond({'error':'访问码错误'},code=401)
                return self.respond({'ok':True}, headers={'Set-Cookie':f'{self.server.cookie}={app.session}; Path=/; HttpOnly; SameSite=Lax'})
        cookie = SimpleCookie(self.headers.get('Cookie','')).get(self.server.cookie)
        if not cookie or not secrets.compare_digest(cookie.value.encode(),app.session.encode()):
            return self.respond({'error':'请使用服务启动时的访问码登录'},code=401)
        if post:
            if url=='/api/site':
                if not app.registry:
                    raise ValueError('双 OS 管理未开启')
                return self.respond(app.registry.handle(app,data))
            if url=='/api/report-templates':
                import report_templates
                if data.get('op')=='resolve':
                    raise ValueError('未知操作')
                return self.respond(report_templates.manage(data))
            if url=='/api/accept':
                return self.respond(app.acceptance(data))
            if url=='/api/network':
                return self.respond(hardware.inventory(hardware.load(data['name']) if data.get('name') else None))
            if url=='/api/baselines':
                with app.lock:
                    if data.get('save') is True:
                        p=hardware.save_baselines(data)
                        return self.respond(dict(names=hardware.names(),profile=p))
                    p=hardware.load(data['name']) if data.get('name') else None
                    values,kept=hardware.editable(p or {})
                    return self.respond(dict(profile=p,values=values,preserved=len(kept),
                                             catalog=hardware.presets()))
            if url=='/api/profiles':
                import base64
                if data.get('file'):
                    profile=hardware.save(base64.b64decode(data['file'],validate=True),data.get('replace') is True)
                else:
                    profile=hardware.load(data['name']) if data.get('name') else hardware.EXAMPLE
                result=dict(names=hardware.names(),profile=profile,preferred=hardware.preferred(data.get('default')))
                if data.get('export'):
                    result['file']=base64.b64encode(hardware.workbook(profile)).decode()
                return self.respond(result)
            if url=='/api/suite':
                return self.respond(app.suite(data))
            if url=='/api/pick':
                return self.respond(app.pick(data))
            if url=='/api/doctor':
                return self.respond(app.doctor(data))
            if url=='/api/plan':
                return self.respond(app.plan(data.get('yaml')))
            if url=='/api/projects':
                import projects
                return self.respond(projects.handle(app,data))
            if url=='/api/results':
                import results
                return self.respond(results.handle(app,data))
            if url=='/api/preview':
                return self.respond(app.prepare(data.get('yaml')))
            if url=='/api/start':
                return self.respond(app.start(data))
            if url=='/api/compare':
                return self.respond(app.compare(data))
            if url=='/api/control' and data.get('action') in MODES:
                return self.respond(app.control(data['action'],data.get('id')))
        elif url=='/api/info':
            caps=environment.capabilities()
            return self.respond(dict(version=VERSION,dual=app.registry is not None,capabilities=caps,scenarios=scenarios.catalog(),
                                     profiles=hardware.names(),preferred=hardware.preferred(),defaults=catalog.DEFAULTS,
                                     descriptions=catalog.HELP,metrics=catalog.METRICS,levels=catalog.LEVELS,
                                     counts=catalog.COUNTS,operations=catalog.OPS,allowed=sorted(app.allowed,key=int),templates=app.templates,
                                     hccl=dict(ops=hccl.OPS,modes=hccl.MODES,sizes=hccl.sizes('all')),
                                     dmiUB=str(environment.dmi_path(True) or '未发现'),
                                     toolIssues=[item['issue'] for name,item in caps['tools'].items() if item['issue'] and
                                                 (name!=environment.UB or caps['edition']!='commercial')],
                                     cann=str(diagnostics.discover()[0]),dmi=str(environment.dmi_path() or '未发现')))
        elif url=='/api/devices':
            return self.respond(app.monitor())
        elif url=='/api/status':
            return self.respond(app.status())
        elif url=='/api/sources':
            return self.respond(app.sources())
        elif url=='/api/history':
            return self.respond(app.history())
        elif url.startswith('/files/'):
            path = existing(app.root,url[7:])
            if path.name in REPORTS:
                return self.respond(path.read_bytes(),'text/html; charset=utf-8',headers={
                    'Content-Security-Policy':"sandbox allow-scripts allow-downloads; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"})
            if path.name in DOWNLOADS:
                return self.respond(path.read_bytes(),'application/octet-stream',headers={'Content-Disposition':'attachment'})
        self.respond({'error':'未找到'},code=404)

    def handle_api(self,post):
        try:
            self.dispatch(post)
        except (BrokenPipeError,ConnectionResetError):
            pass
        except (OSError,ValueError,TypeError,KeyError,ImportError,IndexError,subprocess.TimeoutExpired) as exc:
            self.respond({'error':str(exc)},code=400)

    def do_GET(self):
        self.handle_api(False)

    def do_POST(self):
        self.handle_api(True)


def server(app,port):
    httpd = ThreadingHTTPServer(('127.0.0.1',port),Handler)
    httpd.app = app
    httpd.cookie = 'ascend_'+str(httpd.server_port)
    return httpd


def cli(argv):
    parser=argparse.ArgumentParser(prog='ascend-bench web')
    parser.add_argument('--port',type=int,default=8080)
    parser.add_argument('--results',type=Path,default=Path('results'))
    parser.add_argument('--allow-devices',default='',help='all 授权 0–15，或填写卡号列表如 8,9；默认只读')
    parser.add_argument('--peer',type=ipaddress.IPv4Address)
    parser.add_argument('--dual',action='store_true',help='在快速测试和设备与环境中启用双 OS，默认关闭')
    parser.add_argument('--site',type=Path,help='使用指定站点并启用双 OS 支持')
    parser.add_argument('--os2-ssh',help='首次网页注册时许可的 SSH 别名')
    parser.add_argument('--os2-dir',help='OS2 安装目录，默认 /opt/ascend-bench')
    parser.add_argument('--allow-os2-devices',default='',help='独立授权 OS2 的卡号或 all，默认只读')
    args=parser.parse_args(argv)
    if not 0<=args.port<=65535:
        parser.error('端口无效')
    import dual
    site=dual.path(args.site) if args.dual or args.site else None
    if not site and (args.os2_ssh or args.os2_dir or args.allow_os2_devices):
        parser.error('注册或授权 OS2 请加 --dual 或 --site')
    platform=Platform(args.results,cardset(args.allow_devices),str(args.peer) if args.peer else None,
                      site=site,remote_allowed=cardset(args.allow_os2_devices),ssh=args.os2_ssh,directory=args.os2_dir)
    with server(platform,args.port) as httpd:
        print(f'Ascend Bench {VERSION}  http://127.0.0.1:{httpd.server_port}/',flush=True)
        print('访问码',platform.token,flush=True)
        print('P2P URMA 使用 ascend-dmi，其他 DMI 测试使用 ascend-dmi-ub',flush=True)
        print('授权卡号',args.allow_devices or '只读预览',flush=True)
        if site:
            print('双 OS 管理',site,'OS2 授权上限',args.allow_os2_devices or '只读预览',flush=True)
        def terminate(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM,terminate)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print('等待当前命令结束…',flush=True)
        finally:
            platform.close()
