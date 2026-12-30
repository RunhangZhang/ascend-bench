"""Offline Web result checks against real batch layout and authenticated routes."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import results
import runner
import webapp


class ResultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = webapp.Platform(self.root, {'8', '9'})

    def run_folder(self, id='web-02', group='native:8+9', version='9.0', value=100, status='PASS'):
        web = self.root/id
        batch = web/'batch-01'
        dest = batch/'001-h2d'/'20260101'
        dest.mkdir(parents=True)
        (web/'suite.yaml').write_text('tests: [{type: h2d, devices: [8, 9]}]')
        runner.save(web/'web.json', dict(name='H2D', devices=['8','9'], tasks=1, total=1))
        task = dict(id=1, type='h2d', name='性能', devices='8,9', path='001-h2d/20260101', status=status)
        runner.save(batch/'batch.json', dict(name='H2D', tasks=[task], status=status, acceptance=['待核对']))
        runner.save(dest/'task.json', dict(host='npu-a', args=dict(execution='auto', warmup=0, repeat=1),
                                           cann=dict(path='/cann', version=version)))
        runner.save(dest/'plan.json', [None, [1]])
        rows = [[1, 1, 'h2d', 'acl', 'bw', group, card, 4096, '带宽', value, 'GB/s', status,
                 '' if status=='PASS' else '失败', 'run.log'] for card in ['8', '9']]
        runner.save(dest/'rows.json', rows)
        (dest/'report.html').write_text('example')
        (batch/'batch.xlsx').touch()
        return dest

    def detail(self, **args):
        return results.handle(self.app, dict(action='detail', id='web-02', **args))

    def test_compare_and_reuse(self):
        self.run_folder(id='web-01', value=80)
        self.run_folder()
        with patch('runner.snapshot',side_effect=AssertionError), patch('subprocess.Popen',side_effect=AssertionError):
            self.assertEqual([i['id'] for i in results.handle(self.app, {})], ['web-02','web-01'])
            result = self.detail()
            self.assertEqual(result['meta']['实测方式'], '原生多卡')
            self.assertEqual(result['meta']['执行策略'], 'auto')
            self.assertEqual(result['baseline']['counts'], {'提升':2})
            self.assertEqual(result['rows'][0][-2], 25)
            self.assertEqual(result['files'], ['web-02/batch-01/batch.xlsx'])
            self.assertEqual(result['assessment'], ['待核对'])
            self.assertIn('devices',results.handle(self.app, dict(id='web-02',action='reuse'))['yaml'])
            self.assertEqual(self.detail(threshold=30)['baseline']['counts'], {'范围内':2})
            self.assertIsNone(self.app.child)

    def test_never_mix_strategies_and_versions(self):
        self.run_folder(id='web-01')
        self.run_folder(id='web-00', group='parallel:8+9', version='8.0')
        current = self.run_folder(group='parallel:8+9')
        runner.save(current/'routes.json', {'0':dict(method='parallel', rejected='native.log')})
        result = self.detail()
        self.assertEqual(result['meta']['实测方式'], '多进程并发')
        self.assertTrue(result['fallback'])
        self.assertIsNone(result['baseline'])

    def test_sampling_policy_must_match(self):
        dest = self.run_folder(id='web-01')
        self.run_folder()
        for warmup, repeat in [(2,1),(0,30)]:
            runner.save(dest/'task.json',dict(host='npu-a',args=dict(execution='auto',warmup=warmup,repeat=repeat),
                                               cann=dict(path='/cann',version='9.0')))
            self.assertIsNone(self.detail()['baseline'])

    def test_no_failed_baseline(self):
        self.run_folder(id='web-01')
        runner.save(self.root/'web-01'/'exit.json', dict(rc=1, state='失败'))
        self.run_folder()
        self.assertIsNone(self.detail()['baseline'])

    def test_diagnosis(self):
        self.run_folder(status='FAIL')
        (self.root/'web-02'/'console.log').write_text('x'*33000+' error')
        item = self.detail()
        self.assertEqual(item['state'], '失败')
        self.assertEqual(len(item['log']), 32000)
        self.assertEqual(item['issues'], ['失败'])
        self.assertFalse(item['rows'])

    def test_invalid_paths_and_threshold(self):
        dest = self.run_folder()
        for name in ('..','web-02/../web-02','web-02/suite.yaml','/etc/passwd',None):
            with self.assertRaises(ValueError):
                results.handle(self.app,dict(action='reuse',id=name))
        for args in [dict(index=4),dict(index=-1),dict(threshold='nan')]:
            with self.assertRaises(ValueError):
                self.detail(**args)
        web=self.root/'web-02'
        (web/'suite.yaml').unlink()
        (web/'suite.yaml').symlink_to(web/'web.json')
        with self.assertRaises(ValueError):
            results.handle(self.app,dict(action='reuse',id='web-02'))
        (dest/'rows.json').unlink()
        (dest/'rows.json').symlink_to(web/'web.json')
        with self.assertRaises(ValueError):
            self.detail()
        p=web/'batch-01'/'batch.json'
        runner.save(p,dict(tasks=[dict(path='../../web-01')]))
        with self.assertRaises(ValueError):
            self.detail()

    def test_authenticated_api(self):
        self.run_folder()
        server=webapp.server(self.app,0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)

        def request(path, body=None, cookie=''):
            client=http.client.HTTPConnection(*server.server_address, timeout=5)
            try:
                client.request('GET' if body is None else 'POST',path,
                               None if body is None else json.dumps(body),
                               {'Content-Type':'application/json','Cookie':cookie})
                response=client.getresponse()
                return response.status,response.getheader('Set-Cookie'),response.read()
            finally:
                client.close()

        self.assertEqual(request('/api/results',{})[0],401)
        cookie=request('/api/login',dict(token=self.app.token))[1].split(';')[0]
        code,_,data=request('/api/results',dict(action='detail', id='web-02'),cookie)
        self.assertEqual(code,200)
        self.assertEqual(json.loads(data)['rows'][0][11],100)
        for name in ['/results.js','/results.css']:
            self.assertEqual(request(name)[0],200)


if __name__=='__main__':
    unittest.main()
