"""No device access: simulate a shared machine while planning, waiting and confirming."""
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
import hardware
import runner
import selection
import suites
import webapp


def devices(*ids):
    return '\n'.join(f'| {i} | Ascend | OK |\nNo running processes found in NPU {i}' for i in ids)


class Selection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.ui = webapp.Platform(self.root, {'8','9','10','11'})
        self.free = devices(1, 8, 9, 10, 11)
        self.args = argparse.Namespace(devices=None, dry_run=True)
        for p in (patch('subprocess.Popen', side_effect=AssertionError('unexpected subprocess')),
                  patch.dict(os.environ, BENCH_DMI_DIR=str(self.root), BENCH_PROFILES=str(self.root))):
            p.start()
            self.addCleanup(p.stop)

    def single(self, text):
        args = bench.parser_for_tests().parse_args(text.split())
        selection.bind(args, selection.Picker(preview=True))
        return args.pair if args.kind == 'p2p' else args.devices

    def test_three_interfaces_use_same_minimum_and_count(self):
        with patch('runner.snapshot', return_value=self.free):
            for kind, ids in [('h2d','8'), ('flops','8'), ('p2p','8,9'), ('matrix','8,9')]:
                field = 'pair' if kind == 'p2p' else 'devices'
                task = {'type':kind, field:'auto', 'pool':[8,9,10,11]}
                cfg = dict(tests=[task])
                self.assertEqual(self.single(f'{kind} --{field} auto --pool 8,9,10,11'), ids)
                self.assertEqual(batch.prepare(cfg,self.args,bench)[1][0][2]['devices'], ids)
                self.assertEqual(self.ui.plan(json.dumps(cfg))['devices'], ids.split(','))
            self.assertEqual(self.single('h2d --devices auto --count 3 --pool 10,9,8,11'), '8,9,10')
            self.assertEqual(self.ui.pick(dict(count=3))['devices'], ['8','9','10'])

    def test_group_preference_and_explicit_fallback(self):
        profile = dict(hardware.EXAMPLE, groups='8,10;9,11')
        hardware.store_profile(profile, False)
        hardware.preferred(profile['name'])
        with patch('runner.snapshot', return_value=self.free):
            self.assertEqual(self.single('matrix --devices auto --strategy topology'), '8,10')
            self.assertEqual(self.ui.pick(dict(count=2,strategy='topology'))['devices'], ['8','10'])
            self.assertFalse(self.ui.pick(dict(count=3,strategy='topology'))['same_group'])
            cfg=dict(scenario='basic',profile=dict(profile,groups='8,11;9,10'),
                     settings=dict(devices='auto',strategy='topology',count=2))
            self.assertEqual(self.ui.plan(json.dumps(cfg))['devices'], ['8','11'])

    def test_wait_for_first_snapshot_and_freeze_group(self):
        cfg=dict(settings=dict(devices='auto',count=2,pool=[8,9],wait=30),
                 tests=[dict(type=k,metric='bw',backend='acl') for k in ('h2d','d2h')])
        with patch('runner.snapshot', side_effect=[devices(1), devices(8), self.free]) as probe, \
                patch('selection.time.sleep') as sleep:
            frozen=batch.normalize(cfg,argparse.Namespace(dry_run=False))
            self.assertEqual([t['devices'] for t in frozen['tests']],[['8','9'],['8','9']])
            self.assertEqual(probe.call_count,3)
            self.assertEqual(sleep.call_count,2)
            self.assertEqual(cfg['settings']['devices'],'auto')
            batch.prepare(frozen,self.args,bench)

    def test_timeout_and_preview_do_not_launch(self):
        with patch('runner.snapshot', return_value=devices(1)),patch('selection.time.sleep') as sleep:
            with patch('time.monotonic',side_effect=[0,0,5]),self.assertRaisesRegex(ValueError,'空闲卡不足'):
                selection.Picker().pick(dict(wait=5,pool=[8,9]),2)
            sleep.assert_called_once_with(5)
            with self.assertRaisesRegex(ValueError,'空闲卡不足'):
                self.ui.prepare('scenario: health\nsettings: {wait: 100}')
            self.assertFalse(self.ui.previews)
            self.assertEqual(sleep.call_count,1)

    def test_invalid_scope_or_ambiguous_request(self):
        with patch('runner.snapshot', return_value=self.free):
            for opts in (dict(count=0),dict(count=True),dict(count=2,pool=['8']),
                         dict(count=1,pool=[]),dict(count=1,pool=[8,8]),
                         dict(count=1,pool=[1,8]),dict(count=1,strategy='random')):
                with self.subTest(opts=opts),self.assertRaises(ValueError):
                    self.ui.pick(opts)
            for text in ('p2p --pair auto --count 3','matrix --devices auto --count 1',
                         'h2d --devices 8 --pool 8,9','h2d --devices auto --pool 16',
                         'hccl --devices auto','all --devices auto'):
                with self.subTest(text=text),self.assertRaises(ValueError):
                    self.single(text)

    def test_plan_is_frozen_if_device_becomes_busy(self):
        with patch('runner.snapshot',side_effect=[self.free,devices(9,10,11)]) as probe:
            plan=self.ui.prepare('scenario: health\nsettings: {devices: auto, count: 2}')
            self.assertEqual(plan['devices'],['8','9'])
            self.assertNotIn('devices: auto',plan['yaml'])
            with self.assertRaisesRegex(ValueError,'占用'):
                self.ui.start(dict(ticket=plan['ticket'],confirm=True))
            self.assertEqual(probe.call_count,2)
        self.assertFalse(self.ui.previews)

    def test_web_checks_missing_tools_server_side(self):
        with patch('runner.snapshot',return_value=self.free):
            plan=self.ui.prepare('scenario: health\nsettings: {devices: [8], edition: commercial}')
            with self.assertRaisesRegex(ValueError,'ascend-dmi'):
                self.ui.start(dict(ticket=plan['ticket'],confirm=True))

    def test_auto_replacement_never_silently_escapes_pool(self):
        cfg=dict(settings=dict(devices='auto',pool=[8,9],count=2),tests=[dict(type='h2d')])
        with self.assertRaises(ValueError):
            batch.normalize(cfg,argparse.Namespace(devices='10,11',dry_run=True))

    def test_workbook_preserves_new_fields_and_reads_legacy_columns(self):
        import openpyxl
        task=dict(type='h2d',metric='bw',backend='acl',devices='auto',count=2,pool='8,9',
                  strategy='first',edition='commercial')
        raw=suites.export(dict(name='test',tests=[task]))
        self.assertEqual(suites.read(raw)['tests'],[task])
        for removed in (1,5,7):
            book=openpyxl.load_workbook(io.BytesIO(raw))
            book.active.delete_cols(len(suites.KEYS)-removed+1,removed)
            out=io.BytesIO()
            book.save(out)
            old=suites.read(out.getvalue())
            self.assertEqual(old['name'],'test')
            self.assertEqual(old['tests'][0]['devices'],'auto')

    def test_commercial_menu_and_plan(self):
        output=io.StringIO()
        with patch('sys.argv',['bench','--edition','commercial','--dry-run']), \
                patch('builtins.input',side_effect=['13','','1','8,9','q']), \
                contextlib.redirect_stdout(output),self.assertRaises(SystemExit):
            bench.main()
        text=output.getvalue()
        self.assertIn('快速健康检查',text)
        self.assertIn('--bw -t h2d -d 9',text)
        self.assertNotIn('ascend-dmi-ub --bw',text)

    def test_preflight_checks_all_scene_dependencies_before_running(self):
        binary = self.root/'ascend-dmi-ub'
        binary.write_text('#!/bin/sh\nexit 1\n')
        binary.chmod(0o700)
        with patch('runner.run',side_effect=AssertionError),contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(ValueError,'ascend-dmi'):
            batch.cli(['scene','basic','--devices','8,9','--yes','--output',str(self.root)],bench)
        self.assertFalse(list(self.root.glob('batch-*')))

    def test_no_wrong_precision_or_wrong_direction(self):
        with self.assertRaisesRegex(ValueError,'tflops_bf16'):
            bench.parse(('flops','compute','flops','8','bf16'),'{"computing_power":{"tflops_fp16":9}}')
        with self.assertRaisesRegex(ValueError,'卡对'):
            bench.parse(('p2p','urma','bw','8,9',4096),
                        '{"bandwidths":[{"type":"Unidirectional Peer","source_device_id":9}]}')
