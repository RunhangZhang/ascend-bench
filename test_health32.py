"""Pure performance screening, including direction, thresholds and scheduler identity."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import health


def row(device, value, seq=1, *, turn=1, kind='h2d', backend='acl', metric='bw', size=4096,
        label='带宽', unit='GB/s', group=None):
    return [seq,turn,kind,backend,metric,group or device,device,size,label,value,unit,
            'PASS' if value is not None else 'FAIL','','log']


def cards(*values, **kw):
    return [row(str(i),v,i+1,**kw) for i,v in enumerate(values)]


def pair(src, dst, value, seq, **kw):
    return row(f'{src},{dst}',value,seq,kind='p2p',backend='urma',label='单向',**kw)


class HealthTests(unittest.TestCase):
    def setUp(self):
        no_device=patch('subprocess.Popen',side_effect=AssertionError('no device access'))
        no_device.start()
        self.addCleanup(no_device.stop)

    def test_options(self):
        defaults=health.options()
        self.assertEqual(health.options(dict(method='iqr'))['method'],'iqr')
        for config in (42,[],{'peer_threshold':'5'},{'peer_threshold':True},{'method':'zscore'},
                       {'history_threshold':float('nan')},{'min_peers':2},{'min_peers':3.5},
                       {'peer_threshold':-1},{'spikes':'true'},{'misspelled':0}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                health.options(config)
        self.assertEqual(defaults,health.options())

    def test_median_and_acceptance_are_independent(self):
        data=dict(rows=cards(100,90,100,100,70),total=5)
        report=health.analyze(data)
        self.assertIsNone(report['summary']['rate'])
        self.assertEqual(report['summary']['unrated'],5)
        only,=report['findings']
        self.assertEqual((only['jobs'],only['codes'],only['peer_delta']),([4],['peer'],30))
        rated=health.analyze(data,task=dict(target=95,unit='GB/s'))
        self.assertEqual(rated['summary']['rate'],60)
        self.assertEqual(rated['summary']['anomalies'],2)
        self.assertEqual(rated['findings'][0]['codes'],['target','peer'])
        self.assertEqual(rated['findings'][1]['codes'],['target'])
        self.assertFalse(health.analyze(data,options=dict(min_peers=6))['findings'])

    def test_history_and_latency(self):
        def result(values,tool='ascend-dmi-ub'):
            return dict(rows=cards(*values,metric='latency',label='时延',unit='ns',backend='default'),
                        tools={'h2d/default':tool})
        baseline=result([100]*4)
        latest=result([105,100,130,10])
        report=health.analyze(latest,baseline=baseline,task=dict(target=105,unit='ns'))
        self.assertEqual(report['summary']['passed'],3)
        one,=report['findings']
        self.assertEqual(set(one['codes']),{'target','peer','history'})
        self.assertEqual(one['history_delta'],30)
        with self.assertRaisesRegex(ValueError,'工具'):
            health.analyze(latest,baseline=result([100]*4,'ascend-dmi'))

    def test_scope_isolation(self):
        rows=cards(100,100,100)+cards(1,1,kind='d2h')+cards(2,2,size=8192)
        rows.extend(cards(3,3,group='native:0+1'))
        rows.extend(cards(4,4,group='parallel:0+1'))
        self.assertEqual(health.analyze(dict(rows=rows))['findings'],[])
        for group in ('parallel:0+1+2','native:0+1+2'):
            rows=cards(100,100,50,group=group)
            one,=health.analyze(dict(rows=rows))['findings']
            self.assertEqual(one['key'][3],group)

    def test_links_require_topology(self):
        rows=[pair(0,1,80,1),pair(1,2,80,2),pair(2,0,40,3),pair(2,3,20,4)]
        unknown=health.analyze(dict(rows=rows))
        self.assertFalse(unknown['findings'])
        self.assertIn('P2P',''.join(unknown['notes']))
        labels={'0,1':'A','1,2':'A','2,0':'A','2,3':'B'}
        result=health.analyze(dict(rows=rows,topology=labels))
        one,=result['findings']
        self.assertEqual((one['key'][4],one['peer_class'],one['peer_count']),('2,0','A',3))
        profile=dict(groups='0,1,2;3',cards=4,rules=[])
        one,=health.analyze(dict(rows=rows),profile=profile)['findings']
        self.assertEqual((one['key'][4],one['peer_class']),('2,0','同组'))

    def test_declared_groups_do_not_cross_compare(self):
        profile=dict(groups='0,1,2;3,4,5',cards=7,rules=[])
        result=health.analyze(dict(rows=cards(100,100,100,40,39,20,5)),profile=profile)
        one,=result['findings']
        self.assertEqual((one['key'][4],one['peer_class'],one['peer_count']),('5','规格分组 2',3))
        self.assertIn('未标注',''.join(result['notes']))

    def test_hardware_rule_and_task_override(self):
        profile=dict(rules=[dict(type='h2d',size='4KB',unit='GB/s',expected=100,percent=90)])
        measured=dict(rows=cards(85),total=1)
        summary=health.analyze(measured,profile=profile)['summary']
        self.assertEqual(summary['rate'],0)
        summary=health.analyze(measured,profile=profile,task=dict(unit='GB/s',target=85))['summary']
        self.assertEqual(summary['rate'],100)
        hccl=dict(kind='hccl',backend='aiv',metric='all_reduce')
        rows=[row('2P fp32',4,unit='us',label='时延',**hccl),
              row('2P fp32',5,unit='GB/s',label='算法带宽',**hccl)]
        report=health.analyze(dict(rows=rows),task=dict(unit='us',target=3))
        self.assertEqual(report['summary']['failed'],1)
        self.assertEqual(report['summary']['unrated'],1)

    def test_spikes_preserve_samples_and_job_identity(self):
        rows=[row('8',v,i*3+2,turn=i+1) for i,v in enumerate([100]*9+[20])]
        data=dict(rows=rows,plan_length=3,total=30,meta={'轮次':10})
        for method in ('mad','iqr'):
            one,=health.analyze(data,options=dict(method=method))['findings']
            self.assertEqual((one['value'],one['jobs'],one['codes']),(92,[1],['spike']))
        self.assertFalse(health.analyze(data,options=dict(spikes=False))['findings'])
        self.assertFalse(health.analyze(dict(rows=rows[:-1]))['findings'])
        self.assertEqual(rows[-1][9],20)

    def test_failures_not_missing_or_false_passes(self):
        result=health.analyze(dict(rows=[row('8',120),row('8',None,3,turn=2)],total=4,
                                   plan_length=2,meta={'轮次':2}),task=dict(target=90,unit='GB/s'))
        summary=result['summary']
        self.assertEqual((summary['errors'],summary['pending'],summary['incomplete']),(1,2,1))
        self.assertIsNone(summary['rate'])
        self.assertEqual(summary['anomalies'],0)
        one,=result['findings']
        self.assertEqual((one['codes'],one['jobs']),(['error'],[0]))
        self.assertEqual(result['metrics'][0]['status'],'缺样')

    def test_combined_reports_use_weighted_rate_without_mixing_populations(self):
        task=dict(target=95,unit='GB/s')
        first=health.analyze(dict(rows=cards(100,100,100),total=3),task=task)
        second=health.analyze(dict(rows=cards(20),total=1),task=task)
        second['task']=7
        merged=health.combine([first,second])
        self.assertEqual(merged['summary']['rate'],75)
        self.assertEqual(merged['findings'][0]['task'],7)
        self.assertEqual(merged['findings'][0]['codes'],['target'])
        self.assertNotIn('task',second['findings'][0])

    def test_offline_outputs_and_escaping(self):
        from openpyxl import load_workbook
        fail=row('4',None,4)
        fail[12]='@SUM(42)'
        report=health.combine([health.analyze(dict(name='=4+2',rows=cards(1,1,0.2)+[fail],total=4))],
                              name='<script>bad()</script>')
        report['signature']='keep'
        report['baselines']=[dict(task=1,name='older-1')]
        for i,finding in enumerate(report['findings'],1):
            finding.update(id=str(i),retestable=True)
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            health.write(out,report)
            self.assertEqual(json.loads((out/'health.json').read_text()),report)
            html=(out/'health.html').read_text()
            self.assertNotIn('<script>bad()',html)
            self.assertIn('older-1',html)
            self.assertIn('--ids 1,2 --dry-run',html)
            with (out/'体检明细.csv').open(encoding='utf-8-sig') as src:
                rows=list(csv.reader(src))
            self.assertEqual(len(rows),5)
            self.assertEqual(rows[1][1],"'=4+2")
            self.assertEqual(rows[-2][rows[0].index('异常编号')],'2')
            self.assertEqual(rows[-1][-2],"'@SUM(42)")
            book=load_workbook(out/'health.xlsx')
            self.assertEqual(book['异常项'].max_row,3)
            self.assertEqual(book['体检明细']['B2'].data_type,'s')
            book.close()
            (out/'health.json').unlink()
            (out/'health.json').symlink_to(out/'protected')
            with self.assertRaisesRegex(ValueError,'符号链接'):
                health.write(out,report)
            self.assertFalse((out/'protected').exists())
