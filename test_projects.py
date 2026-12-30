"""Exercise the Web project lifecycle without contacting real devices."""
import base64
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

import openpyxl

import environment
import insights
import projects
import report_templates
import webapp
from test_acceptance import sample
from test_native import FREE, IDS, MOCK


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.output = self.root / 'results'
        self.ui = webapp.Platform(self.output, set(IDS.split(',')))
        self.addCleanup(self.ui.close)
        cann = self.root / 'cann'
        cann.mkdir()
        (cann / 'version.cfg').write_text('version=unit-test')
        self.identity = dict(path=str(cann), version='unit-test')
        env = patch.dict(os.environ, BENCH_CANN_HOME=str(cann),
                         BENCH_REPORT_TEMPLATES=str(self.root / 'library'),
                         BENCH_DMI_DIR=str(self.root), STUB_LIST='accept',
                         PATH=str(self.root) + os.pathsep + os.environ['PATH'])
        env.start()
        self.addCleanup(env.stop)
        self.options = dict(yaml=self.ui.templates['quick'], selection=['8'])

    def call(self, action, name='银河 PR', **options):
        return projects.handle(self.ui, dict(action=action, name=name, **options))

    def history(self, directory, rows, **meta):
        dest = self.output / directory
        dest.mkdir(exist_ok=True, parents=True)
        data = dict(host=socket.gethostname(), args=dict(warmup=0), cann=self.identity)
        data.update(meta)
        (dest / 'task.json').write_text(json.dumps(data))
        (dest / 'rows.json').write_text(json.dumps(rows))
        return directory + '/rows.json'

    def test_lifecycle(self):
        self.assertFalse(self.call('list')['items'])
        self.assertFalse(self.output.exists())
        project = self.call('save', **self.options)['project']
        self.assertEqual(project['devices'], ['8'])
        self.assertEqual(self.call('list')['items'][0]['tasks'], 2)
        self.assertEqual(self.call('load')['project'], project)
        self.assertNotIn('snapshot', project)
        with self.assertRaises(ValueError):
            self.call('save', **self.options)
        with self.assertRaises(ValueError):
            self.call('save', replace=True, updated=0, **self.options)
        self.call('save', replace=True, updated=project['updated'], **self.options)
        with self.assertRaises(ValueError):
            self.call('delete', updated=project['updated'])
        self.assertFalse(self.call('delete')['items'])
        with self.assertRaises(ValueError):
            self.call('load')

    def test_guard_paths(self):
        outside = self.root / 'private'
        outside.mkdir()
        self.output.mkdir()
        (self.output / 'alias').symlink_to(outside)
        (outside / 'rows.json').write_text('[]')
        for name in ('../bad', '/abs', 'a/b', '', '.hidden'):
            with self.assertRaises(ValueError):
                self.call('save', name, **self.options)
        for path in ('../private/rows.json', 'alias/rows.json', str(outside / 'rows.json')):
            with self.assertRaises(ValueError):
                self.call('save', history=[path], **self.options)
        (self.output / '.ascend-projects').symlink_to(outside)
        with self.assertRaises(ValueError):
            self.call('save', **self.options)
        self.assertEqual(len(list(outside.iterdir())), 1)

    def test_coverage_does_not_issue_ticket_or_write(self):
        self.call('save', **self.options)
        self.history('task', [sample()])
        paths = list(self.output.rglob('*'))
        with patch.object(self.ui, 'prepare', side_effect=AssertionError), \
                patch('runner.snapshot', side_effect=AssertionError), \
                patch('subprocess.Popen', side_effect=AssertionError):
            report = self.call('coverage')
        self.assertEqual(len(paths), len(list(self.output.rglob('*'))))
        self.assertEqual((report['covered'], report['total'], report['pending']), (1, 2, 1))
        self.assertNotIn('ticket', report['plan'])
        self.assertIn('-t d2h', report['plan']['commands'])
        self.assertNotIn('-t h2d', report['plan']['commands'])
        self.assertTrue(self.call('prepare', signature=report['signature'])['plan']['ticket'])
        self.history('task', [sample(300)])
        with self.assertRaisesRegex(ValueError, '重新确认'):
            self.call('prepare', signature=report['signature'])
        self.assertEqual(self.call('coverage', full=True)['missing'], 2)

    def test_match_host_version_warmup(self):
        self.assertEqual(environment.cann_identity(), self.identity)
        self.call('save', **self.options)
        self.history('old', [sample()], cann=dict(self.identity, version='old'))
        self.history('elsewhere', [sample()], host='other-host')
        self.history('warm', [sample()], args=dict(warmup=2))
        self.history('bad', [sample()[:-1]])
        self.history('wrong', [sample(card='9')])
        report = self.call('coverage')
        self.assertEqual(report['covered'], 0)
        self.assertEqual(len(report['sources']), 5)
        self.assertFalse(any(row['used'] for row in report['sources']))

    def test_selected_sources_and_old_data(self):
        path = self.history('batch/task', [sample()])
        (self.output / 'batch/task/task.json').unlink()
        (self.output / 'batch/batch.json').write_text('{}')
        self.call('save', **self.options)
        self.assertEqual(self.call('coverage')['covered'], 0)
        self.history('other', [sample(kind='d2h')])
        self.call('save', **self.options, replace=True, auto=False, history=[path, 'batch/batch.json'])
        report = self.call('coverage')
        self.assertEqual((report['covered'], len(report['sources'])), (1, 1))
        self.assertIn('旧版', report['sources'][0]['reason'])

    def test_modes_and_incomplete_group(self):
        yaml = json.dumps(dict(tests=[dict(type='h2d', devices=IDS, metric='latency', size='4KB', repeat=2)]))
        self.call('save', yaml=yaml)
        def rows(method):
            result = [sample(card=card) for card in IDS.split(',')]
            for row in result:
                row[5] = method + ':8+9+10+11'
            return result
        self.history('partial', rows('native')[:2])
        self.history('partial2', rows('native')[2:])
        self.history('serial', [sample()])
        self.history('fallback', rows('parallel'))
        first = self.call('coverage')
        self.assertEqual(first['missing'], 4)
        self.assertEqual(first['gaps'][0]['have'], 1)
        self.assertIn('parallel:', first['gaps'][0]['group'])
        self.history('other', rows('native'))
        report = self.call('coverage')
        self.assertEqual(report['missing'], 4)
        self.assertEqual(report['pending'], 1)
        self.assertIn('-d ' + IDS, report['plan']['commands'])
        self.assertIn('native:', report['gaps'][0]['group'])
        self.assertEqual(sum(s['used'] for s in report['sources']), 1)

    def test_snapshot_and_no_hardware_report(self):
        book = openpyxl.Workbook()
        book.active['A1'] = '=1+2'
        buf = io.BytesIO()
        book.save(buf)
        mapping = [dict(sheet='Sheet', cell=cell, kind='h2d', metric='latency', unit='ns')
                   for cell in ('A1', 'B1')]
        report_templates.manage(dict(op='save', name='template', file=base64.b64encode(buf.getvalue()),
                                     rules=mapping))
        self.call('save', **self.options, library='template')
        report_templates.manage(dict(op='delete', name='template'))
        self.call('save', **self.options, library='template', keepTemplate=True, replace=True)
        self.history('a', [sample(), sample(kind='d2h')])
        with patch('runner.snapshot', side_effect=AssertionError), patch('subprocess.Popen', side_effect=AssertionError):
            report = self.call('coverage')
            self.assertIsNone(report['plan'])
            result = self.call('prepare', signature=report['signature'])
        files = {Path(rel).name: self.output / rel for rel in result['files']}
        self.assertIn('report.html', files)
        self.assertIn('acceptance.xlsx', files)
        self.assertIn('<title>银河 PR · 性能验收报告</title>', files['report.html'].read_text())
        self.assertEqual(insights.read(files['acceptance.json'])['project'], '银河 PR')
        info = openpyxl.load_workbook(files['acceptance.xlsx'])['验收项目']
        self.assertEqual(info['A2'].value, '银河 PR')
        self.assertEqual(info['D2'].value, 'template')
        sheet = openpyxl.load_workbook(files['project.xlsx']).active
        self.assertEqual(sheet['A1'].value, '=1+2')
        self.assertEqual(sheet['B1'].value, 100)

    def test_live_project_with_fake_tools_and_restart(self):
        for name, program in [('ascend-dmi-ub', MOCK), ('npu-smi', "#!/bin/sh\necho '" + FREE + "'")]:
            path = self.root / name
            path.write_text(program)
            path.chmod(0o700)
        self.call('save', **self.options, auto=False)
        self.history('unrelated', [sample()])
        before = self.call('coverage')
        self.assertEqual(before['covered'], 0)
        plan = self.call('prepare', signature=before['signature'])['plan']
        self.ui.start(dict(ticket=plan['ticket'], confirm=True))
        self.assertEqual(self.ui.child.wait(timeout=20), 0, self.ui.status()['log'])
        self.assertTrue(list(self.output.glob('web-*/batch-*/acceptance/acceptance.xlsx')))
        task = next(self.output.rglob('web-*/batch-*/*/*/task.json'))
        self.assertEqual(insights.read(task)['cann'], self.identity)
        restarted = webapp.Platform(self.output, set())
        after = projects.handle(restarted, dict(action='coverage', name='银河 PR'))
        self.assertEqual((after['covered'], after['missing']), (2, 0))
        self.assertIsNone(after['plan'])
        self.call('save', '项目 B', **self.options)
        self.assertEqual(self.call('coverage', '项目 B')['covered'], 1)

    def test_project_edit_invalidates_only_its_tickets(self):
        plain = self.ui.prepare(self.ui.templates['quick'])['ticket']
        self.call('save', **self.options)
        self.call('save', '其他项目', **self.options)
        first = self.call('prepare')['plan']['ticket']
        second = self.call('prepare', '其他项目')['plan']['ticket']
        self.call('save', **self.options, replace=True)
        self.assertEqual(set(self.ui.previews), {plain, second})
        third = self.call('prepare')['plan']['ticket']
        self.call('delete')
        self.assertEqual(set(self.ui.previews), {plain, second})
        for ticket in (first, third):
            with self.assertRaises(ValueError):
                self.ui.start(dict(ticket=ticket, confirm=True))

    def test_no_snapshot_filename_collision(self):
        for name in ('rows', 'batch', 'acceptance', 'routes'):
            self.call('save', name, **self.options)
        self.assertEqual(len(self.call('list')['items']), 4)
        self.assertFalse(self.ui.sources())
        self.assertFalse(any(p.name in webapp.DOWNLOADS for p in self.output.rglob('*')))

    def test_native_ladder_retries_whole_group(self):
        yaml = json.dumps(dict(tests=[dict(type='h2d', backend='acl', devices=IDS,
                                           metric='bw', execution='native')]))
        self.call('save', yaml=yaml)
        rows = [[1, 1, 'h2d', 'acl', 'bw', 'native:8+9+10+11', card, 2**power,
                 '带宽', 44.5, 'GB/s', 'PASS', '', 'sample.log']
                for card in IDS.split(',') for power in range(1, 26)]
        self.history('partial', [r for r in rows if r[7] != 4096])
        report = self.call('coverage')
        self.assertEqual((report['covered'], report['missing'], report['pending']), (96, 4, 1))
        self.assertEqual(report['plan']['devices'], IDS.split(','))
        self.assertIn('-d ' + IDS, report['plan']['commands'])
        self.assertNotIn(' -s ', report['plan']['commands'])
        self.history('new', rows)
        self.assertIsNone(self.call('coverage')['plan'])

    def test_hccl_network_match(self):
        yaml = json.dumps(dict(tests=[dict(type='hccl', ranks=2, devices=[8, 9], mode='aiv',
                                           size='4KB', op='all_reduce', nic='test0')]))
        self.call('save', yaml=yaml)
        group = '2P fp32 NPU=8,9'
        rows = [[1, 1, 'hccl', 'aiv', 'all_reduce', group, group, 4096, metric, 12.3, unit,
                 'PASS', '', 'sample.log'] for metric, unit in [('时延', 'us'), ('算法带宽', 'GB/s')]]
        self.history('other', rows, args=dict(hosts='127.0.0.1', nic='other', warmup=0))
        self.assertEqual(self.call('coverage')['missing'], 2)
        self.history('same', rows, args=dict(hosts='127.0.0.1', nic='test0', warmup=0))
        self.assertIsNone(self.call('coverage')['plan'])
