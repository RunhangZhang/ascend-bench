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
        self.assertEqual(environment.command('p2p','urma'),str(self.standard))
        os.environ['BENCH_CANN_HOME']=str(self.root/'alternate')
        self.assertEqual(diagnostics.discover()[0],self.root/'alternate')
        os.environ['BENCH_DMI_DIR']=str(self.root)
        self.assertEqual(environment.dmi_path(),self.root/'ascend-dmi')

    def test_no_substitution(self):
        self.assertIn('ascend-dmi-ub',environment.issue(environment.UB))
        self.assertFalse(environment.issue(environment.STANDARD))
        self.ext.symlink_to(self.standard)
        self.assertIn('独立',environment.issue(environment.UB))
        self.ext.unlink()
        self.binary(self.ext)
        self.assertEqual(environment.issue(environment.UB),'')
        self.ext.chmod(0o600)
        self.assertTrue(environment.issue(environment.UB))

    def test_ub_only(self):
        self.standard.unlink()
        self.binary(self.ext)
        self.assertEqual(environment.dmi_path(True),self.ext)
        self.assertFalse(environment.issue(environment.UB))
        self.assertTrue(environment.issue(environment.STANDARD))
        a=bench.parser_for_tests().parse_args('h2d --backend acl --devices 2,3'.split())
        self.assertEqual(bench.plan(a)[0][5][0],str(self.ext))

    def test_routes(self):
        self.binary(self.ext)
        a=bench.parser_for_tests().parse_args(['all'])
        jobs=bench.plan(a)
        self.assertEqual(len(jobs),211)
        self.assertEqual({j[:3] for j in jobs},set(bench.TESTS))
        for k,b,m,g,z,cmd,ids in jobs:
            tool=self.standard if (k,b)==('p2p','urma') else self.ext
            self.assertEqual(cmd[0],str(tool))
            if '-d' in cmd:
                self.assertEqual(cmd[cmd.index('-d')+1],','.join(ids))

    def test_templates_always_visible(self):
        f=batch.TEMPLATES/'ubmem.yaml'
        text=f.read_text()
        api=webapp.Platform(self.root,{'0'})
        self.assertEqual(api.templates['ubmem'],text)
        self.assertEqual(batch.load_config(f),batch.load_config(f.parent/'developer'/f.name))
        cfg=batch.load_config(f)
        cfg['settings']['edition']='enhanced'
        preview=api.plan(batch.dump_config(cfg))
        self.assertIn('ascend-dmi-ub',preview['commands'])
        self.assertTrue(preview['toolIssues'])
        self.binary(self.ext)
        self.assertIn(str(self.ext),api.plan(text)['commands'])
        with contextlib.redirect_stdout(io.StringIO()):
            batch.cli(['run',str(f),'--dry-run'],bench)

    def test_missing_tool_stops_before_execution(self):
        a=bench.parser_for_tests().parse_args('h2d --edition enhanced --backend acl --devices 0 --yes'.split())
        with patch('runner.snapshot',side_effect=AssertionError),self.assertRaisesRegex(ValueError,'ascend-dmi-ub'):
            runner.run(a,bench.plan,bench.parse,bench.report)

    def test_diagnostic_views(self):
        for target in ['h2d','d2h','flops','p2p']:
            app=webapp.Platform(self.root,{'0'})
            result=app.doctor({'target':target})
            checks={name:level for level,name,_ in result['checks']}
            self.assertNotIn('ascend-dmi-ub',checks)
            self.assertEqual(checks['ascend-dmi'],'PASS')
            self.assertEqual(result['capabilities']['UBMEM'],'商用版不支持')
            self.assertTrue((self.root/result['path']).is_file())
            self.assertTrue((self.root/result['path']).with_suffix('.json').is_file())
        with self.assertRaises(ValueError):
            app.doctor({'target':'bad'})

    def test_menu(self):
        opts=bench.parser_for_tests().parse_args([])
        with patch('builtins.input',side_effect=['7','h2d','q']),patch('diagnostics.cli') as cli,contextlib.redirect_stdout(io.StringIO()),self.assertRaises(SystemExit):
            bench.menu(opts)
        cli.assert_called_once_with(['doctor','--target','h2d'])

    def test_resume_checks_actual_binary_not_obsolete_flag(self):
        opts=bench.parser_for_tests().parse_args(['h2d','--backend','acl','--devices','0'])
        args=vars(opts)
        args['developer']=True
        (self.root/'task.json').write_text(json.dumps({'host':runner.socket.gethostname(),'args':args,'scheduler':2}))
        stale=bench.plan(opts)
        stale[0][5][0]='ascend-dmi'
        (self.root/'plan.json').write_text(json.dumps([args,stale]))
        a=bench.parser_for_tests().parse_args(['resume',str(self.root)])
        with self.assertRaisesRegex(ValueError,'计划变化'):
            runner.run(a,bench.plan,bench.parse,bench.report)
