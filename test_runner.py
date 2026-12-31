import unittest, tempfile, json, subprocess
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as NS
import bench, runner
class Recovery(unittest.TestCase):
    def test_idle(self):
        s='| 8 | Ascend | OK |\n| 9 | Ascend | Alarm |\nNo running processes found in NPU 8\nNo running processes found in NPU 9'
        self.assertEqual(runner.idle(s),{'8'})
        self.assertEqual(runner.idle(s+'\n| 8 | 123 | app |'),set())
        self.assertEqual(runner.idle('unknown'),set())
    def test_resume(self):
        good='| 8 | Ascend | OK |\nNo running processes found in NPU 8'
        calls=[]
        def fake(cmd,**kw):
            calls.append(cmd)
            kw['stdout'].write('{"Latency":[{"latency":"100 ns"}]}')
            return NS(returncode=int(len(calls)==2))
        def run(args,states):
            with patch('sys.argv',['bench',*args,'--yes']),patch('runner.snapshot',side_effect=states),patch('shutil.which',return_value='fake'),patch.object(subprocess,'run',fake):
                bench.main()
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as e:
                run(['h2d','--metric','latency','--devices','auto','--size','512,1024','--output',d],[good,good,good,''])
            self.assertEqual(e.exception.code,2)
            out=next(Path(d).iterdir())
            self.assertEqual(len(calls),1)
            with self.assertRaises(SystemExit): run(['resume',str(out)],[good,good])
            run(['retry',str(out)],[good,good])
            self.assertEqual(len(calls),3)
            self.assertEqual(calls[1],calls[2])
            self.assertTrue(all(r[11]=='PASS' for r in json.loads((out/'rows.json').read_text())))
    def test_matrix_report(self):
        good='\n'.join(f'| {i} | Ascend | OK |\nNo running processes found in NPU {i}' for i in [8,9,10])
        def fake(cmd,**kw):
            kw['stdout'].write('{"Latency":[{"latency":"120 ns"}]}')
            return NS(returncode=0)
        with tempfile.TemporaryDirectory() as d,patch('sys.argv',['bench','matrix','--devices','auto','--count','3','--size','4KB','--backend','urma','--metric','latency','--output',d,'--yes','--warmup','1']),patch('runner.snapshot',return_value=good),patch('shutil.which',return_value='fake'),patch.object(subprocess,'run',fake):
            bench.main()
            out=next(Path(d).iterdir())
            self.assertEqual(len(list(out.glob('*.log'))),12)
            self.assertEqual((out/'matrix.html').read_text().count('120.000'),6)
            self.assertEqual(len((out/'matrix.csv').read_text().splitlines()),4)
    def test_menu_matrix(self):
        import contextlib,io
        result=io.StringIO()
        with patch('sys.argv',['bench','--dry-run']),patch('builtins.input',side_effect=['5','1','a','8,9','4KB']),contextlib.redirect_stdout(result):
            bench.main()
        self.assertEqual(result.getvalue().count('--ds 8 --dd 9'),2)
        self.assertEqual(result.getvalue().count('--ds 9 --dd 8'),2)
