"""Acceptance rates share one definition across project previews and exports."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

import openpyxl

import acceptance
import bench
import hardware
import projects
import webapp
from test_acceptance import sample


class RateTests(unittest.TestCase):
    def test_coverage_and_pass_rate_have_different_denominators(self):
        keys = [('h2d', 'acl', 'bw', str(i), str(i), '4096', '带宽', 'GB/s') for i in range(5)]
        targets = {key: [2, 50, 'GB/s'] for key in keys}
        targets[keys[3]] = [2, None, None]
        values = dict(zip(keys, ([48, 52], [30, 50], [49, 49], [45, 42], [100])))
        details = {}
        result = acceptance.rate_summary(targets, values, details=details)
        self.assertEqual(result, dict(total=5, covered=4, passed=1, failed=2, missing=1,
                                      unrated=1, coverage=80, rate=33.33))
        self.assertEqual(details[keys[0]]['verdict'], '达标')
        self.assertEqual(details[keys[3]]['verdict'], '仅采集')
        self.assertEqual(details[keys[4]]['verdict'], '缺样')
        self.assertIsNone(details[keys[4]]['attainment'])

    def test_profile_priority_units_and_conflicts(self):
        profile = dict(hardware.EXAMPLE, rules=[
            dict(type='h2d', metric='latency', unit='ns', expected=100, percent=110)])
        keys = [('h2d', 'default', 'latency', str(i), str(i), '4096', '时延', 'ns') for i in range(4)]
        targets = dict(zip(keys, ([1, None, None], [1, None, None], [1, 120, 'ns'], [1, 120, 'GB/s'])))
        values = {key: [110+i] for i, key in enumerate(keys)}
        details = {}
        rates = acceptance.rate_summary(targets, values, profile, details=details)
        self.assertEqual((rates['passed'], rates['failed'], rates['unrated']), (2, 1, 1))
        self.assertEqual(details[keys[0]]['limit'], 110)
        self.assertEqual(details[keys[2]]['source'], '手工')
        profile['rules'].append(dict(profile['rules'][0], expected=200))
        rates = acceptance.rate_summary(targets, values, profile, details=details)
        self.assertEqual(details[keys[0]]['source'], '规格冲突')
        self.assertEqual((rates['unrated'], rates['rate']), (3, 100))

    def test_collective_limits_and_raw_merge(self):
        prefix = ('hccl', 'aiv', 'all_reduce', '2P fp32', '2P fp32', '4096')
        delay, bw = prefix+('时延','us'), prefix+('算法带宽','GB/s')
        targets = {delay:[1, 8, 'us'], bw:[1, 8, 'us']}
        values = {delay:[9], bw:[99]}
        rates = acceptance.rate_summary(targets, values)
        self.assertEqual((rates['failed'], rates['unrated'], rates['rate']), (1, 1, 0))
        raw = acceptance.rate_summary({}, values)
        self.assertIsNone(raw['rate'])
        self.assertEqual((raw['covered'],raw['unrated']), (2, 2))
        self.assertNotIn('0/0', acceptance.rate_text(raw))
        self.assertIsNone(acceptance.rate_summary({}, {})['coverage'])
        self.assertIsNone(acceptance.rate_summary(targets, {})['rate'])

    def test_cli_exports_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp, patch('runner.snapshot', side_effect=AssertionError), \
                patch('subprocess.Popen', side_effect=AssertionError):
            root = Path(tmp)
            cfg = root/'limits.yaml'
            cfg.write_text('settings: {devices: [8], edition: enhanced}\ntests:\n'
                           '  - {type: h2d, metric: latency, size: 4KB, target: 100, unit: ns}\n'
                           '  - {type: d2h, metric: latency, size: 4KB, target: 100, unit: ns}\n')
            rows = root/'rows.json'
            rows.write_text(json.dumps([sample(), sample(150, 'd2h')]))
            argv = [str(cfg),'--history',str(rows),'--output',str(root),'--no-template']
            for preview in (True,False):
                output = StringIO()
                with redirect_stdout(output):
                    acceptance.cli(argv+(['--dry-run'] if preview else []), bench)
                self.assertIn('达标率 50%', output.getvalue())
                self.assertEqual(len(list(root.glob('accept-*'))), int(not preview))
            report, = root.glob('accept-*')
            self.assertIn('达标率 50%', (report/'report.html').read_text())
            obj = json.loads((report/'acceptance.json').read_text())
            self.assertEqual(obj['rates']['rate'], 50)
            book = openpyxl.load_workbook(report/'acceptance.xlsx')
            self.assertEqual(list(book['验收概览'].values)[1], (2, 2, 100, 1, 1, 0, 0, 50))
            self.assertEqual(list(book['性能验收'].values)[1][12], '未达标')
            book.close()

    def test_project_distinguishes_failed_and_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp, patch('runner.snapshot', side_effect=AssertionError), \
                patch('subprocess.Popen', side_effect=AssertionError), patch.dict(os.environ,BENCH_DMI_DIR=tmp):
            root = Path(tmp).resolve()
            platform = webapp.Platform(root, {'8'})
            self.addCleanup(platform.close)
            cfg = '''settings: {devices: [8], edition: enhanced}
tests:
  - {type: h2d, metric: latency, size: 4KB, target: 100, unit: ns}
  - {type: d2h, metric: latency, size: 4KB, target: 100, unit: ns, repeat: 2}
'''
            projects.handle(platform,dict(action='save',name='验证',yaml=cfg))
            raw = root/'run'
            raw.mkdir()
            identity = dict(path='/example',version='demo')
            (raw/'task.json').write_text(json.dumps(dict(host=socket.gethostname(), cann=identity,
                                                        args=dict(warmup=0, edition='enhanced'))))
            (raw/'rows.json').write_text(json.dumps([sample(125),sample(40,'d2h')]))
            with patch('environment.cann_identity',return_value=identity):
                report = projects.handle(platform,dict(action='coverage',name='验证'))
                full = projects.handle(platform,dict(action='coverage',name='验证',full=True))
            self.assertEqual(report['rates'], dict(total=2,covered=1,passed=0,failed=1,
                                                   missing=1,unrated=0,coverage=50,rate=0))
            self.assertEqual(report['gaps'][0]['need'], 1)
            failure, = report['failures']
            self.assertEqual((failure['device'],failure['mean'],failure['limit'],failure['deviation']),
                             ('8',125,100,25))
            self.assertNotIn('-t h2d', report['plan']['commands'])
            self.assertIsNone(full['rates']['rate'])
            self.assertFalse(platform.previews)
