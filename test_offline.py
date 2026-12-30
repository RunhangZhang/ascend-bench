import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
import bench
from types import SimpleNamespace as NS

class Tests(unittest.TestCase):
    def test_matrix(self):
        a=NS(kind='all',backend='all',metric='all',size='all',precision='all',devices=None,pair='2,3',cards=16)
        jobs=bench.plan(a)
        self.assertEqual(len(jobs),211)
        self.assertEqual(len([j for j in jobs if j[:3]==('p2p','ubmem','bw')]),9)
        self.assertEqual(len([j for j in jobs if j[:3]==('p2p','urma','bw')]),11)
        self.assertEqual(len([j for j in jobs if j[:3]==('h2d','acl','bw')]),1)
        self.assertEqual(len(set(j[3] for j in jobs if j[:3]==('h2d','acl','bw'))),1)
        for j in jobs:
            if j[0] in ['h2d','d2h'] and j[1]=='acl': self.assertEqual(j[3],','.join(j[6]))
            if '-d' in j[5]: self.assertNotIn('all',j[5])
        for k,b,m,g,z,c,*_ in jobs:
            if k in ['h2d','d2h'] and m=='latency':
                self.assertEqual(g,','.join(map(str,range(16))))
                self.assertNotIn('--ms',c)
    def test_parse(self):
        cases=[
            (('h2d','default','latency','1',512,[]),'{"Latency":[{"device_id":"1","latency":"1.8 us","size":"512 Bytes"}]}',1800),
            (('d2h','default','latency','0',512,[]),'{"Latency":[{"latency":"132 ns"}]}',132),
            (('p2p','urma','bw','2,3',1024,[]),'{"bandwidths":[{"type":"Unidirectional Peer","results":[{"bandwidth":"1 GB/s"}]},{"type":"Bidirectional Peer","results":[{"bandwidth":"2 GB/s"}]}]}',1),
            (('h2d','ubmem','bw','0',512,[]),'0 512 5 28.15',28.15),
            (('d2h','acl','bw','2','ladder',[]),'Device 2: Ascend\n512 5 32.0 90',32),
            (('flops','compute','flops','1','fp16',[]),'{"computing_power":{"tflops_fp16":486.5,"tflops_bf16":400}}',486.5)]
        for job,out,want in cases:
            self.assertAlmostEqual(bench.parse(job,out)[0][3],want)

    def test_transfer_identity(self):
        sample='{"Latency":[{"device_id":"8","type":"Host to Device Test","size":"4096 Bytes","latency":"100 ns"}]}'
        self.assertEqual(bench.parse(('h2d','default','latency','8',4096),sample)[0][3],100)
        for kind,card in [('h2d','9'),('d2h','8')]:
            with self.assertRaises(ValueError):
                bench.parse((kind,'default','latency',card,4096),sample)

    def test_transfer_bandwidth(self):
        job=('d2h','acl','bw','8','ladder')
        sample='Device 8: Ascend\n4096 5 1.0 90\n'
        with self.assertRaises(ValueError):
            bench.parse(job,'Host to Device Test\n'+sample)
        with self.assertRaises(ValueError):
            bench.parse(job,sample+sample)
        with self.assertRaises(ValueError):
            bench.parse(('h2d','ubmem','bw','8',4096),'8 512 1 23.0')

    def test_flow(self):
        import subprocess
        def fake(cmd,**kw):
            if cmd[0]=='npu-smi': return NS(returncode=0,stdout='| 10 | NPU | OK |\n| 11 | NPU | OK |\nNo running processes found in NPU 10\nNo running processes found in NPU 11',stderr='')
            kw['stdout'].write('{"Latency":[{"latency":"125 ns"}]}')
            return NS(returncode=0)
        with tempfile.TemporaryDirectory() as d,patch('sys.argv',['bench','--yes','--execution','serial','--output',d]),patch('builtins.input',side_effect=['3','2','11,12','1-2']),patch('shutil.which',return_value='mock'),patch.object(subprocess,'run',fake):
            bench.main()
            out=next(Path(d).iterdir())
            self.assertEqual(len(json.loads((out/'rows.json').read_text())),4)
            if (out/'benchmark.xlsx').exists():
                import openpyxl
                self.assertEqual(openpyxl.load_workbook(out/'benchmark.xlsx')['明细']['J5'].value,125)
if __name__=='__main__': unittest.main()
