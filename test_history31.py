"""DMI edition provenance in archived reports, comparisons and acceptance projects."""
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import acceptance
import bench
import environment
import insights
import projects
import results
import runner


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cann = dict(path='/cann', version='test')
        self.h2d = [1,1,'h2d','acl','bw','8','8',4096,'带宽',42,'GB/s','PASS','','x']
        self.p2p = [1,1,'p2p','urma','bw','8,9','8,9',4096,'单向',100,'GB/s','PASS','','x']

    def make(self, name, edition, rows=None, plan=None):
        dest = self.root/name
        dest.mkdir(parents=True)
        args = dict(warmup=0, repeat=1)
        if edition:
            args['edition'] = edition
        runner.save(dest/'task.json', dict(host=socket.gethostname(), args=args, cann=self.cann))
        runner.save(dest/'rows.json', rows or [self.h2d])
        if plan is not None:
            runner.save(dest/'plan.json', [args,plan])
        return dest

    def test_manual_tool_conflicts(self):
        left = self.make('commercial','commercial')
        right = self.make('enhanced','enhanced')
        a = insights.load(left/'rows.json')
        self.assertEqual(a['meta']['测试工具'],environment.STANDARD)
        self.assertEqual(a['meta']['DMI 策略'],'商用版')
        with self.assertRaisesRegex(ValueError,'测试工具'):
            list(insights.compare(a,insights.load(right),5))
        with self.assertRaisesRegex(ValueError,'测试工具'):
            acceptance.prepare(None,acceptance.collect([left,right]),'merge',bench)
        cfg = dict(tests=[dict(type='h2d',devices=[8],backend='acl',metric='bw',edition='commercial')])
        ctx,_,_ = acceptance.prepare(cfg,[],'test',bench)
        with self.assertRaisesRegex(ValueError,'测试工具'):
            acceptance.write(ctx,self.root/'wrong',right)
        self.assertFalse((self.root/'wrong').exists())
        with self.assertRaisesRegex(ValueError,'测试工具'):
            acceptance.prepare(cfg,acceptance.collect([right]),'missing',bench)
        cfg['tests'].append(dict(cfg['tests'][0],edition='enhanced'))
        with self.assertRaisesRegex(ValueError,'测试工具'):
            acceptance.prepare(cfg,[],'test',bench)

    def test_compatible_metrics_across_policies(self):
        hccl = [1,1,'hccl','aiv','all_reduce','2P fp32','2P fp32',4096,'时延',10,'us','PASS','','x']
        mixed = [self.p2p, hccl]
        a = self.make('commercial','commercial',mixed)
        b = self.make('enhanced','enhanced',mixed)
        self.assertEqual({r[-1] for r in insights.compare(insights.load(a),insights.load(b),5)}, {'范围内'})
        records = acceptance.collect([a,b])
        self.assertEqual([len(v) for v in acceptance.index(records)[0].values()],[2,2])

    def test_old_command_is_evidence(self):
        old = self.make('v25',None,plan=[['h2d','acl','bw','8','ladder',['/old/bin/ascend-dmi'],['8']]])
        other = self.make('v30',None)
        with patch('environment.capabilities',side_effect=AssertionError):
            self.assertEqual(insights.load(old)['meta']['测试工具'],environment.STANDARD)
            self.assertEqual(insights.load(other)['meta']['测试工具'],environment.UB)
            with self.assertRaisesRegex(ValueError,'测试工具'):
                acceptance.index(acceptance.collect([old,other]))
        (old/'plan.json').unlink()
        (old/'plan.json').symlink_to(other/'task.json')
        with self.assertRaisesRegex(ValueError,'符号链接'):
            acceptance.collect([old])

    def test_project_rejects_wrong_tool(self):
        spec={}
        cfg=dict(tests=[dict(type='h2d',devices=[8],edition='commercial',backend='acl',metric='bw')])
        acceptance.prepare(cfg,[],'test',bench,conditions=spec)
        good = self.make('commercial','commercial')
        bad = self.make('enhanced','enhanced')
        self.assertTrue(projects._compatible(good/'rows.json',spec,self.cann,False)[0]['samples'])
        for explicit in (True,False):
            with self.assertRaisesRegex(ValueError,'测试工具'):
                projects._compatible(bad/'rows.json',spec,self.cann,explicit)

    def test_automatic_web_baseline(self):
        def save(name, edition):
            dest = self.make(name+'/batch-01/task',edition)
            task=dict(status='PASS',type='h2d',devices='8',path='task')
            runner.save(dest.parent/'batch.json', dict(status='PASS',tasks=[task]))
            runner.save(dest.parent.parent/'web.json', {})
            return task, results._read(dest.parent,task)
        save('web-01','enhanced')
        task, data = save('web-03','commercial')
        self.assertIsNone(results._baseline(self.root,self.root/'web-03',task,data))
        save('web-02','commercial')
        self.assertEqual(results._baseline(self.root,self.root/'web-03',task,data)[0].name,'web-02')

    def test_accept_fixed_scene_only(self):
        with patch('runner.snapshot',side_effect=AssertionError):
            for settings in ({},dict(devices='auto')):
                with self.assertRaisesRegex(ValueError,'固定设备'):
                    acceptance.prepare(dict(scenario='health',settings=settings),[],'test',bench)
            cfg = dict(scenario='health',settings=dict(devices=[8],edition='commercial'))
            ctx,todo,_ = acceptance.prepare(cfg,[],'test',bench)
            self.assertEqual([t['type'] for t in todo['tests']],['h2d','d2h','flops'])
            self.assertTrue(all(t['edition']=='commercial' for t in todo['tests']))
            json.dumps(ctx)
