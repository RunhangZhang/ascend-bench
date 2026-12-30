import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from insights import compare,cli,load,page
import os,json,contextlib,io

def data(v=100,kind='latency',card='8',unit='ns'):
    return {'rows':[[1,1,'h2d','default',kind,card,card,4096,'时延' if kind=='latency' else '带宽',v,unit,'PASS','','log']]}
class Tests(unittest.TestCase):
    def test_direction(self):
        for m in ['latency','bw','flops']:
            for x,label in [(95,'范围内'),(105,'范围内'),(106,'劣化' if m=='latency' else '提升'),(94,'提升' if m=='latency' else '劣化')]:
                self.assertEqual(next(compare(data(100,m),data(x,m),5))[-1],label)
    def test_split(self):
        for d in [data(card='9'),data(unit='us')]:
            self.assertEqual({r[-1] for r in compare(data(),d,5)},{'新增','缺测'})
    def test_failed(self):
        d=data()
        d['rows'][0][11]='FAIL'
        self.assertEqual(next(compare(data(),d,5))[-1],'含失败')
    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            prev=os.getcwd()
            try:
                os.chdir(tmp)
                p=Path('inputs');p.mkdir()
                f=p/'rows.json'; f.write_text(json.dumps(data()['rows']))
                cli(['baseline','save','test','inputs'])
                f.write_text(json.dumps(data(115)['rows']))
                cli(['compare','test','inputs','--output','out'])
                self.assertIn('劣化',Path('out/comparison.csv').read_text())
                with self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()):
                    cli(['baseline','save','test','inputs'])
            finally: os.chdir(prev)
