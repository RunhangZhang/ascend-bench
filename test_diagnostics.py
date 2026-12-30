import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import diagnostics as diag
import hccl
from version import VERSION


class Diagnostics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_device_conflict(self):
        text = ('| 0 | Ascend | OK |\nNo running processes found in NPU 0\n'
                '| 1 | Ascend | Alarm |\n| 2 | Ascend | OK |\n'
                '| 2 | 231 | process |\nNo running processes found in NPU 2\n'
                '| 3 | Ascend | OK |')
        rows = list(diag.devices(text))
        self.assertEqual([x[0] for x in rows], ['PASS','FAIL','WARN','WARN'])
        self.assertIn('占用', rows[2][2])
        self.assertIn('未知', rows[3][2])

    def test_discovery(self):
        root = self.folder/'tools/hccl_test'
        binary = root/'bin/all_reduce_test'
        binary.parent.mkdir(parents=True)
        binary.touch()
        binary.chmod(0o755)
        with patch.dict(os.environ, {'ASCEND_HOME_PATH':str(self.folder)}, clear=True):
            self.assertEqual(diag.discover()[2], root)
            os.environ.update(BENCH_HCCL_DIR='/opt/tools', BENCH_MPI_HOME='/opt/mpi')
            self.assertEqual(diag.discover()[1:], (Path('/opt/mpi'),Path('/opt/tools')))

    def test_target_and_no_npu(self):
        with patch('subprocess.run', side_effect=FileNotFoundError()), patch('shutil.which', return_value=None):
            rows = list(diag.doctor(SimpleNamespace(target='h2d',mpi_home=None,hccl_dir=None)))
        self.assertIn('npu-smi',[r[1] for r in rows if r[0]=='FAIL'])
        self.assertNotIn('mpirun',str(rows))
        self.assertNotIn('libhccl',str(rows))

    def test_elf(self):
        result = SimpleNamespace(stdout='(NEEDED) Shared library: [libMissing123.so]',returncode=0)
        with patch('shutil.which',return_value='/usr/bin/readelf'), patch('subprocess.run',return_value=result) as run:
            rows = list(diag.libraries(self.folder,self.folder,'hccl',[Path('/test')]))
        self.assertEqual(run.call_args.args[0], ['/usr/bin/readelf','-d','/test'])
        self.assertIn('libMissing123.so',rows[-1][2])

    def test_history(self):
        # Reduced and anonymized HCCL output. A zero process exit alone is insufficient.
        good = '4096 | 30.87 | 0.13270 | success\n'
        bad = 'hccl interface return err ./opbase_test/hccl_allreduce_rootinfo_test.cc:142, retcode: 19\n'
        job = ('hccl','aiv','all_reduce','16P fp32','4KB')
        self.assertEqual(len(hccl.parse(job,good)),2)
        with self.assertRaises(ValueError):
            hccl.parse(job,good+bad)
        (self.folder/'good.log').write_text(good)
        (self.folder/'bad.err').write_text(bad*3)
        with patch('subprocess.run',side_effect=AssertionError):
            rows = list(diag.diagnose(self.folder))
        self.assertEqual(len(rows),2)
        self.assertIn('bad.err:1',rows[0][1])
        self.assertIn('retcode: 19',rows[0][2])

    def test_report_escape(self):
        src = self.folder/'test.log'
        src.write_text('MPI_ABORT <script>\ncheck_result=failed\nDevice is busy\n')
        rows = list(diag.diagnose(src))
        self.assertEqual(len(rows),4)
        diag.export(self.folder,'diagnose',rows)
        self.assertNotIn('<script>',(self.folder/'diagnose.html').read_text())
        self.assertEqual(json.loads((self.folder/'diagnose.json').read_text())['version'],VERSION)

    def test_empty(self):
        with self.assertRaises(ValueError):
            list(diag.diagnose(self.folder))

    def test_saved_failures(self):
        (self.folder/'rows.json').write_text(json.dumps([[None]*11+['FAIL','timeout','job.log']]))
        self.assertIn('timeout',next(diag.diagnose(self.folder))[2])

    def test_channel_timeout_and_link(self):
        # Anonymized synthetic samples: timeout must not fall into the generic rule,
        # and UB link-down evidence must not be silently ignored.
        channel = ('[ERROR] HCCL(1,test):[my_rank.cc:1317] [InitChannelStage][Timeout] '
                   'wait channel ready timeout after 120 sec, channelNum[15]\n')
        link = ('dev0 u1p0: link status: DOWN\n'
                'port_link: no link\nlink_down_err: 0x302\n')
        (self.folder/'channel.log').write_text(channel)
        (self.folder/'link.txt').write_text(link)
        with patch('subprocess.run', side_effect=AssertionError):
            rows = list(diag.diagnose(self.folder))
        by_name = {r[1]: r for r in rows}
        channel_key = next(k for k in by_name if k.endswith('channel.log:1 · 连接或超时'))
        link_key = next(k for k in by_name if k.endswith('link.txt:1 · UB 链路'))
        self.assertIn('通道建链', by_name[channel_key][2])
        self.assertIn('UB 链路', by_name[link_key][2])

    def test_retcode_hint_caution(self):
        (self.folder/'retcode.log').write_text(
            'hccl interface return err ./opbase_test/hccl_test.cc:135, retcode: 9\n')
        with patch('subprocess.run', side_effect=AssertionError):
            rows = list(diag.diagnose(self.folder))
        self.assertEqual(rows[0][0], 'FAIL')
        self.assertIn('不能断定链路故障', rows[0][2])

    def test_normal_log_no_false_positive(self):
        # Anonymized passing sample: no category should be flagged, including
        # an harmless HCCL_CONNECT_TIMEOUT export line in shell traces.
        (self.folder/'pass.log').write_text(
            '+ export HCCL_CONNECT_TIMEOUT=120\n'
            'the minbytes is 1024, maxbytes is 4096\n'
            '4096 | 30.87 | 0.13270 | success\n')
        with patch('subprocess.run', side_effect=AssertionError):
            rows = list(diag.diagnose(self.folder))
        self.assertEqual(rows, [('INFO', '扫描文件数', '1，未匹配规则不代表测试通过')])
