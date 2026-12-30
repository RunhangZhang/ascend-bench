import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import openpyxl
import acceptance
import bench
import report_templates as rt
from test_acceptance import sample, workbook


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        env=patch.dict(os.environ,BENCH_REPORT_TEMPLATES=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        book=openpyxl.Workbook()
        sheet=book.active
        sheet.append(['标题',10,'=B1+1'])
        sheet.merge_cells('A4:B4')
        buf=io.BytesIO()
        book.save(buf)
        self.raw=buf.getvalue()
        self.rule=dict(sheet='Sheet',cell='B2',kind='h2d',metric='latency',unit='ns')
        self.req=dict(op='save',name='项目 A',file=base64.b64encode(self.raw),rules=[self.rule],default=True)
        self.key=('h2d','default','latency','8','8','4096','时延','ns')

    def test_switch(self):
        rt.manage(self.req)
        rt.manage(dict(op='save',name='B',source='项目 A',rules=[dict(self.rule,cell='C3')]))
        self.assertEqual(rt.manage(dict(op='resolve',name=None))[2],'项目 A')
        rt.manage(dict(op='default',name='B'))
        self.assertEqual(rt.manage(dict(op='resolve',name=None))[1][0]['cell'],'C3')
        rt.manage(dict(op='clear'))
        self.assertFalse(rt.manage(dict(op='resolve',name=None))[0])

    def test_collision(self):
        rt.manage(self.req)
        with self.assertRaises(ValueError):
            rt.manage(self.req)
        rt.manage(dict(self.req,replace=True,default=False,rules=[dict(self.rule,cell='A2')]))
        self.assertEqual(rt.manage(dict(op='resolve',name=None))[1][0]['cell'],'A2')

    def test_invalid(self):
        for change in (dict(sheet='none'),dict(cell='XFE1'),dict(cell='B4'),dict(unit=''),dict(extra='x')):
            with self.assertRaises(ValueError):
                rt.manage(dict(self.req,rules=[dict(self.rule,**change)]))
        with self.assertRaises(ValueError):
            rt.manage(dict(self.req,rules=[self.rule,dict(self.rule,cell='b2')]))
        self.assertFalse(rt.manage({})['items'])

    def test_ambiguous(self):
        vals={self.key:100,(*self.key[:5],'8192','时延','ns'):200}
        rules=[self.rule,dict(self.rule,cell='C2',size='4096'),dict(self.rule,cell='D2',unit='us')]
        raw,log=rt.custom(self.raw,rules,vals)
        self.assertEqual([r[-1] for r in log[1:]],['匹配多组，请细化条件','写入','无有效样本'])
        self.assertEqual(openpyxl.load_workbook(io.BytesIO(raw)).active['C2'].value,100)

    def test_protect(self):
        for overwrite in (True,False):
            rules=[dict(self.rule,cell=c+'1') for c in 'ABC']
            raw,_=rt.custom(self.raw,rules,{self.key:90},overwrite)
            self.assertEqual(list(openpyxl.load_workbook(io.BytesIO(raw)).active.values)[0],
                             ('标题',90 if overwrite else 10,'=B1+1'))

    def test_snapshot(self):
        rt.manage(self.req)
        (self.root/'rows.json').write_text(json.dumps([sample(90),sample(110)]))
        ctx,_,_=acceptance.prepare(None,acceptance.collect([self.root]),'merge',bench,library=None)
        rt.manage(dict(op='delete',name='项目 A'))
        self.assertFalse(rt.manage({})['items'])
        out=self.root/'out'
        acceptance.write(ctx,out)
        self.assertEqual(openpyxl.load_workbook(out/'project.xlsx').active['B2'].value,100)

    def test_galaxy(self):
        rt.manage(dict(self.req,rules=None,file=base64.b64encode(workbook())))
        self.assertIsNone(rt.manage(dict(op='show',name='项目 A'))['rules'])

    def test_cli(self):
        rt.manage(self.req)
        (self.root/'rows.json').write_text(json.dumps([sample()]))
        for flag in ([],['--no-template'],['--report-template','项目 A']):
            path=self.root/str(len(flag))
            acceptance.cli(['--history',str(self.root/'rows.json'),'--output',str(path)]+flag,bench)
            self.assertEqual(len(list(path.rglob('project.xlsx'))),int(len(flag)!=1))
