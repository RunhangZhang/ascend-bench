"""Integration checks over real planners and synthetic archives; no hardware access."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import batch
import bench
import checkup
import dispatch
import insights
import results
import runner
import suites
import webapp


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.ui=webapp.Platform(self.root,{'8','9','10','11'})
        for p in (patch.dict(os.environ,BENCH_DMI_DIR=str(self.root)),
                  patch('subprocess.Popen',side_effect=AssertionError('unexpected launch'))):
            p.start()
            self.addCleanup(p.stop)
        self.cfg=dict(settings=dict(devices=[8,9,10],edition='enhanced',warmup=1,repeat=2),
                      tests=[dict(type='h2d',backend='acl',metric='bw',target=80,unit='GB/s')])

    def archive(self,cfg=None,job='web-002',slow='9',fallback=False,fail=False):
        cfg=cfg or self.cfg
        web=self.root/job
        folder=web/'batch-001'
        folder.mkdir(parents=True)
        runner.save(web/'web.json',dict(name='模拟',devices=['8','9','10'],tasks=1))
        runner.save(web/'exit.json',dict(state='完成',rc=0))
        runner.save(folder/'config.json',cfg)
        state=dict(name='测试批次',status='PASS',tasks=[])
        _,plan=batch.prepare(cfg,argparse.Namespace(devices=None,dry_run=True),bench)
        for a,jobs,entry in plan:
            entry.update(status='PASS',path=str(entry['id'])+'/run')
            path=folder/entry['path']
            path.mkdir(parents=True)
            runner.save(path/'task.json',dict(args=vars(a),host='test',cann=dict(path='/cann',version='1')))
            runner.save(path/'plan.json',[vars(a),jobs])
            state['tasks'].append(entry)
            rows=[]
            labels=dispatch.scopes(a,jobs)
            for turn in range(a.repeat):
                for index,j in enumerate(jobs):
                    k,b,m,g,z,_,ids=j
                    group=labels.get(index,g)
                    if fallback:
                        group=dispatch.group_label('parallel',ids)
                        runner.save(path/'routes.json',{'|'.join(j[:4]):dict(method='parallel')})
                    devices=ids if k in ('h2d','d2h','flops') else [g]
                    for card in devices:
                        for size in ([4,8] if z=='ladder' else [4096] if k=='hccl' else [z]):
                            label='单向' if k=='p2p' else '算法带宽' if k=='hccl' else '带宽'
                            error=fail and card==slow
                            rows.append([turn*len(jobs)+index+1,turn+1,k,b,m,group,card,size,label,
                                         None if error else (60 if card==slow else 100),'GB/s',
                                         'FAIL' if error else 'PASS','执行失败' if error else '','log'])
            runner.save(path/'rows.json',rows)
        runner.save(folder/'batch.json',state)
        return folder

    def test_complete_group_dedup_and_immutable_source(self):
        folder=self.archive()
        raw=folder/'1/run/rows.json'
        before=raw.read_bytes()
        report,items,profile=checkup.inspect(folder)
        self.assertEqual(report['summary']['anomalies'],2)
        self.assertEqual(report['summary']['rate'],66.67)
        self.assertEqual(set(report['findings'][0]['codes']),{'peer','target'})
        cfg,_=checkup.recipe((report,items,profile))
        t,=cfg['tests']
        self.assertEqual((t['devices'],t['execution'],t['repeat'],t['warmup']),(['8','9','10'],'native',2,1))
        self.assertNotIn('size',t)
        self.assertEqual(raw.read_bytes(),before)

    def test_parallel_and_native_fallback_stay_parallel(self):
        for fallback in (True,False):
            self.cfg['settings']['execution']='auto' if fallback else 'parallel'
            path=self.archive(job='web-'+str(fallback),fallback=fallback)
            cfg,_=checkup.recipe(checkup.inspect(path),['1'])
            t,=cfg['tests']
            self.assertEqual(t['execution'],'parallel')
            self.assertEqual(t['devices'],['8','9','10'])
            _,tasks=batch.prepare(cfg,argparse.Namespace(devices=None,dry_run=True),bench)
            a,jobs,_=tasks[0]
            self.assertEqual(dispatch.waves(a,jobs),[[0,1,2]])

    def test_commercial_serial_and_failed_commands(self):
        self.cfg['settings']['edition']='commercial'
        path=self.archive(fail=True)
        report=checkup.inspect(path)
        t,=checkup.recipe(report)[0]['tests']
        self.assertEqual((t['execution'],t['edition'],t['devices']),('serial','commercial',['9']))
        self.assertEqual(report[0]['summary']['errors'],2)
        self.assertEqual(report[0]['summary']['failed'],0)

    def test_fallback_recovers_from_rows_but_rejects_conflicting_routes(self):
        path=self.archive(fallback=True)/'1/run'
        route=path/'routes.json'
        data=insights.read(route)
        route.unlink()
        self.assertEqual(checkup.recipe(checkup.inspect(path))[0]['tests'][0]['execution'],'parallel')
        next(iter(data.values()))['method']='native'
        runner.save(route,data)
        with self.assertRaisesRegex(ValueError,'路由'):
            checkup.recipe(checkup.inspect(path))

    def test_p2p_wave_preserves_directed_pairs_and_workbook(self):
        cfg=dict(tests=[dict(type='matrix',backend='urma',metric='bw',size='4KB',
                            devices=[8,9,10,11],target=80,unit='GB/s',edition='enhanced')])
        root=self.archive(cfg,slow='8,9')
        out,_=checkup.recipe(checkup.inspect(root))
        t,=out['tests']
        self.assertEqual(t['pairs'],['8,9','10,11'])
        for original in (out,suites.read(suites.export(out))):
            _,tasks=batch.prepare(original,argparse.Namespace(devices=None,dry_run=True),bench)
            a,jobs,_=tasks[0]
            self.assertEqual([j[3] for j in jobs],['8,9','10,11'])
            self.assertEqual(dispatch.waves(a,jobs),[[0,1]])
        t['pairs']=['8,9','10,9']
        with self.assertRaises(ValueError):
            batch.prepare(out,argparse.Namespace(devices=None,dry_run=True),bench)

    def test_hccl_scope_is_one_operator_mode_and_original_ladder(self):
        cfg=dict(tests=[dict(type='hccl',ranks=2,devices=[8,9],op='all_reduce',dtype='fp32',
                            iters=3,warmup_iters=0,mode=['aiv','ccu'],size='4KB:8KB',
                            target=150,unit='GB/s')])
        out,_=checkup.recipe(checkup.inspect(self.archive(cfg)),[1])
        task,=out['tests']
        self.assertEqual(task['mode'],'aiv')
        self.assertEqual(task['size'],'4KB:8KB')
        self.assertEqual(task['devices'],['8','9'])
        self.assertEqual(task['warmup_iters'],0)
        with patch.dict(os.environ, BENCH_MPI_HOME='/opt/demo/mpi',BENCH_HCCL_DIR='/opt/demo/hccl'):
            with self.assertRaisesRegex(ValueError,'HCCL 工具路径'):
                checkup.recipe(checkup.inspect(self.root/'web-002'),[1])
            self.archive(cfg,job='web-001')
            self.assertFalse(checkup.inspect(self.root/'web-002')[0]['baselines'])

    def test_web_rechecks_signature_and_authorization(self):
        root=self.archive()
        result=results.handle(self.ui,dict(action='health',id='web-002'))
        self.assertEqual(len(result['files']),4)
        self.assertNotIn('metrics',result)
        request=dict(action='retest',id='web-002',ids=['1'],signature=result['signature'])
        self.ui.allowed.remove('10')
        preview=results.handle(self.ui,request)
        self.assertTrue(self.ui.plan(preview['yaml'])['issues'])
        path=root/'1/run/rows.json'
        rows=insights.read(path)
        rows[0][9]+=2
        runner.save(path,rows)
        with self.assertRaisesRegex(ValueError,'已更新'):
            results.handle(self.ui,request)
        self.assertIsNone(self.ui.child)

    def test_shell_and_yaml_retest_are_identical(self):
        root=self.archive()
        request=self.root/'retry.yaml'
        request.write_text('retest: {source: web-002, ids: [1]}')
        saved=self.root/'saved.yaml'
        with contextlib.redirect_stdout(io.StringIO()):
            checkup.cli(['health',str(root)],bench)
            checkup.cli(['retest',str(root),'--ids','1','--save',str(saved)],bench)
            batch.cli(['run',str(request),'--dry-run'],bench)
        web=self.ui.plan(request.read_text())
        self.assertEqual(web['yaml'],saved.read_text())
        self.assertEqual(web['commands'],self.ui.plan(saved.read_text())['commands'])
        self.assertTrue((root/'health.xlsx').is_file())
        self.assertEqual(len(list(self.root.glob('web-*'))),1)
        for src in ('../web-002','/tmp','web-002/batch-001'):
            with self.assertRaises(ValueError):
                self.ui.plan(json.dumps(dict(retest=dict(source=src))))

    def test_history_and_explicit_thresholds(self):
        old=self.archive(job='web-001',slow=None)
        root=self.archive()
        report=checkup.inspect(root)[0]
        self.assertEqual(report['baselines'][0]['name'],'web-001')
        self.assertIn('history',report['findings'][0]['codes'])
        adjusted=checkup.inspect(root,options=dict(history_threshold=40,peer_threshold=40))[0]
        self.assertEqual(adjusted['findings'][0]['codes'],['target'])
        path=old/'1/run/task.json'
        task=insights.read(path)
        task['cann']['version']='2'
        runner.save(path,task)
        self.assertFalse(checkup.inspect(root)[0]['baselines'])
        with self.assertRaises(ValueError):
            checkup.inspect(root,baseline=old)

    def test_no_plan_no_finding_and_invalid_ids(self):
        root=self.archive()
        for ids in ([],['0'],['3'],['../../x'],[True]):
            with self.assertRaises(ValueError):
                checkup.recipe(checkup.inspect(root),ids)
        (root/'1/run/plan.json').unlink()
        with self.assertRaises(ValueError):
            checkup.recipe(checkup.inspect(root))
        clean=self.archive(job='web-003',slow=None)
        with self.assertRaises(ValueError):
            checkup.recipe(checkup.inspect(clean))

    def test_completed_batch_retest_ids_survive_summary_updates(self):
        folder=self.archive()
        state=insights.read(folder/'batch.json')
        batch.summary(folder,state)
        runner.save(folder/'batch.json',state)
        analysis,signature=checkup._review_for_retest(folder,None,['1'])
        self.assertTrue(signature)
        self.assertEqual(len(checkup.recipe(analysis,['1'],signature)[0]['tests']),1)

    def test_web_and_health_skip_uncertain_history(self):
        old=self.archive(job='web-001',slow=None)
        root=self.archive()
        def matched():
            detail=results.handle(self.ui,dict(action='detail',id='web-002'))
            return bool(detail['baseline']),bool(checkup.inspect(root)[0]['baselines'])
        self.assertEqual(matched(),(True,True))
        path=old/'1/run/task.json'
        task=insights.read(path)
        task['args']['topology']={'8,9':'A'}
        runner.save(path,task)
        self.assertEqual(matched(),(False,False))
        del task['args']['topology']
        del task['cann']['version']
        for path in (old,root):
            runner.save(path/'1/run/task.json',task)
        self.assertEqual(matched(),(False,False))

    def test_repeated_tasks_match_same_position_or_unique_name(self):
        self.cfg['tests']=[dict(self.cfg['tests'][0],name=k) for k in ('A','B')]
        old=self.archive(job='web-001',slow=None)
        current=self.archive(slow=None)
        for root in (old,current):
            path=root/'2/run/rows.json'
            rows=insights.read(path)
            for row in rows:
                row[9]=50
            runner.save(path,rows)
        report=checkup.inspect(current)[0]
        self.assertEqual([b['source_task'] for b in report['baselines']],[1,2])
        self.assertFalse(any('history' in f['codes'] for f in report['findings']))
        detail=results.handle(self.ui,dict(action='detail',id='web-002',index=1))
        self.assertEqual(detail['baseline']['task'],1)
        data=insights.load(current/'1/run')
        two=[(1,'A',data),(2,'B',data)]
        self.assertEqual(insights.historical_match(3,'B',data,two)[0],2)
        self.assertIsNone(insights.historical_match(3,'C',data,two))

    def test_health_yaml_is_shared_not_silently_dropped(self):
        cfg=dict(scenario='health',settings=dict(devices=[8]),health=dict(peer_threshold=17))
        result=self.ui.suite(dict(yaml=batch.dump_config(cfg)))
        self.assertIn('peer_threshold: 17',result['yaml'])
        cfg['health']['peer_threshold']=-1
        with self.assertRaises(ValueError):
            self.ui.plan(batch.dump_config(cfg))
