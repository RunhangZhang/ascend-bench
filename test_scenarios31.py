"""Offline coverage for the V3.1 shared scenario recipes."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import acceptance
import batch
import bench
import dispatch
import hardware
import scenarios


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        no_subprocess = patch('subprocess.run', side_effect=AssertionError('unexpected command'))
        no_subprocess.start()
        self.addCleanup(no_subprocess.stop)

    def prepare(self, cfg):
        return batch.prepare(cfg, argparse.Namespace(devices=None, dry_run=True), bench)[1]

    def test_catalog_and_plans(self):
        recipes = scenarios.catalog()
        self.assertEqual({item['id'] for item in recipes},
                         {'health', 'basic', 'fabric', 'compute', 'concurrency', 'hccl', 'acceptance'})
        for spec in recipes:
            for edition in ('commercial', 'enhanced'):
                with self.subTest(scenario=spec['id'], edition=edition):
                    cfg = dict(scenario=spec['id'], settings=dict(devices=['8', '9'], edition=edition))
                    if edition == 'commercial' and spec['enhanced_only']:
                        with self.assertRaisesRegex(ValueError, '增强版'):
                            scenarios.expand(cfg)
                        continue
                    suite = scenarios.expand(cfg)
                    self.assertEqual(suite['name'], spec['name'])
                    self.assertNotIn('scenario', suite)
                    self.assertEqual(len({t['name'] for t in suite['tests']}), len(suite['tests']))
                    for a, jobs, row in self.prepare(suite):
                        self.assertEqual((a.warmup, a.repeat), (spec['warmup'], spec['repeat']))
                        self.assertEqual(row['devices'], '8,9')
                        if edition == 'commercial' and a.kind != 'hccl':
                            self.assertEqual(a.execution, 'serial')
                            self.assertTrue(all(Path(j[5][0]).name == 'ascend-dmi' for j in jobs))
                            self.assertFalse(any(dispatch.native(j) or j[2] == 'latency' for j in jobs))

    def test_shell_and_yaml_previews_match(self):
        def preview(argv):
            with redirect_stdout(StringIO()) as output:
                batch.cli([*argv, '--dry-run'], bench)
            return output.getvalue()

        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'scenario.yaml'
            for spec in scenarios.catalog():
                for edition in ('commercial', 'enhanced'):
                    if edition == 'commercial' and spec['enhanced_only']:
                        continue
                    with self.subTest(scenario=spec['id'], edition=edition):
                        settings = dict(devices=[8, 9, 10, 11], edition=edition)
                        path.write_text(batch.dump_config(dict(scenario=spec['id'], settings=settings)))
                        cli = preview(['scene', spec['id'], '--devices', '8,9,10,11', '--edition', edition])
                        self.assertEqual(cli, preview(['run', str(path)]))

    def test_custom_sampling_and_profile(self):
        cfg = dict(name='设备交付', scenario='acceptance', profile=hardware.EXAMPLE,
                   settings=dict(devices='8,9', edition='auto', warmup=0, repeat=2, timeout=600))
        with patch('environment.capabilities', return_value={'edition': 'commercial'}):
            suite = scenarios.expand(cfg)
        self.assertEqual(cfg['settings']['edition'], 'auto')
        self.assertEqual(suite['settings']['edition'], 'commercial')
        self.assertEqual(suite['profile'], hardware.EXAMPLE)
        self.assertEqual(suite['name'], '设备交付')
        self.assertEqual(len(suite['tests']), 4)
        self.assertTrue(all((a.warmup, a.repeat, a.timeout) == (0, 2, 600)
                            for a, _, _ in self.prepare(suite)))
        context, todo, _ = acceptance.prepare(suite, [], 'test', bench)
        self.assertEqual(len(todo['tests']), 4)
        self.assertTrue(context['targets'])

    def test_matrix_no_implicit_peers(self):
        suite = scenarios.expand(dict(scenario='fabric', settings=dict(devices=[7, 8, 10, 11], edition='commercial')))
        (a, jobs, _), = self.prepare(suite)
        self.assertEqual(len(jobs), 12)
        self.assertTrue(all(j[1] == 'urma' and j[4] == 32 * 1024**2 for j in jobs))
        self.assertEqual(len(dispatch.waves(a, jobs)), 12)

    def test_concurrency_compares_identical_groups(self):
        suite = scenarios.expand(dict(scenario='concurrency', settings=dict(devices=[6, 8, 9], edition='enhanced')))
        tasks = self.prepare(suite)
        self.assertEqual(len(tasks), 6)
        for direction in ('h2d', 'd2h'):
            modes = {a.execution: len(dispatch.waves(a, jobs)) for a, jobs, row in tasks
                     if row['devices'] == '6,8,9' and a.kind == direction}
            self.assertEqual(modes, {'serial': 3, 'native': 1, 'parallel': 1})

    def test_collective_group_respects_selection(self):
        for n in (2, 4, 8, 16):
            ids = list(range(n))
            cfg = scenarios.expand(dict(scenario='hccl', settings=dict(devices=ids, edition='commercial')))
            (a, jobs, _), = self.prepare(cfg)
            self.assertEqual(a.ranks, n)
            self.assertEqual({j[1] for j in jobs}, {'aiv', 'ccu_sched'})
            for j in jobs:
                self.assertEqual(j[6], list(map(str, ids)))

    def test_commercial_health_replay(self):
        idle = '\n'.join(f'| {i} | Ascend | OK |\nNo running processes found in NPU {i}' for i in (0, 8, 9))
        calls = []

        def invoke(cmd, **kw):
            self.assertEqual(Path(cmd[0]).name, 'ascend-dmi')
            card = cmd[cmd.index('-d') + 1]
            op = cmd[cmd.index('-t') + 1]
            calls.append((op, card))
            if op == 'fp16':
                kw['stdout'].write(json.dumps({'computing_power': {'device_id': card, 'tflops_fp16': 480}}))
            else:
                kw['stdout'].write(f'Device {card}:\n33554432 5 51.0 657.0\n')
            return subprocess.CompletedProcess(cmd, 0)

        with tempfile.TemporaryDirectory() as dest, patch('runner.snapshot', return_value=idle), \
                patch('shutil.which', return_value='mock'), patch('subprocess.run', side_effect=invoke):
            batch.cli(['scene', 'health', '--edition', 'commercial', '--pool', '8,9', '--count', '2',
                       '--output', dest, '--yes'], bench)
            folder, = Path(dest).glob('batch-*')
            state = json.loads((folder/'batch.json').read_text())
            self.assertEqual(state['status'], 'PASS')
            self.assertEqual(state['acceptance'], ['未设目标'] * 3)
            self.assertEqual([task['planned'] for task in state['tasks']], [2, 2, 2])
            self.assertEqual(calls, [(op, card) for op in ('h2d', 'd2h', 'fp16') for card in ('8', '9')])
            self.assertTrue((folder/'report.html').is_file())
            self.assertTrue((folder/'batch.xlsx').is_file())

    def test_bad_recipes_never_plan(self):
        for scenario, settings in [
            ('missing', {'devices': [0]}), ('health', {}), ('compute', {'devices': 'auto'}),
            ('acceptance', {'devices': [0]}), ('hccl', {'devices': [8, 9, 10]}),
            ('hccl', {'devices': [9, 8]}), ('fabric', {'devices': [0, 0]}),
            ('health', {'devices': [16]}), ('basic', {'devices': [0, 1], 'repeat': True}),
            ('compute', {'devices': [0], 'edition': 'commercial', 'execution': 'native'}),
            ('concurrency', {'devices': [2, 4], 'edition': 'enhanced', 'execution': 'serial'}),
            ('concurrency', {'devices': [2, 4, 6], 'edition': 'enhanced', 'concurrency': 2}),
            ('health', {'devices': [0], 'count': 3}), ('compute', {'devices': [1], 'extra': 1}),
        ]:
            with self.subTest(scenario=scenario, settings=settings), self.assertRaises(ValueError):
                scenarios.expand(dict(scenario=scenario, settings=settings))
        with self.assertRaises(ValueError):
            scenarios.expand(dict(scenario='health', settings={'devices': [0]}, tests=[]))
