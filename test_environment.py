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
import diagnostics
import environment
import runner
import webapp


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.bin=self.root/'toolbox/26.3.0/Ascend-DMI/bin'
        self.bin.mkdir(parents=True)
        self.standard=self.binary(self.bin/'ascend-dmi')
        self.ext=self.bin/'ascend-dmi-ub'
        for context in (patch.object(environment,'ASCEND',self.root),
                        patch.dict(os.environ,{'PATH':str(self.root)},clear=True)):
            context.start()
            self.addCleanup(context.stop)

    def binary(self,path):
        path.write_text('#!/bin/sh\nexit 0\n')
        path.chmod(0o755)
        return path

    def test_layout(self):
        cann=self.root/'cann'
        cann.mkdir()
        (self.root/'ascend-toolkit/latest').mkdir(parents=True)
        self.assertEqual(diagnostics.discover()[0],cann)
        self.assertEqual(environment.dmi_path(),self.standard)
        self.assertEqual(environment.command('urma'),str(self.standard))
        os.environ['BENCH_CANN_HOME']=str(self.root/'alternate')
        self.assertEqual(diagnostics.discover()[0],self.root/'alternate')
        os.environ['BENCH_DMI_DIR']=str(self.root)
        self.assertEqual(environment.dmi_path(),self.root/'ascend-dmi')

    def test_sibling_only(self):
        other=self.binary(self.root/'ascend-dmi-ub')
        self.assertIn(str(self.ext),environment.developer_issue())
        self.ext.symlink_to(other)
        self.assertTrue(environment.developer_issue())
        self.ext.unlink()
        self.ext.symlink_to(self.standard)
        self.assertTrue(environment.developer_issue())
        self.ext.unlink()
        self.binary(self.ext)
        self.assertEqual(environment.developer_issue(),'')
        self.ext.chmod(0o600)
        self.assertTrue(environment.developer_issue())

    def test_modes(self):
        a=bench.parser_for_tests().parse_args(['all'])
        self.assertFalse(any(j[1]=='ubmem' for j in bench.plan(a)))
        a.backend='ubmem'
        with self.assertRaisesRegex(ValueError,'开发者模式'):
            bench.plan(a)
        a.developer=True
        with self.assertRaisesRegex(ValueError,'ascend-dmi-ub'):
            bench.plan(a)
        self.binary(self.ext)
        a.backend='all'
        jobs=bench.plan(a)
        self.assertEqual(len(jobs),638)
        self.assertEqual({j[5][0] for j in jobs if j[1]=='ubmem'},{str(self.ext)})

    def test_yaml_and_web_gate(self):
        self.binary(self.ext)
        f=batch.TEMPLATES/'developer/ubmem.yaml'
        text=f.read_text()
        api=webapp.Platform(self.root,{'0'})
        self.assertNotIn('ubmem',api.templates)
        with self.assertRaisesRegex(ValueError,'开发者模式'):
            api.plan(text)
        with self.assertRaisesRegex(ValueError,'开发者模式'):
            batch.cli(['run',str(f),'--dry-run'],bench)
        dev=webapp.Platform(self.root,{'0'},developer=True)
        self.assertIn('ubmem',dev.templates)
        self.assertIn(str(self.ext),dev.plan(text)['commands'])
        self.ext.unlink()
        with self.assertRaisesRegex(ValueError,'ascend-dmi-ub'):
            dev.plan(text)

    def test_diagnostic_views(self):
        for dev in (False,True):
            app=webapp.Platform(self.root,{'0'},developer=dev)
            result=app.doctor({'target':'h2d','developer':not dev})
            checks={name:level for level,name,_ in result['checks']}
            self.assertEqual(checks.get('ascend-dmi-ub'),'FAIL' if dev else None)
            self.assertEqual(checks['ascend-dmi'],'PASS')
            self.assertTrue((self.root/result['path']).is_file())
            self.assertTrue((self.root/result['path']).with_suffix('.json').is_file())
            with self.assertRaises(ValueError):
                app.doctor({'target':'bad'})

    def test_menu(self):
        opts=bench.parser_for_tests().parse_args([])
        with patch('builtins.input',side_effect=['7','h2d','q']),patch('diagnostics.cli') as cli,contextlib.redirect_stdout(io.StringIO()),self.assertRaises(SystemExit):
            bench.menu(opts)
        cli.assert_called_once_with(['doctor','--target','h2d'])

    def test_resume_does_not_elevate(self):
        a=bench.parser_for_tests().parse_args(['resume',str(self.root)])
        (self.root/'task.json').write_text(json.dumps({'host':runner.socket.gethostname(),'args':{'developer':True}}))
        with self.assertRaisesRegex(ValueError,'重新显式'):
            runner.run(a,bench.plan,bench.parse,bench.report)
