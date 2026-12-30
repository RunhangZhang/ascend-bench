from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import diagnostics
import ub


class LinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_query(self):
        for rc,text,state in [(0,'Link status: UP','UP'),(0,'link status: DOWN','DOWN'),
                              (1,'link status: DOWN','UNKNOWN'),(0,'','UNKNOWN'),
                              (0,'link status: UP\nlink status: DOWN','UNKNOWN')]:
            with patch('subprocess.run',return_value=subprocess.CompletedProcess([],rc,text,'')) as call:
                self.assertEqual(ub.query('tool','7','1:0',2)[0],state)
                self.assertEqual(call.call_args.args[0],['tool','-g','-link','-i','7','-u','1','-p','0'])
        with patch('subprocess.run',side_effect=subprocess.TimeoutExpired('tool',2)):
            self.assertEqual(ub.query('tool','0','1:1',2)[0],'UNKNOWN')

    @patch('shutil.which',return_value='tool')
    @patch('ub.query',return_value=('DOWN',''))
    def test_ports(self, query, which):
        f = self.folder/'ports.json'
        f.write_text('{"*":["1:0"],"1":[]}')
        rows = list(ub.inventory(['0','1'],ub.requirements(f,None)))
        self.assertEqual([r[0] for r in rows],['FAIL','INFO','INFO','INFO','INFO'])
        self.assertIn('DOWN 4',rows[-1][2])
        self.assertEqual(query.call_count,4)

    def test_reject_invalid(self):
        for x in ['1', '0:1;2', 'a:b', '1:0,', '-1:0']:
            with self.assertRaises(ValueError):
                ub.ports(x)

    def test_correlation(self):
        f = self.folder/'a.log'
        f.write_text('retcode: 9\nwait channel ready timeout after 120 sec\n')
        doc = self.folder/'doctor.json'
        for level,label,expected in [('INFO','观察','缺少链路'),('FAIL','必需','优先核查 UB')]:
            diagnostics.export(self.folder,'doctor',[(level,'UB NPU 0 1:0','DOWN '+label)])
            with patch('subprocess.run',side_effect=AssertionError):
                rows = list(diagnostics.diagnose(f,doc))
            self.assertIn(expected,rows[-2][-1])
        f.write_text('retcode: 9\n')
        self.assertIn('不能断定',list(diagnostics.diagnose(f,doc))[-2][2])

    def test_offline(self):
        (self.folder/'a.log').write_text('retcode: 9\n')
        (self.folder/'b.log').write_text('wait channel ready timeout after 120 sec\n')
        (self.folder/'c.txt').write_text('link status: DOWN\n')
        rows = list(diagnostics.diagnose(self.folder))
        self.assertIn('优先核查 UB',rows[-2][2])
        self.assertIn('c.txt:1',rows[-2][2])
