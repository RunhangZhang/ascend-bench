import unittest, tempfile, json, subprocess, contextlib, io
from types import SimpleNamespace as NS
from unittest.mock import patch
from pathlib import Path
import hccl,bench,runner,insights

def args(ranks=32):
    return NS(ranks=ranks,hosts='192.0.2.1,192.0.2.2' if ranks==32 else '',nic='enp',op='all',mode='all',hccl_dir='/test',mpi_home='/mpi',size='1KB:2KB',backend='all',metric='all',pair='2,3',devices=None,cards=16)

LOG='1024 | 10.00 | 0.1 | success\n2048 | 12.00 | 0.16 | success\n'
def cards(n=16):
    return '\n'.join(f'| {i} | Ascend950PR | OK |\nNo running processes found in NPU {i}' for i in range(n))

class TestHCCL(unittest.TestCase):
    def test_commands(self):
        for r in (16,32):
            jobs=hccl.plan(args(r))
            self.assertEqual(len(jobs),44)
            for j in jobs:
                self.assertEqual('-envall' in j[5],r==32)
                self.assertEqual('-r' in j[5],j[2] in ('broadcast','reduce','scatter'))
                self.assertEqual(j[5][j[5].index('-n')+1],str(r))
    def test_false_pass(self):
        j=hccl.plan(args())[0]
        for bad in ['','retcode: 19\n'+LOG,LOG+LOG,LOG.splitlines()[0],LOG.replace('success','fail')]:
            with self.assertRaises(ValueError): hccl.parse(j,bad)
        self.assertEqual(len(hccl.parse(j,LOG)),4)
    def test_invalid(self):
        for field,value in [('hosts','192.0.2.1'),('mode','ccu_ms'),('size','1KB:3KB'),('op','typo')]:
            a=args();setattr(a,field,value)
            with self.assertRaises(ValueError): hccl.plan(a)
    def test_guard(self):
        a=args()
        j=hccl.plan(a)[0]
        def probe(host):
            ip=host or '192.0.2.1'
            return lambda _: (ip,'1: enp1 inet '+ip+'/24','xx',cards(15 if host else 16))
        with patch('hccl.probe',probe):
            self.assertEqual(hccl.check(a,j,runner.idle),{'192.0.2.2/15'})
        with patch('hccl.probe',lambda h:lambda b:(h,'1: enp1 inet '+(h or '192.0.2.1')+'/24',h,cards())):
            with self.assertRaises(ValueError): hccl.check(a,j,runner.idle)
    def test_full_flow(self):
        def fake(cmd,**kw):
            self.assertEqual((kw['cwd']/'hostfile').read_text(),'192.0.2.1:16\n192.0.2.2:16\n')
            kw['stdout'].write(LOG)
            return NS(returncode=0)
        with tempfile.TemporaryDirectory() as d,patch('sys.argv',['bench','hccl','--ranks','32','--hosts','192.0.2.1,192.0.2.2','--mode','ccu','--size','1KB:2KB','--yes','--output',d]),patch('runner.snapshot',return_value=cards()),patch('hccl.check',return_value=set()),patch('shutil.which',return_value='mock'),patch.object(subprocess,'run',fake):
            bench.main()
            out=next(Path(d).iterdir())
            x=insights.load(out);y=insights.load(out)
            for row in y['rows']:row[9]*=1.1
            self.assertEqual({r[6]:r[-1] for r in insights.compare(x,y,5)},{'时延':'劣化','算法带宽':'提升'})
