import argparse
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess

import batch
import bench
import suites
import webapp


class SuiteTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.cfg=suites.select(batch.load_config(batch.TEMPLATES/'quick.yaml'),[1,2],'8')
        self.cfg['tests'][0].update(target=120,unit='ns')
        self.cfg['tests'][1].update(target=90,unit='ns')

    def test_roundtrip(self):
        args=argparse.Namespace(devices=None,dry_run=True,developer=False)
        for p in batch.TEMPLATES.glob('*.yaml'):
            cfg=batch.load_config(p)
            clone=suites.read(suites.export(cfg))
            def plan(c):
                return [jobs for _,jobs,_ in batch.prepare(c,args,bench)[1]]
            self.assertEqual(plan(cfg),plan(clone))

    def test_invalid(self):
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(suites.export(self.cfg)))
        book.active['I2']='=1+1'
        out=io.BytesIO()
        book.save(out)
        with self.assertRaises(ValueError):
            suites.read(out.getvalue())
        with self.assertRaises(ValueError):
            suites.validate(dict(type='h2d',metric='latency',unit='GB/s',target=40))
        with self.assertRaises(ValueError):
            suites.select(self.cfg,[0])

    def test_limits(self):
        entries=dict(tasks=[dict(id=1,status='PASS',devices='8')])
        cfg=dict(tests=[dict(target=20,unit='GB/s')])
        stats=[[],[1,'a','p2p','urma','bw','8','8','4KB','单向','GB/s',3,23],
                  [1,'a','p2p','urma','bw','8','8','8KB','单向','GB/s',3,16]]
        self.assertEqual(suites.assess(cfg,entries,stats)[0][0][-3:],[16,80,'未达标'])
        self.assertEqual(suites.assess(cfg,entries,[[]])[0][0][-1],'缺少有效指标')
        entries['tasks'][0]['status']='暂停'
        self.assertEqual(suites.assess(cfg,entries,stats)[0][0][-1],'未完成')

    def test_api(self):
        ui=webapp.Platform(self.root,{'8'})
        data=ui.suite(dict(yaml=(batch.TEMPLATES/'quick.yaml').read_text(),indices=[2],limits=[[90,'ns']],devices='8',export=True))
        cfg=ui.suite(dict(file=data['file']))
        self.assertEqual(cfg['rows'][0]['target'],90)
        self.assertFalse(ui.plan(cfg['yaml'])['issues'])
        self.assertTrue(ui.plan(ui.suite(dict(yaml=cfg['yaml'],indices=[1],devices='9'))['yaml'])['issues'])

    def test_run_and_rebuild(self):
        p=self.root/'plan.xlsx'
        raw=suites.export(self.cfg)
        p.write_bytes(raw)
        def invoke(cmd,**kw):
            kw['stdout'].write('{"Latency":[{"latency":"100 ns"}]}')
            return subprocess.CompletedProcess(cmd,0)
        with patch('runner.snapshot',return_value='| 8 | Ascend | OK |\nNo running processes found in NPU 8'),patch('shutil.which',return_value='tool'),patch('subprocess.run',invoke):
            batch.cli(['run',str(p),'--yes','--output',str(self.root)],bench)
        root=next(self.root.glob('batch-*'))
        batch.cli(['batch-report',str(root)],bench)
        self.assertEqual(batch.insights.read(root/'batch.json')['acceptance'],['达标','未达标'])
        self.assertEqual(suites.read((root/'batch.xlsx').read_bytes()),self.cfg)
        self.assertEqual(p.read_bytes(),raw)
