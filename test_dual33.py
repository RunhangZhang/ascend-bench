"""Black-box plans and runs with separate, disposable OS1 and OS2 command trees."""
import contextlib
import csv
import io
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import acceptance
import batch
import bench
import checkup
from ci.dual_fixture import setup
import dual
import dual_cli
import hccl
import insights
import results
import transport
import webapp

ROOT=Path(__file__).resolve().parent


def recipe(mode='auto',count=8,**options):
    return dict(placement=dict(os=mode),tests=[dict(type='h2d',backend='acl',metric='bw',
                                                  devices='auto',count=count,**options)])


def joint():
    return dict(placement=dict(os='joint'),tests=[dict(type='hccl',ranks=32,op='all_reduce',
                                                       mode=['aiv','ccu'],size='4KB')])


class FakeServer(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.out=self.root/'results'
        env=patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        self.cfg=setup(self.root)
        self.file=dual.path()
        self.site=dual.register(self.file,self.cfg)
        self.ui=webapp.Platform(self.out,set(dual.ALL),'198.51.100.2',site=self.file,remote_allowed=set(dual.ALL))
        self.addCleanup(self.ui.close)

    def command(self,*args,ok=True):
        r=subprocess.run([sys.executable,str(ROOT/'bench.py'),*map(str,args)],text=True,
                         capture_output=True,timeout=45,cwd=self.root)
        self.assertEqual(r.returncode==0,ok,(r.stdout[-900:],r.stderr[-800:]))
        return r.stdout+r.stderr

    def free(self,side=None):
        for node in [side] if side else dual.NODES:
            for path in (self.root/node).glob('busy-*'):
                path.unlink()

    def assertUnoccupied(self):
        for n in dual.NODES:
            self.assertFalse((self.root/n/'ran').exists())
        self.assertFalse((self.root/'mpilog').exists())

    def test_01_registration_roundtrip_and_local_mode(self):
        self.assertEqual(self.file.stat().st_mode&0o777,0o600)
        self.assertEqual(self.site,dual.read(self.file))
        with self.assertRaisesRegex(ValueError,'已注册'):
            dual.register(self.file,self.cfg)
        copy=self.root/'copy.yaml'
        self.command('site','register','--config',self.file,'--site',copy)
        self.assertEqual(self.site,dual.read(copy))
        self.assertIn('demo-os2',self.command('site','show','--site',copy))
        self.command('site','remove','--site',copy,'--yes')
        self.assertFalse(copy.exists())
        self.command('h2d','--devices','8','--metric','bw','--backend','acl','--dry-run')
        self.assertFalse((self.root/'contact').exists())
        default=webapp.Platform(self.out,set(dual.ALL))
        with self.assertRaisesRegex(ValueError,'双 OS 管理未开启'):
            default.plan(batch.dump_config(recipe()))
        self.assertUnoccupied()

    def test_02_config_rejects_commands_and_expansion(self):
        for bad in (dict(ssh='-q'),dict(ssh='demo;x'),dict(ssh='acct@node -i tmp'),
                    dict(directory='/bin/../home'),dict(directory='/opt/test $HOME'),
                    dict(directory='~'),dict(password='x'),dict(allow_os1='-1'),
                    dict(allow_os1=[0,0]),dict(allow_os2='16'),dict(nic='eno1;'),
                    dict(os2_ip=self.cfg['os1_ip']),dict(os2_ip='127.0.0.1')):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                dual.validate(dict(self.cfg,**bad))
        for field in ('command','ssh','password','directory','allowed','site'):
            with self.assertRaises(ValueError):
                dual.prepare(self.site,dict(recipe(),placement={field:'x'}))
        self.assertFalse((self.root/'contact').exists())

    def test_03_web_registration_never_expands_caps(self):
        file=self.root/'web.yaml'
        app=webapp.Platform(self.out,{'2'},site=file,remote_allowed={'1'},ssh='demo-os2',directory='/opt/bench')
        def register(**kw):
            return app.registry.handle(app,dict(action='register',config=kw))
        for obj in [dict(allow_os1='all'),dict(allow_os2=[0,1]),dict(ssh='new'),dict(directory='/tmp')]:
            with self.assertRaises(ValueError):
                register(**obj)
        saved=register(allow_os1=[2],allow_os2=[1])
        self.assertEqual(saved['config']['allow_os2'],['1'])
        self.assertFalse((self.root/'contact').exists())
        dual.register(file,dict(self.cfg,ssh='different'),True)
        with self.assertRaisesRegex(ValueError,'启动时不一致'):
            app.registry.config()

    def test_04_inventory_and_partial_outage(self):
        data=json.loads(self.command('site','status','--json'))
        self.assertEqual([len(v['cards']) for v in data['nodes'].values()],[16,16])
        self.assertEqual(data['nodes']['os1']['available'],8)
        self.assertTrue(data['nodes']['os2']['cards'][0]['allowed'])
        deep=dual.overview(self.site,True)
        self.assertIn('UB 端口',[row['label'] for row in deep['checks']])
        (self.root/'os2/offline').touch()
        state=dual.overview(self.site)
        self.assertTrue(state['nodes']['os2']['error'])
        self.assertEqual(len(state['nodes']['os2']['cards']),16)
        self.assertFalse(any(c['idle'] for c in state['nodes']['os2']['cards']))
        self.assertEqual(state['nodes']['os1']['available'],8)
        self.assertEqual(set(dual.prepare(self.site,recipe())['parts']),{'os1'})
        for mode in ('os2','both'):
            with self.assertRaisesRegex(ValueError,'SSH'):
                dual.prepare(self.site,recipe(mode))
        self.assertUnoccupied()

    def test_05_smart_packing_and_halves(self):
        self.assertEqual(dual.prepare(self.site,recipe('both'))['distribution'],
                         dict(os1=dual.ALL[8:],os2=dual.ALL[:8]))
        with self.assertRaisesRegex(ValueError,'空闲卡不足'):
            dual.prepare(self.site,recipe(count=16))
        self.free('os2')
        self.assertEqual(dual.prepare(self.site,recipe(count=16))['distribution'],dict(os2=dual.ALL))
        self.assertEqual(dual.prepare(self.site,recipe())['distribution'],dict(os1=dual.ALL[8:]))
        self.assertEqual(json.loads(self.command('site','pick','--count','8','--json')),dict(os1=dual.ALL[8:]))
        for card in (0,15):
            (self.root/f'os2/busy-{card}').touch()
        with self.assertRaisesRegex(ValueError,'完整的空闲半组'):
            dual.prepare(self.site,recipe('os2'))
        self.assertUnoccupied()

    def test_06_manually_distinct_pairs_and_masks(self):
        cfg=dict(placement=dict(os='both',devices={'os1':[9,8],'os2':[0,1]}),
                 tests=[dict(type='p2p',backend='urma',metric='bw',size='32MB')])
        plan=dual.prepare(self.site,cfg)
        self.assertIn('--ds 9 --dd 8',plan['commands'])
        self.assertIn('--ds 0 --dd 1',plan['commands'])
        cfg['placement']['devices']['os2']=[8,9]
        with self.assertRaisesRegex(ValueError,'OS2.*占用'):
            dual.prepare(self.site,cfg)
        with self.assertRaisesRegex(ValueError,'授权'):
            dual.prepare(dict(self.site,allow_os1=['9']),cfg)
        self.assertUnoccupied()

    def test_07_choose_capable_os_and_freeze_resolved_tool(self):
        (self.root/'os2/ascend-dmi-ub').unlink()
        plan=dual.prepare(self.site,recipe('os2'))
        self.assertEqual(plan['parts']['os2']['recipe']['tests'][0]['edition'],'commercial')
        self.assertIn('串行',plan['commands'])
        with self.assertRaisesRegex(ValueError,'商用版'):
            dual.prepare(self.site,recipe('os2',execution='native'))
        self.assertEqual(set(dual.prepare(self.site,recipe(execution='native'))['parts']),{'os1'})
        self.assertUnoccupied()

    def test_08_no_rebind_after_consent(self):
        plan=self.ui.prepare(batch.dump_config(recipe()))
        self.assertEqual(set(plan['distribution']),{'os1'})
        (self.root/'os1/busy-8').touch()
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.ui.start(dict(confirm=True,ticket=plan['ticket']))
        with self.assertRaisesRegex(ValueError,'重新预览'):
            self.ui.start(dict(confirm=True,ticket=plan['ticket']))
        self.assertUnoccupied()

    def test_09_joint_contract(self):
        self.free()
        plan=dual.prepare(self.site,joint())
        self.assertEqual(list(plan['parts']),['os1'])
        self.assertEqual(len(plan['devices']),32)
        self.assertEqual(plan['total'],2)
        self.assertEqual(plan['commands'].count('-n 32 '),2)
        self.assertEqual(plan['commands'].count('-p 16 '),2)
        self.assertIn('ccu_sched',plan['commands'])
        pinned=dual_cli.frozen(plan['parts']['os1'])
        self.assertEqual(pinned['placement']['peer_id'],'demo-host-2')
        pinned['placement']['peer_id']='new-host'
        with self.assertRaisesRegex(ValueError,'OS2.*主机已改变'):
            dual.prepare(self.site,pinned)
        self.ui.registry.peer=None
        with self.assertRaisesRegex(ValueError,'peer'):
            self.ui.plan(json.dumps(joint()))
        with self.assertRaisesRegex(ValueError,'授权'):
            dual.prepare(dict(self.site,allow_os2=dual.ALL[:8]),joint())
        (self.root/'os2/busy-12').touch()
        with self.assertRaisesRegex(ValueError,'OS2.*12'):
            dual.prepare(self.site,joint())
        self.assertUnoccupied()

    def test_10_joint_detects_duplicate_and_drift(self):
        self.free()
        (self.root/'os2/duplicate').touch()
        with self.assertRaisesRegex(ValueError,'指向当前 OS'):
            dual.prepare(self.site,joint())
        (self.root/'os2/duplicate').unlink()
        folder=self.root/'os2/alt'
        folder.mkdir()
        (folder/'version.cfg').write_text('version=different')
        with self.assertRaisesRegex(ValueError,'CANN'):
            dual.prepare(self.site,joint())
        self.assertEqual(dual.prepare(self.site,recipe('os2'))['total'],1)
        self.assertUnoccupied()

    def test_11_reject_cross_host_mutations(self):
        for cfg in [dict(joint(),placement=dict(os='both')),dict(recipe(),placement=dict(os='joint')),
                    dict(joint(),tests=joint()['tests']+recipe()['tests']),
                    dict(joint(),placement=dict(os='joint',devices={'os1':[8]})),
                    dict(recipe(),placement=dict(os='os1',devices=dict(os2=[9])))]:
            with self.assertRaises(ValueError):
                dual.prepare(self.site,cfg)
        cfg=joint()
        cfg['tests'][0]['hosts']=['198.51.100.1','198.51.100.4']
        with self.assertRaisesRegex(ValueError,'节点顺序'):
            dual.prepare(self.site,cfg)
        self.assertFalse((self.root/'contact').exists())

    def test_12_no_remote_broadening_and_readonly(self):
        app=webapp.Platform(self.out,set(dual.ALL),site=self.file)
        with self.assertRaisesRegex(ValueError,'只读'):
            app.plan(json.dumps(recipe('os2',1)))
        app=webapp.Platform(self.out,set(),site=self.file,remote_allowed={'0','1'})
        plan=app.plan(json.dumps(recipe('auto',2)))
        self.assertEqual(plan['devices'],['os2:0','os2:1'])
        with self.assertRaisesRegex(ValueError,'授权'):
            app.plan(json.dumps(recipe('os1',1)))
        self.assertUnoccupied()

    def test_13_cli_remote_and_no_duplicate_on_fetch(self):
        self.command('h2d','--os','os2','--backend','acl','--metric','bw','--count','2',
                     '--output',self.out,'--yes')
        rows,=self.out.rglob('rows.json')
        self.assertEqual(len(insights.read(rows)),50)
        self.assertEqual(insights.load(rows)['location']['os'],'os2')
        self.assertFalse((self.root/'os1/ran').exists())
        commands=(self.root/'os2/ran').read_text()
        self.assertIn('-d 0,1 ',commands)
        place,=self.out.rglob('placement.json')
        recovered=self.root/'recovered'
        self.command('site','fetch',insights.read(place)['job'],'--output',recovered)
        copy,=recovered.rglob('rows.json')
        self.assertEqual(rows.read_bytes(),copy.read_bytes())
        self.assertEqual(commands,(self.root/'os2/ran').read_text())

    def test_14_remote_retest_stays_remote(self):
        source=self.root/'target.yaml'
        source.write_text(batch.dump_config(recipe('os2',2,target=90,unit='GB/s')))
        self.command('run',source,'--output',self.out,'--yes')
        root=next(self.out.rglob('batch.json')).parent
        self.assertTrue((root/'health.xlsx').is_file())
        follow=checkup.recipe(checkup.inspect(root),['1'])[0]
        self.assertEqual(follow['placement']['os'],'os2')
        self.assertEqual(dual.prepare(self.site,follow)['distribution'],{'os2':['0','1']})
        self.assertIn('OS2',self.command('retest',root,'--ids','1','--dry-run'))
        with self.assertRaisesRegex(ValueError,'站点已变更'):
            dual.prepare(dict(self.site,ssh='other'),follow)
        with self.assertRaisesRegex(ValueError,'主机已改变'):
            dual.prepare(self.site,dict(follow,placement=dict(follow['placement'],host_id='other')))

    def wait(self):
        self.ui.child.wait(timeout=35)
        status=self.ui.status()
        if status['rc']!=0:
            self.fail(status['log'][-900:])
        return status

    def test_15_independent_web_runs_and_no_merged_averages(self):
        plan=self.ui.prepare(json.dumps(recipe('both',2)))
        self.ui.start(dict(confirm=True,ticket=plan['ticket']))
        master=self.wait()['id']
        paths=[]
        for n,job in [('os1',master),('os2',master+'-os2')]:
            detail=results.handle(self.ui,dict(action='detail',id=job))
            self.assertEqual(detail['state'],'完成')
            self.assertIn(n.upper(),detail['name'])
            self.assertEqual(detail['meta']['执行 OS'],n.upper())
            self.assertTrue(detail['sibling'])
            self.assertIsNone(detail['baseline'])
            reused=results.handle(self.ui,dict(action='reuse',id=job))
            self.assertEqual(set(self.ui.plan(reused['yaml'])['distribution']),{n})
            paths.append(results._batch(self.out/job))
        data=acceptance.collect(paths)
        with self.assertRaisesRegex(ValueError,'不同 OS|不同主机'):
            acceptance.prepare(None,data,'merge',bench)

    def test_16_no_relaunch_on_stale_signature(self):
        part=dual.prepare(self.site,recipe('os1'))['parts']['os1']
        req=transport.event_request(self.site,'os1',part,'1'*32)
        req['signature']='stale'
        with self.assertRaisesRegex(ValueError,'不一致'):
            transport.checked(req)
        req['signature']=part['signature']
        (self.root/'os1/busy-8').touch()
        with self.assertRaisesRegex(ValueError,'占用'):
            transport.checked(req)
        self.assertUnoccupied()

    def test_17_ssh_and_return_path_constraints(self):
        cmd=transport.command(self.site)
        self.assertIn('-oStrictHostKeyChecking=yes',cmd)
        self.assertIn('-oBatchMode=yes',cmd)
        self.assertEqual(cmd[-1],'/opt/bench/ascend-bench _node')
        for value in ['../etc', 'abc', 'A'*32, 'a'*33]:
            with self.assertRaises(ValueError):
                transport.check_id(value)
        for path in ['../x.json','/tmp/a.log','batch-20250101-120000-123456/../../a.json',
                     'batch-20250101-120000-123456/ssh','batch-20250101-120000-123456/p.sh']:
            with self.assertRaises(ValueError):
                transport.artifact_name(path)
        with self.assertRaises(ValueError):
            transport.decode(b'{"version":"3.2.0"}\n')
        self.assertUnoccupied()

    def test_18_worker_signature_includes_tool_changes(self):
        part=dual.prepare(self.site,recipe('os1'))['parts']['os1']
        with (self.root/'os1/ascend-dmi-ub').open('a') as f:
            f.write('\n# New build\n')
        with self.assertRaisesRegex(ValueError,'不一致'):
            transport.checked(transport.event_request(self.site,'os1',part,'2'*32))
        self.assertUnoccupied()

    def test_19_pause_and_stop_at_remote_boundary(self):
        (self.root/'os2/slow').touch()
        plan=self.ui.prepare(json.dumps(recipe('os2',1,repeat=4)))
        start=self.ui.start(dict(ticket=plan['ticket'],confirm=True))
        deadline=time.monotonic()+15
        ran=self.root/'os2/ran'
        while not ran.exists() and time.monotonic()<deadline:
            time.sleep(.05)
        self.assertTrue(ran.exists())
        self.ui.control('pause',start['id'])
        while self.ui.status()['state']=='等待暂停' and time.monotonic()<deadline:
            time.sleep(.1)
        self.assertEqual(self.ui.status()['state'],'已暂停')
        self.ui.control('stop',start['id'])
        self.ui.child.wait(timeout=10)
        self.assertEqual(len(ran.read_text().splitlines()),1)
        self.assertEqual(self.ui.status()['rc'],130)

    def test_20_joint_executes_mpi_only_on_controller(self):
        self.free()
        file=self.root/'joint.yaml'
        file.write_text(batch.dump_config(joint()))
        self.command('run',file,'--yes','--output',self.out)
        logs=(self.root/'mpilog').read_text().splitlines()
        self.assertEqual(len(logs),2)
        self.assertTrue(all('-n 32 ' in l and '-p 16 ' in l for l in logs))
        hostfile,=self.out.rglob('hostfile')
        self.assertEqual(hostfile.read_text(),'198.51.100.1:16\n198.51.100.2:16\n')
        self.assertFalse((self.root/'remote').exists())

    def test_21_corrupt_or_incomplete_transfers_fail_closed(self):
        job='batch-20260101-123000-123456/batch.json'
        def verify(*events):
            stream=io.BytesIO(b''.join(transport.encode(dict(version=transport.VERSION,**e)) for e in events))
            with tempfile.TemporaryDirectory() as tmp:
                return transport.receive(stream,Path(tmp),None,dict(action='fetch'),None)
        with self.assertRaisesRegex(ValueError,'中断'):
            verify(dict(file=job),dict(block='e30='))
        with self.assertRaisesRegex(ValueError,'校验失败'):
            verify(dict(file=job),dict(block='e30='),dict(sha256='0'*64),dict(done=0))
        with self.assertRaisesRegex(ValueError,'顺序'):
            verify(dict(file=job),dict(done=0))
        self.command('site','fetch','b'*32,'--output',self.out,ok=False)
        self.assertUnoccupied()

    def test_22_authorization_change_between_two_sides(self):
        plan=dual.prepare(self.site,recipe('both',1))
        self.out.mkdir()
        original=transport.child
        def first(*args,**kwargs):
            process=original(*args,**kwargs)
            dual.register(self.file,dict(self.cfg,allow_os2=[]),True)
            return process
        with patch.object(transport,'child',first),contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError,'授权已变更'):
                dual_cli.dispatch(self.site,plan,self.out,site=self.file)
        self.assertTrue((self.root/'os1/ran').is_file())
        self.assertFalse((self.root/'os2/ran').exists())

    def test_23_shipped_examples_and_command_line(self):
        base=ROOT/'examples'
        readonly=dual.read(base/'site.example.yaml')
        self.assertFalse(readonly['allow_os1'] or readonly['allow_os2'])
        for example in ('auto','both','pairs','joint'):
            if example=='joint':
                self.free()
            text=self.command('run',base/f'dual-{example}.yaml','--dry-run')
            self.assertIn('OS1',text)
            if example!='auto':
                self.assertIn('OS2',text)
        self.assertIn('OS2',self.command('scene','health','--os','both','--count',8,'--dry-run'))
        self.assertIn('-n 32 ',self.command('hccl','--os','joint','--ranks',32,'--op','all_reduce',
                                            '--mode','aiv','--size','4KB','--dry-run'))
        self.assertUnoccupied()

    def test_24_small_hccl_and_whole_host_guard(self):
        for field in [dict(count=2),dict(devices=[0,1]),dict(pool=[0,1])]:
            with self.assertRaisesRegex(ValueError,'整机'):
                dual.prepare(self.site,dict(joint(),settings=field))
        template=dict(placement=dict(os='os2'),settings=dict(count=2,pool=[1,2,3]),
                      tests=[dict(type='hccl',ranks=2,devices='auto',mode='aiv',size='4KB')])
        cfg=self.root/'small.yaml'
        cfg.write_text(batch.dump_config(template))
        self.command('run',cfg,'--output',self.out,'--yes')
        command=(self.root/'mpilog').read_text()
        self.assertIn('ASCEND_RT_VISIBLE_DEVICES 1,2',command)
        self.assertIn('-n 2 ',command)
        self.assertEqual(next(self.out.rglob('hostfile')).read_text(),'127.0.0.1:2\n')

    def test_25_remote_pause_resume_completion(self):
        (self.root/'os2/slow').touch()
        plan=self.ui.prepare(json.dumps(recipe('os2',1,repeat=2)))
        job=self.ui.start(dict(ticket=plan['ticket'],confirm=True))['id']
        ran=self.root/'os2/ran'
        deadline=time.monotonic()+20
        while not ran.exists() and time.monotonic()<deadline:
            time.sleep(.05)
        self.ui.control('pause',job)
        while self.ui.status()['state']=='等待暂停' and time.monotonic()<deadline:
            time.sleep(.1)
        self.assertEqual(self.ui.status()['state'],'已暂停')
        self.assertEqual(self.ui.status()['done'],1)
        self.ui.control('resume',job)
        self.wait()
        self.assertEqual(len(ran.read_text().splitlines()),2)
        self.assertFalse((self.out/job/'paused').exists())

    def test_26_keep_a_whole_half_for_the_next_job(self):
        self.free()
        (self.root/'os2/busy-15').touch()
        self.assertEqual(dual.pick(self.site,'auto',2),{'os2':['8','9']})
        plan=dual.prepare(self.site,recipe('auto',2))
        self.assertEqual(plan['distribution'],{'os2':['8','9']})
        self.assertEqual(dual.prepare(self.site,recipe('auto',2,strategy='first'))['distribution'],
                         {'os2':['0','1']})
        self.assertEqual(dual.pick(self.site,'os2',8),{'os2':dual.ALL[:8]})
        for name in ('ascend-dmi','ascend-dmi-ub'):
            (self.root/'os2'/name).unlink()
        self.assertEqual(dual.pick(self.site,'auto',2),{'os2':['8','9']})
        self.assertEqual(dual.prepare(self.site,recipe('auto',2))['distribution'],{'os1':['0','1']})
        self.assertUnoccupied()

    def test_27_missing_or_down_links_do_not_count_as_a_match(self):
        def compare(state):
            return dual.comparisons({n:dict(environment={'UB 端口':state}) for n in dual.NODES})[0]['status']
        self.assertEqual(compare('1:0 DOWN'),'发现 DOWN')
        self.assertEqual(compare('1:0 UNKNOWN'),'未确认')
        self.assertEqual(compare(''),'未确认')
        self.assertEqual(compare('32 个观察端口 UP'),'一致')
        self.assertUnoccupied()

    def test_28_dropped_session_stop_and_fetch_without_relaunch(self):
        (self.root/'os2/slow').touch()
        part=dual.prepare(self.site,recipe('os2',1,repeat=3))['parts']['os2']
        job='d'*32
        request=transport.event_request(self.site,'os2',part,job)
        ran=self.root/'os2/ran'
        with subprocess.Popen(transport.command(self.site),stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as p:
            try:
                p.stdin.write(transport.encode(request))
                p.stdin.flush()
                self.assertEqual(transport.decode(p.stdout.readline())['ready'],part['signature'])
                p.stdin.write(b'begin\n')
                p.stdin.flush()
                deadline=time.monotonic()+10
                while not ran.exists() and time.monotonic()<deadline:
                    time.sleep(.05)
                self.assertTrue(ran.exists())
            finally:
                p.stdin.close()
                p.stdout.close()
                p.wait(timeout=15)
        self.assertEqual(len(ran.read_text().splitlines()),1)
        done=insights.read(self.root/'remote'/job/'finished.json')
        self.assertEqual(done['rc'],130)
        self.command('site','fetch',job,'--output',self.out)
        batchfile,=self.out.rglob('batch.json')
        self.assertEqual(insights.read(batchfile)['status'],'暂停')
        self.assertEqual(len(ran.read_text().splitlines()),1)

    def test_29_entry_point_and_missing_ack(self):
        env=dict(os.environ,CANN_ENV=str(self.root/'none'),TOOLBOX_ENV=str(self.root/'none'))
        request=dict(action='status',version=transport.VERSION,node='os2',allowed=['8'])
        p=subprocess.run([str(ROOT/'ascend-bench'),'_node'],input=transport.encode(request),
                         capture_output=True,env=env,timeout=15)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(transport.decode(p.stdout)['result']['available'],1)
        part=dual.prepare(self.site,recipe('os2',1))['parts']['os2']
        req=transport.event_request(self.site,'os2',part,'e'*32)
        p=subprocess.run(transport.command(self.site),input=transport.encode(req),
                         capture_output=True,timeout=15)
        ready,error=p.stdout.splitlines(keepends=True)
        self.assertEqual(transport.decode(ready)['ready'],part['signature'])
        with self.assertRaisesRegex(ValueError,'未收到执行确认'):
            transport.decode(error)
        self.assertUnoccupied()

    def test_30_cli_menu_without_test_execution(self):
        env=dict(os.environ,CANN_ENV=str(self.root/'none'),TOOLBOX_ENV=str(self.root/'none'))
        p=subprocess.run([str(ROOT/'ascend-bench'),'--dry-run'],input='15\n2\n4\nboth\n8\n\nq\n',
                         capture_output=True,env=env,text=True,timeout=15)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('OS1 [8,9,10,11,12,13,14,15]',p.stdout)
        self.assertIn('OS2 [0,1,2,3,4,5,6,7]',p.stdout)
        self.assertUnoccupied()

    def test_31_quick_rejects_non_collectives_in_joint_requests(self):
        # Changing the HTML control, importing YAML or mixing tasks cannot
        # route a DMI test through the 32-rank path.
        for kind in ('h2d','d2h','matrix','p2p','flops'):
            task=dict(type=kind,ranks=32)
            for tests in ([task],joint()['tests']+[task]):
                with self.subTest(kind=kind,mixed=len(tests)>1),self.assertRaisesRegex(ValueError,'只支持'):
                    self.ui.prepare(json.dumps(dict(placement=dict(os='joint'),tests=tests)))
        self.assertFalse(self.ui.previews)
        self.assertFalse((self.root/'contact').exists())
        self.assertUnoccupied()

    def test_32_both_full_groups_are_not_one_32p_job(self):
        self.free()
        for cfg in (recipe('both',16),dict(placement=dict(os='both'),
                    tests=[dict(type='hccl',ranks=16,mode='aiv',op='all_reduce',size='4KB')])):
            plan=self.ui.plan(batch.dump_config(cfg))
            self.assertEqual(plan['mode'],'both')
            self.assertEqual(plan['distribution'],dict(os1=dual.ALL,os2=dual.ALL))
            self.assertEqual(len(plan['parts']),2)
            self.assertNotIn('-n 32 ',plan['commands'])
            self.assertEqual(self.ui.plan(plan['yaml']),plan)
        plan=self.ui.plan(json.dumps(joint()))
        self.assertEqual(plan['mode'],'joint')
        self.assertEqual(list(plan['parts']),['os1'])
        self.assertEqual(plan['commands'].count('-n 32 '),2)
        self.assertUnoccupied()

    def test_33_quick_preserves_os_and_p2p_direction_on_yaml_handoff(self):
        cfg=dict(name='P2P',placement=dict(os='both',devices=dict(os1=['9','8'],os2=['3','1'])),
                 tests=[dict(type='p2p',edition='auto',execution='auto',backend='urma',
                             metric='bw',size='4MB',repeat=1,warmup=0)])
        plan=self.ui.plan(json.dumps(cfg))
        self.assertIn('--ds 9 --dd 8',plan['commands'])
        self.assertIn('--ds 3 --dd 1',plan['commands'])
        self.assertEqual(self.ui.plan(plan['yaml']),plan)
        with self.assertRaisesRegex(ValueError,'不能覆盖 OS'):
            self.ui.suite(dict(yaml=plan['yaml'],selection=['8','9']))
        self.assertUnoccupied()

    def test_34_web_joint_approval_rechecked_if_os2_busy_or_scope_changes(self):
        self.free()
        source=batch.dump_config(joint())
        approval=self.ui.prepare(source)
        busy=self.root/'os2/busy-9'
        busy.touch()
        with self.assertRaisesRegex(ValueError,'OS2.*9'):
            self.ui.start(dict(confirm=True,ticket=approval['ticket']))
        busy.unlink()
        approval=self.ui.prepare(source)
        dual.register(self.file,dict(self.cfg,allow_os2=dual.ALL[:8]),replace=True)
        with self.assertRaisesRegex(ValueError,'授权'):
            self.ui.start(dict(confirm=True,ticket=approval['ticket']))
        self.assertFalse(self.ui.previews)
        self.assertUnoccupied()

    def test_35_readonly_site_edit_does_not_erase_or_expand_device_permissions(self):
        app=webapp.Platform(self.out,set(),site=self.file,remote_allowed={'2'})
        self.addCleanup(app.close)
        show=app.registry.handle(app,dict(action='show'))
        self.assertEqual(show['saved_masks'],dict(os1=dual.ALL,os2=dual.ALL))
        edit=dict(action='register',replace=True,config=dict(name='changed',nic='demo'))
        changed=app.registry.handle(app,edit)
        self.assertEqual(changed['config']['allow_os1'],[])
        self.assertEqual(changed['config']['allow_os2'],['2'])
        self.assertEqual(dual.read(self.file)['allow_os1'],dual.ALL)
        self.assertEqual(dual.read(self.file)['allow_os2'],dual.ALL)
        edit['config']['allow_os2']='all'
        with self.assertRaisesRegex(ValueError,'授权上限'):
            app.registry.handle(app,edit)
        edit['config']['allow_os2']=''
        self.assertEqual(app.registry.handle(app,edit)['config']['allow_os2'],[])
        self.assertEqual(dual.read(self.file)['allow_os2'],[])
        self.assertUnoccupied()

    def test_36_full_hccl_presets_match_web_and_reports(self):
        self.free()
        self.assertEqual((len(hccl.OPS),len(hccl.MODES)),(11,4))
        combinations=set(itertools.product(hccl.MODES,hccl.OPS,[2**e for e in range(10,31)]))
        for ranks,location in [(16,'os1'),(32,'joint')]:
            with self.subTest(ranks=ranks):
                file=ROOT/'examples'/f'galaxy-hccl-{ranks}p.yaml'
                plan=self.ui.plan(file.read_text())
                self.assertEqual((plan['mode'],plan['tasks'],plan['total']),(location,1,44))
                self.assertEqual(plan['commands'].count(f'-n {ranks} '),44)
                self.assertEqual(plan['commands'].count('-b 1024 -e 1073741824 -f 2 -d fp32 -p 16'),44)
                self.assertEqual(plan['commands'].count('-r 0'),12)
                self.assertEqual(self.ui.plan(plan['yaml']),plan)
                self.assertFalse((self.root/'mpilog').exists())
                folder=self.out/str(ranks)
                self.command('run',file,'--yes','--output',folder)
                calls=(self.root/'mpilog').read_text().splitlines()
                self.assertEqual(len(calls),44)
                self.assertTrue(all(('-envall' in cmd)==(ranks==32) for cmd in calls))
                (self.root/'mpilog').unlink()
                raw,=folder.rglob('rows.json')
                summary,=folder.rglob('batch.json')
                with (raw.parent/'HCCL性能.csv').open(encoding='utf-8-sig',newline='') as stream:
                    entries=list(csv.reader(stream))[1:]
                self.assertEqual(len(entries),924)
                self.assertEqual({(e[0],e[1],int(e[3])) for e in entries},combinations)
                self.assertTrue(all(e[2]==f'{ranks}P fp32' and e[4]=='1' and float(e[5])==8
                                    and float(e[6])==41 for e in entries))
                with (summary.parent/'HCCL性能.csv').open(encoding='utf-8-sig',newline='') as stream:
                    self.assertEqual([row[2:] for row in list(csv.reader(stream))[1:]],entries)
                with (raw.parent/'AIV与CCU对比.csv').open(encoding='utf-8-sig') as stream:
                    self.assertEqual(len(list(csv.reader(stream)))-1,231)
                rows=insights.load(raw)
                self.assertEqual(rows['location']['os'],location)
                self.assertEqual(len(rows['rows']),1848)
                self.assertTrue(all(r[11]=='PASS' for r in rows['rows']))
                for parent,book in ((raw.parent,'benchmark.xlsx'),(summary.parent,'batch.xlsx')):
                    self.assertTrue((parent/'report.html').is_file())
                    self.assertTrue((parent/book).is_file())

    def test_37_partial_operators_modes_and_busy_full_plan(self):
        self.free()
        request=joint()
        t=request['tests'][0]
        t.update(op=['reduce','all_gather'],mode=['default','aicpu_ts'],size='8KB:1MB',repeat=3)
        plan=self.ui.plan(json.dumps(request))
        self.assertEqual(plan['total'],12)
        self.assertEqual(plan['commands'].count('-b 8192 -e 1048576 -f 2'),4)
        for op,mode in itertools.product(t['op'],t['mode']):
            self.assertIn(f'/{op}_test -b 8192 -e 1048576 -f 2 -d fp32 -p 16 -a {mode}',plan['commands'])
        for field,value in [('op',[]),('mode',[]),('size','8KB:4KB')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.ui.plan(json.dumps(dict(request,tests=[dict(t,**{field:value})])))
        ticket=self.ui.prepare((ROOT/'examples/galaxy-hccl-32p.yaml').read_text())['ticket']
        (self.root/'os2/busy-3').touch()
        with self.assertRaisesRegex(ValueError,'OS2.*3'):
            self.ui.start(dict(ticket=ticket,confirm=True))
        self.assertUnoccupied()


if __name__=='__main__':
    unittest.main()
