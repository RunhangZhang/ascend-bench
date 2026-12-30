import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import acceptance
import batch
import bench
import dispatch
import insights
import runner
import suites


class DispatchTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.args=bench.parser_for_tests().parse_args(
            'h2d --metric latency --size 4KB --devices 0,1 --execution parallel --yes'.split())
        self.args.output=str(self.root/'out')
        self.config=dict(name='pair',tests=[dict(type='h2d',devices=[0,1],metric='latency',size='4KB',
                                                 execution='parallel',concurrency=2)])
        self.free=''.join(f'| {i} | Ascend | OK |\nNo running processes found in NPU {i}\n' for i in range(2))
        for name,script in [('npu-smi',f"printf '{self.free}'"),('ascend-dmi-ub',"""
sleep 0.1
if [ -f "$BENCH_DMI_DIR/fail" ] && [ "$5" = 1 ]; then exit 2; fi
echo '{"Latency":[{"latency":"125 ns"}]}'
""")]:
            f=self.root/name
            f.write_text('#!/bin/sh\n'+script)
            f.chmod(0o700)
        env=patch.dict(os.environ,BENCH_DMI_DIR=str(self.root),PATH=str(self.root)+':'+os.environ['PATH'])
        env.start()
        self.addCleanup(env.stop)

    def launch(self,args=None):
        runner.run(args or self.args,bench.plan,bench.parse,bench.report)
        return next((self.root/'out').iterdir())

    def test_overlap(self):
        self.args.warmup=1
        self.args.repeat=2
        out=self.launch()
        data=insights.load(out)
        self.assertEqual(len(list(out.glob('*.log'))),6)
        self.assertEqual(len(data['rows']),4)
        self.assertTrue(all(r[5]=='parallel:0+1' for r in data['rows']))
        table=dispatch.summary(data['rows'],data['times'])
        self.assertEqual(len(table),3)
        self.assertGreater(table[1][-1],0)
        self.assertIsNone(table[1][-2])
        self.assertIn('并发统计',(out/'report.html').read_text())

    def test_retry(self):
        fail=self.root/'fail'
        fail.touch()
        with self.assertRaises(SystemExit):
            self.launch()
        out=next((self.root/'out').iterdir())
        self.assertEqual([r[11] for r in insights.load(out)['rows']],['FAIL','FAIL'])
        fail.unlink()
        self.launch(bench.parser_for_tests().parse_args(['retry',str(out),'--yes']))
        self.assertEqual([r[11] for r in insights.load(out)['rows']],['PASS','PASS'])

    def test_misattributed_latency_invalidates_parallel_group(self):
        # Both subprocesses return card 0 with a successful exit status.
        tool=self.root/'ascend-dmi-ub'
        tool.write_text("""#!/bin/sh
sleep 0.1
echo '{"Latency":[{"device_id":0,"type":"H2D","latency":"125 ns"}]}'
""")
        with self.assertRaises(SystemExit) as error:
            self.launch()
        self.assertEqual(error.exception.code,1)
        out=next((self.root/'out').iterdir())
        rows=insights.load(out)['rows']
        self.assertEqual([r[11] for r in rows],['FAIL','FAIL'])
        self.assertIn('时延设备不一致',rows[1][12])
        self.assertEqual(len(dispatch.summary(rows)),1)
        self.assertFalse(acceptance.collect([out])[0]['samples'])

    def test_busy(self):
        with patch('runner.snapshot',return_value=self.free.split('| 1')[0]):
            with self.assertRaises(SystemExit) as error:
                self.launch()
            self.assertEqual(error.exception.code,2)
            self.assertFalse(list(self.root.rglob('*.log')))

    def test_serial_gap(self):
        self.args.execution='serial'
        out=self.launch()
        history=acceptance.collect([out])
        _,todo,_=acceptance.prepare(self.config,history,'missing',bench)
        self.assertEqual(todo['tests'][0]['devices'],[0,1])
        self.args.execution='parallel'
        self.args.output=str(self.root/'new')
        self.launch()
        new=next((self.root/'new').iterdir())
        both=history+acceptance.collect([new])
        self.assertEqual(len(acceptance.index(both)[0]),4)
        self.assertIsNone(acceptance.prepare(self.config,both,'missing',bench)[1])
        self.assertTrue(all(r[-2] is None for r in insights.compare(insights.load(out),insights.load(new),5)))

    def test_matrix(self):
        a=bench.parser_for_tests().parse_args('matrix --devices 0,1,2,3 --size 4KB --metric latency'.split())
        jobs=runner.build_jobs(a,bench.plan)
        groups=dispatch.waves(a,jobs)
        self.assertEqual(len(groups),12)
        self.assertEqual({j[1] for j in jobs},{'urma','ubmem'})
        for wave in groups:
            self.assertEqual(len({d for i in wave for d in jobs[i][6]}),4)

    def test_limits(self):
        a=self.args
        a.devices='0,1,2,3'
        a.size='512,1024'
        a.concurrency=2
        jobs=bench.plan(a)
        self.assertEqual(dispatch.waves(a,jobs),[[0,2],[4,6],[1,3],[5,7]])
        a.execution='native'
        self.assertEqual([j[3] for j in bench.plan(a)],['0,1,2,3']*2)
        a.execution='auto'
        self.assertEqual([j[3] for j in bench.plan(a)],['0,1','0,1','2,3','2,3'])

    def test_aggregate(self):
        rows=[]
        for i in range(2):
            for g,v in [(str(i),60),('parallel:0+1',40+10*i)]:
                rows.append([i,1,'d2h','acl','bw',g,str(i),4096,'带宽',v,'GB/s','PASS','','log'])
        table=dispatch.summary(rows)
        self.assertEqual(table[1][-2],90)
        self.assertEqual(len(dispatch.summary(rows[:-1])),1)
        stats=insights.aggregate(dict(rows=rows))[0]
        self.assertEqual(dispatch.retention({k:v[0] for k,v in stats.items()})[1][-3:],[90,120,75])

    def test_partial_missing(self):
        cfg=dict(tests=[dict(self.config['tests'][0],devices=[0,1,2,3])])
        a=self.args
        a.devices='0,1,2,3'
        a.concurrency=2
        jobs=bench.plan(a)
        records=[dict(host='未知',peer='',samples=[
            (list(next(acceptance.points(jobs[0],'parallel:0+1'))),[125]),
            (list(next(acceptance.points(jobs[1],'parallel:0+1'))),[125])])]
        _,todo,_=acceptance.prepare(cfg,records,'missing',bench)
        self.assertEqual([t['devices'] for t in todo['tests']],['2,3'])

    def test_native(self):
        jobs=[('h2d','ubmem','bw','0,1',4096,[],['0','1'])]
        self.args.execution='native'
        self.assertEqual(dispatch.waves(self.args,jobs),[[0]])

    def test_config(self):
        restored=suites.read(suites.export(self.config))
        self.assertEqual(suites.values(restored['tests'][0]),suites.values(self.config['tests'][0]))
        for bad in (True,0,257):
            with self.assertRaises(ValueError):
                batch.option('concurrency',bad)
