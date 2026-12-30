import csv
import json
from pathlib import Path
from statistics import pstdev
import tempfile
import unittest
from unittest.mock import patch

import bench
import spikes


def rows(values, metric='latency', label='时延', card='3'):
    return [[i,i,'h2d','default',metric,card,card,4096,label,x,'ns','PASS','',f'{i}.log']
            for i,x in enumerate(values,1)]


class Distribution(unittest.TestCase):
    def test_linear(self):
        vals = list(range(1,101))
        s,events = spikes.summarize(rows(vals), True, 'mad')
        result = dict(zip(spikes.STATS,s))
        self.assertAlmostEqual(result['P95'],95.05)
        self.assertAlmostEqual(result['P99'],99.01)
        self.assertAlmostEqual(result['P90'],90.1)
        self.assertAlmostEqual(result['总体标准差'],pstdev(vals))
        self.assertAlmostEqual(result['CV(%)'],pstdev(vals)/50.5*100)
        self.assertEqual(result['双侧10%截尾均值'],50.5)
        self.assertFalse(events)

    def test_one_sided(self):
        for method in ('mad','iqr'):
            data = rows([1,98,99,100,100,101,102,103,104,800])
            for latency,idx in [(True,10),(False,1)]:
                s,hits = spikes.summarize(data,latency,method)
                self.assertEqual([r[0] for r in hits],[idx])
                self.assertEqual(s[-4:-1],[1,10,9])
                self.assertAlmostEqual(s[-1],(sum(r[9] for r in data)-data[idx-1][9])/9)

    def test_mad_and_iqr_limits(self):
        for method,limit in [('mad',5.5+3.5*1.4826*2.5),('iqr',7.75+1.5*4.5)]:
            s,_ = spikes.summarize(rows(range(1,11)),True,method)
            self.assertAlmostEqual(s[-5],limit)

    def test_zero_and_small(self):
        for n in (1,9):
            s,hits = spikes.summarize(rows([1]*n),True,'mad')
            self.assertIsNone(s[-4])
            self.assertFalse(hits)
        for method in ('mad','iqr'):
            s,hits = spikes.summarize(rows([100]*9+[105]),True,method)
            self.assertEqual(s[-5],105)
            self.assertFalse(hits)
            self.assertEqual(spikes.summarize(rows([100]*10),True,method)[0][-1],100)

    def test_mixed(self):
        data = rows([100]*9+[1000],metric='all_reduce')+rows([5]*9+[1],'bw','带宽')
        for r in data[:10]:
            r[2]='hccl'
        data += rows([10],card='4')
        data.append([11,11,'h2d','default','bw','3','3',4096,'带宽',None,'ns','FAIL','x','err'])
        tables,traces = spikes.analyze(data,'iqr')
        self.assertEqual(len(traces),2)
        self.assertEqual(len(tables['性能分布']),4)
        self.assertEqual([r[10] for r in tables['尖峰明细'][1:]],[1000,1])

    def test_offline(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)/'rows.json'
            raw = json.dumps(rows([100]*19+[500]))
            src.write_text(raw)
            folder = Path(d)/'out'
            with patch('sys.argv',['bench','analyze',str(src),'--method','iqr','--output',str(folder)]),patch('subprocess.run',side_effect=AssertionError):
                bench.main()
            self.assertEqual(raw,src.read_text())
            result=json.loads((folder/'spikes.json').read_text())
            self.assertEqual(result['method'],'iqr')
            self.assertEqual(result['groups'][0]['原始均值'],120)
            self.assertEqual(result['groups'][0]['去尖峰均值'],100)
            self.assertEqual(result['groups'][0]['尖峰率(%)'],5)
            self.assertEqual(result['events'][0]['轮次'],20)
            self.assertIn('20.log',(folder/'report.html').read_text())
            with (folder/'尖峰明细.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(len(list(csv.reader(f))),2)
            if (folder/'benchmark.xlsx').exists():
                import openpyxl
                book=openpyxl.load_workbook(folder/'benchmark.xlsx')
                self.assertEqual(book['尖峰明细'].max_row,2)
                book.close()
