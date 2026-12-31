import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import runner
import hccl
import webapp

FREE='| 8 | Ascend | OK |\nNo running processes found in NPU 8'
YAML='settings: {devices: [8]}\ntests: [{type: h2d, metric: latency, size: 4KB}]'


class WebTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.app=webapp.Platform(self.root,{'8'})

    def test_preview(self):
        with patch('subprocess.Popen',side_effect=AssertionError):
            self.assertEqual(self.app.prepare(YAML)['total'],1)
            with self.assertRaises(ValueError):
                self.app.prepare('tests: [{type: shell}]')
            denied=self.app.prepare(YAML.replace('[8]','[0]'))
            self.assertTrue(denied['issues'])
            with self.assertRaises(ValueError):
                self.app.start(dict(ticket=denied['ticket'],confirm=True))

    def test_scope(self):
        self.assertEqual(webapp.cardset('0,9'),{'0','9'})
        with self.assertRaises(ValueError):
            webapp.cardset('0,0')
        readonly=webapp.Platform(self.root,set())
        self.assertTrue(readonly.prepare(YAML)['issues'])
        full=webapp.Platform(self.root,set(map(str,range(16))))
        self.assertTrue(full.prepare(full.templates['hccl_32p'])['issues'])

    def test_confirmation_and_busy(self):
        plan=self.app.prepare(YAML)
        with self.assertRaises(ValueError):
            self.app.start(dict(ticket=plan['ticket']))
        with patch('runner.snapshot',return_value=FREE+'\n| 8 | 90 | test |'),patch('subprocess.Popen',side_effect=AssertionError):
            with self.assertRaises(ValueError):
                self.app.start(dict(ticket=plan['ticket'],confirm=True))

    def test_all_is_an_allowlist(self):
        self.assertEqual(webapp.cardset('all'),set(map(str,range(16))))
        self.assertEqual(webapp.cardset(''),set())
        for invalid in ('all,8','8,all','16','-1','1,1'):
            with self.assertRaises(ValueError):
                webapp.cardset(invalid)
        ui=webapp.Platform(self.root,webapp.cardset('all'))
        text=FREE+'\n| 9 | Ascend | OK |\n| 9 | 42 | task |'
        with patch('runner.snapshot',return_value=text):
            self.assertEqual([c['id'] for c in ui.monitor()['cards'] if c['allowed'] and c['idle']],['8'])

    def test_reuse_cards_and_export(self):
        import base64
        import suites
        ui=webapp.Platform(self.root,{'8','9'})
        data=ui.suite(dict(yaml=ui.templates['p2p_urma_latency_pair'],
                           selection=['9','8'],export=True))
        self.assertEqual(suites.read(base64.b64decode(data['file']))['tests'][0]['pair'],'9,8')
        plan=ui.prepare(data['yaml'])
        self.assertIn('--ds 9 --dd 8',plan['commands'])
        self.assertIn('9 → 8',plan['commands'])
        batch=ui.suite(dict(yaml=ui.templates['quick'],selection=['8','9']))
        self.assertEqual([r['devices'] for r in batch['rows']],['8,9','8,9'])
        self.assertEqual(ui.plan(batch['yaml'])['total'],2)
        self.assertIn('-d 8,9 ',ui.plan(batch['yaml'])['commands'])
        matrix=ui.suite(dict(yaml=ui.templates['p2p_urma_bw_matrix'],selection=['8','9']))
        self.assertEqual(ui.plan(matrix['yaml'])['total'],10)
        self.assertNotIn('8,9',ui.templates['quick'])

    def test_reuse_invalid(self):
        ui=webapp.Platform(self.root,{'8','9'})
        for key,ids in [('quick',[]),('quick',['8','8']),('quick',['7']),('quick','8'),
                        ('p2p_urma_bw_pair',['8']),('p2p_urma_bw_matrix',['8']),
                        ('hccl_pair',['9','8']),('hccl_pair',['8']),('hccl_16p',['8','9']),
                        ('hccl_32p',['8','9'])]:
            with self.subTest(key=key,ids=ids),self.assertRaises(ValueError):
                ui.suite(dict(yaml=ui.templates[key],selection=ids))

    def test_all_never_bypasses_live_recheck(self):
        ui=webapp.Platform(self.root,webapp.cardset('all'))
        with patch('runner.snapshot',side_effect=[FREE,FREE+'\n| 8 | 42 | task |']),patch('subprocess.Popen') as launch:
            self.assertTrue(ui.monitor()['cards'][0]['idle'])
            data=ui.suite(dict(yaml=ui.templates['quick'],selection=['8']))
            ticket=ui.prepare(data['yaml'])['ticket']
            with self.assertRaisesRegex(ValueError,'未启动'):
                ui.start(dict(ticket=ticket,confirm=True))
            launch.assert_not_called()

    @patch('environment.issue',return_value='')
    def test_control(self, _issue):
        with patch('runner.snapshot',return_value=FREE),patch('subprocess.Popen') as launch:
            launch.return_value.poll.return_value=None
            ticket=self.app.prepare(YAML)['ticket']
            status=self.app.start(dict(ticket=ticket,confirm=True))
            self.assertEqual(launch.call_args.kwargs['env']['ASCEND_BENCH_SCOPE'],'8')
            with self.assertRaises(ValueError):
                self.app.start(dict(ticket=ticket,confirm=True))
            with self.assertRaises(ValueError):
                self.app.control('pause','foreign')
            for action,state in [('pause','等待暂停'),('resume','运行中'),('stop','等待停止')]:
                self.assertEqual(self.app.control(action,status['id'])['state'],state)
            with self.assertRaises(ValueError):
                self.app.control('resume',status['id'])

    def test_checkpoint(self):
        path=self.root/'signal'
        with patch.dict(os.environ,ASCEND_BENCH_CONTROL=str(path),ASCEND_BENCH_SCOPE='8'):
            with self.assertRaises(ValueError):
                runner.checkpoint(['0'])
            path.write_text('pause')
            with patch('runner.time.sleep',side_effect=lambda _:path.write_text('run')):
                runner.checkpoint(['8'])
            self.assertFalse((self.root/'paused').exists())
            path.write_text('stop')
            with self.assertRaises(KeyboardInterrupt):
                runner.checkpoint(['8'])

    def test_history_compare(self):
        for i,v in enumerate([100,110]):
            folder=self.root/str(i)
            folder.mkdir()
            (folder/'report.html').write_text('ok')
            rows=[[1,1,'h2d','default','latency','8','8',4096,'时延',v,'ns','PASS','','log']]
            (folder/'rows.json').write_text(json.dumps(rows))
        self.assertEqual(len(self.app.history()),2)
        report=self.app.compare(dict(base='0/report.html',current='1/report.html'))
        self.assertIn('劣化',(self.root/report['path']).read_text())
        (self.root/'link.html').symlink_to(self.root/'0/report.html')
        for target in ['../report.html','link.html','/etc/passwd']:
            with self.assertRaises(ValueError):
                webapp.existing(self.root,target)

    def test_http(self):
        server=webapp.server(self.app,0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)
        self.assertEqual(server.server_address[0],'127.0.0.1')
        def request(url,body=None,**headers):
            conn=http.client.HTTPConnection(*server.server_address,timeout=3)
            try:
                conn.request('GET' if body is None else 'POST',url,None if body is None else json.dumps(body),
                             {'Content-Type':'application/json',**headers})
                response=conn.getresponse()
                return response.status,response.getheader('Set-Cookie'),response.read()
            finally:
                conn.close()
        self.assertEqual(request('/api/info')[0],401)
        self.assertEqual(request('/',Host='untrusted.invalid')[0],403)
        self.assertEqual(request('/api/login',dict(token='wrong'))[0],401)
        cookie=request('/api/login',dict(token=self.app.token))[1].split(';')[0]
        self.assertEqual(request('/api/preview',dict(yaml=YAML),Cookie=cookie,Origin='http://other.invalid')[0],403)
        self.assertEqual(request('/api/preview',dict(yaml=YAML),Cookie=cookie)[0],200)
        self.assertEqual(request('/files/../report.html',Cookie=cookie)[0],400)
        self.assertEqual(request('/app.js')[0],200)
        self.assertEqual(request('/hccl.js')[0],200)
        self.assertEqual(request('/hccl.css')[0],200)
        info=json.loads(request('/api/info',Cookie=cookie)[2])
        self.assertEqual(info['hccl'],dict(ops=hccl.OPS,modes=hccl.MODES,sizes=hccl.sizes('all')))
        self.assertEqual(set(info['operations']),set(hccl.OPS))
