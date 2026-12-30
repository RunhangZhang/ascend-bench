import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import batch
import bench
import runner

FREE = '| 8 | Ascend | OK |\nNo running processes found in NPU 8'
BUSY = '| 8 | Ascend | OK |\n| 8 | 123 | app |'


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = self.root/'run.yaml'
        self.target = self.root/'results'

    def run_suite(self, *opts):
        batch.cli(['run',str(self.cfg),'--output',str(self.target),'--yes',*opts],bench)

    def test_templates(self):
        files = sorted(batch.TEMPLATES.glob('*.yaml'))
        self.assertEqual(len(files),22)
        with patch('subprocess.run',side_effect=AssertionError):
            for self.cfg in files:
                self.run_suite('--dry-run')
        self.assertFalse(self.target.exists())

    def test_invalid(self):
        for text in ('tests: []','tests: []\ntests: []','tests: !!python/object:bad {}',
                     'tests: [{type: h2d, devices: 0, repeat: true}]',
                     'tests: [{type: hccl, ranks: 32, hosts: [192.0.2.1, 192.0.2.2]}]',
                     'tests: [{type: h2d, devices: [0], metric: latency}, {type: shell}]',
                     'tests: [{type: p2p, pair: [2,2]}]',
                     'tests: [{type: flops, devices: 0, command: bad}]'):
            self.cfg.write_text(text)
            with patch('runner.run',side_effect=AssertionError),self.assertRaises(ValueError):
                self.run_suite()
        self.assertFalse(self.target.exists())

    def test_auto(self):
        cfg = batch.load_config(batch.TEMPLATES/'quick.yaml')
        args = type('Args',(),{'devices':'auto','dry_run':True})
        with patch('runner.snapshot',return_value=FREE+'\n'+FREE.replace('8','9')):
            name, plan = batch.prepare(cfg,args,bench)
            self.assertEqual([x[0].devices for x in plan],['8','8'])

    def replay(self, states, rc):
        self.cfg.write_text('name: suite\nsettings: {devices: [0], repeat: 1}\ntests:\n'
                            '  - {type: h2d, size: 4KB, metric: latency, name: "<tag>"}\n'
                            '  - {type: h2d, size: 4KB, metric: latency, repeat: 2}\n')
        calls = []
        def invoke(cmd,**kw):
            self.assertEqual(cmd[cmd.index('-d')+1],'8')
            calls.append(cmd)
            kw['stdout'].write('{"Latency":[{"latency":"100 ns"}]}')
            return subprocess.CompletedProcess(cmd,rc)
        with patch('runner.snapshot',side_effect=states),patch('shutil.which',return_value='tool'),patch('subprocess.run',invoke):
            try:
                self.run_suite('--devices','8')
                code = 0
            except SystemExit as ex:
                code = ex.code
        folder = next(self.target.iterdir())
        return folder, code, calls, json.loads((folder/'batch.json').read_text())

    def test_reports(self):
        folder,code,calls,state = self.replay([FREE]*5,0)
        self.assertEqual((code,len(calls),state['status']),(0,3,'PASS'))
        self.assertEqual(len((folder/'性能分布.csv').read_text().splitlines()),3)
        self.assertIn('&lt;tag&gt;', (folder/'report.html').read_text())
        (folder/'report.html').unlink()
        with patch('subprocess.run',side_effect=AssertionError):
            batch.cli(['batch-report',str(folder)],bench)
        for t in state['tasks']:
            self.assertTrue((folder/t['path']/'report.html').exists())
        self.assertTrue((folder/'report.html').exists())

    def test_busy(self):
        folder,code,calls,state = self.replay([FREE,BUSY],0)
        self.assertEqual((code,len(calls)),(2,0))
        self.assertEqual([r['status'] for r in state['tasks']],['暂停','未执行'])

    def test_failed(self):
        folder,code,calls,state = self.replay([FREE]*2,1)
        self.assertEqual((code,len(calls)),(1,1))
        self.assertEqual([r['status'] for r in state['tasks']],['FAIL','未执行'])
