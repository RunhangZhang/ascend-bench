import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl
import acceptance as ac
import batch
import bench
import galaxy
import webapp


def sample(v=100,kind='h2d',card='8'):
    return [1,1,kind,'default','latency',card,card,4096,'时延',v,'ns','PASS','','1.log']


def workbook():
    book=openpyxl.Workbook()
    ws=book.active
    ws.title='实测-H2D阶梯'
    ws.append(['拓扑','设备ID','大小(B)','带宽(GB/s)'])
    for old in (None,9,'=1+2'):
        ws.append(['单卡 d0',0,4096,old])
    ws.append(['2卡 同die (0,1)',0,4096,None])
    ws=book.create_sheet('超内HCCL性能')
    ws.append(['卡数','算子','展开方式','数据量(B)','平均耗时(us)','算法带宽(GB/s)','校验结果'])
    ws.append(['32P','all_reduce','default',4096,10,20,'success'])
    buf=io.BytesIO()
    book.save(buf)
    return buf.getvalue()


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.quick=batch.load_config(batch.TEMPLATES/'quick.yaml')
        self.quick['settings']['devices']=[8]
        self.p=self.make('a',[sample()])

    def make(self,name,rows):
        p=self.root/name
        p.mkdir()
        (p/'rows.json').write_text(json.dumps(rows))
        return p

    def test_merge(self):
        failed=sample()
        failed[11]='FAIL'
        other=self.make('b',[sample(200),failed])
        records=ac.collect([self.p,self.p/'rows.json',other])
        self.assertEqual(len(records),2)
        ctx,todo,note=ac.prepare(self.quick,records,'merge',bench)
        self.assertIsNone(todo)
        out=self.root/'report'
        ac.write(ctx,out)
        tables=json.loads((out/'acceptance.json').read_text())['tables']
        self.assertEqual(len(tables['缺失项']),2)
        self.assertIn([2,150], [r[8:10] for r in tables['性能验收'][1:]])
        self.assertEqual(tables['数据来源'][-1][-1],1)
        self.assertTrue((out/'report.html').is_file())
        self.assertEqual(openpyxl.load_workbook(out/'acceptance.xlsx').sheetnames,['验收概览','性能验收','缺失项','数据来源'])

    def test_missing(self):
        records=ac.collect([self.p])
        _,todo,_=ac.prepare(self.quick,records,'missing',bench)
        self.assertEqual([t['type'] for t in todo['tests']],['d2h'])
        self.quick['settings']['repeat']=3
        _,todo,_=ac.prepare(self.quick,records,'missing',bench)
        self.assertEqual([t['repeat'] for t in todo['tests']],[2,3])

    def test_matrix(self):
        r=[1,1,'p2p','urma','latency','8,9','8,9',4096,'时延',90,'ns','PASS','','x']
        cfg=dict(tests=[dict(type='matrix',devices=[8,9],backend='urma',metric='latency',size='4KB')])
        _,todo,_=ac.prepare(cfg,ac.collect([self.make('pair',[r])]),'missing',bench)
        self.assertEqual([t['pair'] for t in todo['tests']],['9,8'])

    def test_hccl(self):
        cfg=dict(tests=[dict(type='hccl',ranks=16,mode='aiv',size='4KB:8KB')])
        rows=[[1,1,'hccl','aiv','all_reduce','16P fp32','16P fp32',4096,item,10,u,'PASS','','log']
              for item,u in [('时延','us'),('算法带宽','GB/s')]]
        _,todo,_=ac.prepare(cfg,ac.collect([self.make('hccl',rows)]),'missing',bench)
        self.assertEqual(todo['tests'][0]['size'],'8192')
        self.assertEqual(len(todo['tests']),1)

    def test_guard(self):
        with self.assertRaises(ValueError):
            ac.prepare(self.quick,[],'missing',bench)
        with self.assertRaises(ValueError):
            ac.prepare(dict(settings={'devices':'auto'},tests=self.quick['tests']),[],'test',bench)
        records=ac.collect([self.p])
        records[0]['host']='offline-other-host'
        with self.assertRaises(ValueError):
            ac.prepare(self.quick,records,'missing',bench)
        with self.assertRaises(ValueError):
            galaxy.fill(b'bad',{})

    def test_template(self):
        data={('h2d','acl','bw','0','0','4096','带宽','GB/s'):30}
        for item,u in [('时延','us'),('算法带宽','GB/s')]:
            data[('hccl','aiv','all_reduce','32P fp32','32P fp32','4096',item,u)]=11
        original=workbook()
        for overwrite in (False,True):
            filled,log=galaxy.fill(original,data,overwrite)
            book=openpyxl.load_workbook(io.BytesIO(filled))
            sheet=book.active
            self.assertEqual(sheet['D2'].value,30)
            self.assertEqual(sheet['D3'].value,30 if overwrite else 9)
            self.assertEqual(sheet['D4'].value,'=1+2')
            self.assertIsNone(sheet['D5'].value)
            self.assertEqual(book.worksheets[1]['E3'].value,11)
            self.assertIn('保留公式',[r[-1] for r in log])

    def test_cli(self):
        calls=[]
        def invoke(cmd,**kw):
            calls.append(cmd)
            kw['stdout'].write('{"Latency":[{"latency":"200 ns"}]}')
            return subprocess.CompletedProcess(cmd,0)
        with patch('runner.snapshot',return_value='| 8 | Ascend | OK |\nNo running processes found in NPU 8'),patch('shutil.which',return_value='tool'),patch('subprocess.run',invoke):
            ac.cli([str(batch.TEMPLATES/'quick.yaml'),'--action','missing','--history',str(self.p),'--devices','8',
                    '--yes','--output',str(self.root)],bench)
        self.assertEqual(len(calls),1)
        self.assertIn('d2h',calls[0])
        result=next(self.root.glob('batch-*/acceptance/acceptance.json'))
        self.assertEqual(len(json.loads(result.read_text())['tables']['缺失项']),1)

    def test_web(self):
        ui=webapp.Platform(self.root,set())
        src=ui.sources()[0]['path']
        with patch('subprocess.Popen',side_effect=AssertionError):
            result=ui.acceptance(dict(action='merge',history=[src]))
            self.assertTrue(any(x.endswith('acceptance.xlsx') for x in result['files']))
            plan=ui.acceptance(dict(action='missing',history=[src],yaml=ui.templates['quick']))['plan']
            self.assertTrue(plan['issues'])
            with self.assertRaises(ValueError):
                ui.start(dict(ticket=plan['ticket'],confirm=True))
            with self.assertRaises(ValueError):
                ui.acceptance(dict(action='merge',history=['../rows.json']))

    def test_complete_no_hardware(self):
        records=ac.collect([self.p,self.make('d2h',[sample(kind='d2h')])])
        with patch('runner.snapshot',side_effect=AssertionError),patch('subprocess.Popen',side_effect=AssertionError):
            ctx,todo,_=ac.prepare(self.quick,records,'missing',bench)
            self.assertIsNone(todo)
            ac.write(ctx,self.root/'finished')

    def test_reject_mixed_sources(self):
        records=ac.collect([self.p,self.make('other',[sample(300)])])
        records[0]['host']='a'
        records[1]['host']='b'
        with self.assertRaisesRegex(ValueError,'不同主机'):
            ac.prepare(None,records,'merge',bench)

    def test_p2p_ambiguity(self):
        rows={62:{'A':'OS内URMA P2P'},64:{'A':'4K'}}
        data={('p2p','urma','bw',g,g,'4096','单向','GB/s'):v for g,v in [('0,1',9),('1,0',3)]}
        self.assertEqual(list(galaxy.mapped('性能规格数据',rows,data)),[(64,'B','多卡对，未写入')])
        with self.assertRaises(ValueError):
            ac.prepare(None,ac.collect([self.p]),'merge',bench,pair='9,9')

    def test_web_full_then_partial(self):
        app=webapp.Platform(self.root,{'8'})
        payload=dict(yaml=app.templates['quick'],selection=['8'],action='test')
        plan=app.acceptance(payload)['plan']
        self.assertEqual(plan['total'],2)
        payload.update(action='missing',history=['a/rows.json'])
        plan=app.acceptance(payload)['plan']
        self.assertEqual(plan['total'],1)
        self.assertIn('-t d2h',plan['commands'])
        with patch('runner.snapshot',return_value='| 8 | Ascend | OK |\n| 8 | 42 | busy |'),patch('subprocess.Popen') as call:
            with self.assertRaisesRegex(ValueError,'未启动'):
                app.start(dict(ticket=plan['ticket'],confirm=True))
            call.assert_not_called()
