import io
import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

import bench
import hccl
import hccl_report
import runner


class Reports(unittest.TestCase):
    def test_factors(self):
        for op,value in [('all_reduce',14),('all_gather',7),('reduce_scatter',7),
                         ('alltoall',7),('reduce',8),('broadcast',8),('scatter',None),
                         ('alltoallv',None),('reduce_scatterv',None)]:
            self.assertEqual(hccl_report.busbw(op,8,8),value)

    @staticmethod
    def samples(a=10,c=20):
        rows = []
        for mode, value in [('aiv',a),('ccu_sched',c)]:
            for i in range(1,4):
                for metric,v,unit in [('时延',value,'us'),('算法带宽',8,'GB/s')]:
                    rows.append([i,i,'hccl',mode,'all_reduce','4P fp32','4P fp32',4096,metric,v,unit,'PASS','','a.log'])
        return rows

    def test_recommend(self):
        for a,c,winner in [(10,20,'AIV'),(20,10,'CCU'),(99,100,'差异较小')]:
            result = hccl_report.tables(self.samples(a,c))
            self.assertEqual(result['HCCL性能'][1][-1],12)
            self.assertEqual(result['AIV与CCU对比'][1][-1],winner)

    def test_mismatch(self):
        data = self.samples()
        def advice(samples):
            return hccl_report.tables(samples)['AIV与CCU对比'][1][-1]
        self.assertEqual(advice(data[:6]),'缺少对照')
        self.assertEqual(advice(data[:2]+data[6:8]),'样本不足')
        self.assertEqual(advice(data[:-2]),'轮次不匹配')
        data[-1][11]='FAIL'
        self.assertEqual(advice(data),'含失败')

    def test_render(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            bench.report(folder,self.samples())
            self.assertTrue((folder/'HCCL性能.csv').is_file())
            self.assertIn('AIV与CCU对比',(folder/'report.html').read_text())


class SmallGroup(unittest.TestCase):
    def options(self, *more):
        return bench.parser_for_tests().parse_args(['hccl','--ranks','2','--devices','8,9',
                                                     '--size','4KB',*more])

    def test_plan(self):
        for n in [2,4,8]:
            ids=','.join(str(i) for i in range(8,8+n))
            a=self.options('--ranks',str(n),'--devices',ids,'--dtype','fp16,bf16,fp32','--mode','aiv,ccu')
            jobs=hccl.plan(a)
            self.assertEqual(len(jobs),6)
            self.assertEqual({j[5][j[5].index('-d')+1] for j in jobs},{'fp16','fp32','bfp16'})
            for job in jobs:
                cmd=job[5]
                self.assertEqual(cmd[cmd.index('-p')+1],str(n))
                self.assertEqual(cmd[cmd.index('-n')+1],str(n))
                self.assertEqual(job[6],ids.split(','))

    def test_invalid(self):
        for flag,v in [('--devices','8,8'),('--devices','9,8'),('--devices','8,16'),
                       ('--devices','8'),('--devices','auto'),('--devices',''),('--iters','0'),
                       ('--warmup-iters','-1'),('--dtype','invalid'),('--ranks','32')]:
            with self.assertRaises(ValueError):
                hccl.plan(self.options(flag,v))

    def test_header(self):
        job=hccl.plan(self.options('--iters','10','--warmup-iters','3'))[0]
        text='iters is 10, warmup_iters is 3\n4096 | 3.40 | 1.20 | success\n'
        self.assertEqual(len(hccl.parse(job,text)),2)
        for bad in [text.replace('10','12'),text.replace('is 3','is 4'),text.splitlines()[1]]:
            with self.assertRaises(ValueError):
                hccl.parse(job,bad)

    def test_mask(self):
        a=self.options()
        for env in [{'HCCL_TEST_USE_DEVS':'0,1'},{'ASCEND_RT_VISIBLE_DEVICES':'8'}]:
            with patch.dict('os.environ',env,clear=True),self.assertRaises(ValueError):
                hccl.validate_mask(a)

    def test_launch(self):
        a=self.options('--iters','3')
        cmd=hccl.plan(a)[0][5]
        with tempfile.TemporaryDirectory() as d,patch.dict('os.environ',{'PATH':'/bin'},clear=True),patch('subprocess.run') as run:
            hccl.execute(a,Path(d),cmd,io.StringIO(),io.StringIO())
            self.assertEqual((Path(d)/'hostfile').read_text(),'127.0.0.1:2\n')
            self.assertEqual(run.call_args.kwargs['env']['ASCEND_RT_VISIBLE_DEVICES'],'8,9')
            cmd[cmd.index('-p')+1]='16'
            with self.assertRaises(ValueError):
                hccl.execute(a,Path(d),cmd,None,None)
            self.assertEqual(run.call_count,1)

    def test_busy(self):
        a=self.options()
        job=hccl.plan(a)[0]
        def check(cards):
            info=('boot','1: enp23s0u2u4c2 inet 127.0.0.1/8','digest',cards)
            with patch('hccl.probe',return_value=lambda _:info),patch.dict('os.environ',clear=True):
                return hccl.check(a,job,runner.idle)
        free='| 8 | Ascend | OK |\nNo running processes found in NPU 8\n'
        self.assertEqual(check(free),{'127.0.0.1/9'})
        self.assertEqual(check(free+free.replace('8','9')+'| 0 | 555 | vllm |'),set())
