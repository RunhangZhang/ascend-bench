"""Offline exercises for the device-list route, using real subprocesses and fake tools."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import acceptance
import bench
import dispatch
import galaxy
import insights
import runner
import webapp

IDS='8,9,10,11'
FREE=''.join(f'| {d} | Ascend | OK |\nNo running processes found in NPU {d}\n' for d in IDS.split(','))
DENIED="Failed to check 'device' option, the value of device is invalid."
MOCK="""#!/bin/sh
echo "$5" >> "$BENCH_DMI_DIR/calls"
case "$5" in
  *,*)
    case "$STUB_LIST" in
      reject) echo "Failed to check 'device' option, the value of device is invalid." >&2; exit 1;;
      busy) echo 'device busy' >&2; exit 1;;
      bad) echo '{}'; exit 0;;
      partial) echo '{"Latency":[{"device_id":"8","latency":"120 ns"}]}'; exit 0;;
    esac
    echo '{"Latency":[{"device_id":"11","latency":"111 ns"},{"device_id":"9","latency":"109 ns"},{"device_id":"10","latency":"110 ns"},{"device_id":"8","latency":"108 ns"}]}'
    ;;
  *)
    sleep 0.10
    if [ "$5" = 9 ] && [ -e "$BENCH_DMI_DIR/fail" ]; then exit 1; fi
    printf '{"Latency":[{"device_id":"%s","latency":"%s ns"}]}' "$5" "$((200+$5))"
    ;;
esac
"""


class NativeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.calls=self.root/'calls'
        for name,program in [('ascend-dmi',MOCK),('ascend-dmi-ub',MOCK),('npu-smi',"#!/bin/sh\necho '"+FREE+"'")]:
            path=self.root/name
            path.write_text(program)
            path.chmod(0o700)
        env=patch.dict(os.environ,BENCH_DMI_DIR=str(self.root),PATH=str(self.root)+':'+os.environ['PATH'],STUB_LIST='accept')
        env.start()
        self.addCleanup(env.stop)
        self.config=dict(tests=[dict(type='h2d',metric='latency',size='4KB',devices=IDS)])

    def launch(self,mode='auto',repeat=1,warmup=0):
        args=bench.parser_for_tests().parse_args(['h2d','--metric','latency','--size','4KB','--devices',IDS,
             '--execution',mode,'--yes','--output',str(self.root/'runs'),'--repeat',str(repeat),'--warmup',str(warmup)])
        runner.run(args,bench.plan,bench.parse,bench.report)
        return max((self.root/'runs').iterdir())

    def test_plan(self):
        for flags in ('h2d --backend acl --metric bw','d2h --metric latency --size 4KB',
                      'flops --precision fp16','h2d --backend ubmem --developer --metric bw --size 4KB'):
            a=bench.parser_for_tests().parse_args(flags.split()+['--devices',IDS])
            jobs=bench.plan(a)
            self.assertEqual(len(jobs),1)
            cmd=jobs[0][5]
            self.assertEqual(cmd[cmd.index('-d')+1],IDS)
            a.execution='parallel'
            self.assertEqual(dispatch.singles(jobs[0]),bench.plan(a))
            self.assertEqual(dispatch.waves(a,bench.plan(a)),[[0,1,2,3]])

    def test_web(self):
        ui=webapp.Platform(self.root,set(IDS.split(',')))
        preview=ui.prepare(json.dumps(self.config))
        self.assertFalse(preview['issues'])
        self.assertIn('-d '+IDS,preview['commands'])
        self.assertIn('改用多进程',preview['commands'])
        self.assertNotIn('-d all',preview['commands'])
        self.assertEqual(set(preview['devices']),set(IDS.split(',')))
        self.assertFalse(self.calls.exists())

    def test_native(self):
        out=self.launch(warmup=1,repeat=2)
        self.assertEqual(self.calls.read_text().splitlines(),[IDS]*3)
        data=insights.load(out)
        self.assertEqual([r[9] for r in data['rows']],[108,109,110,111]*2)
        self.assertEqual({r[5] for r in data['rows']},{'native:8+9+10+11'})
        self.assertEqual(insights.counts(data),(2,0,0))
        rows=dispatch.summary(data['rows'])
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[1][8],1)
        self.assertEqual(rows[1][-3:],['原生多卡',None,None])

    def test_fallback(self):
        os.environ['STUB_LIST']='reject'
        out=self.launch(warmup=1,repeat=3)
        calls=self.calls.read_text().splitlines()
        self.assertEqual(calls[0],IDS)
        self.assertCountEqual(calls[1:],IDS.split(',')*4)
        data=insights.load(out)
        self.assertEqual(insights.counts(data),(3,0,0))
        self.assertEqual(len(data['rows']),12)
        self.assertTrue(all(r[5]=='parallel:8+9+10+11' for r in data['rows']))
        self.assertTrue(all(r[-1]>0 for r in dispatch.summary(data['rows'],data['times'])[1:]))
        route=next(iter(insights.read(out/'routes.json').values()))
        self.assertEqual(route['method'],'parallel')
        self.assertIn(DENIED,(out/route['rejected']).with_suffix('.err').read_text())
        ctx,_,_=acceptance.prepare(self.config,[],'test',bench)
        acceptance.write(ctx,self.root/'accepted',out)
        tables=insights.read(self.root/'accepted/acceptance.json')['tables']
        self.assertEqual(len(tables['缺失项']),1)
        self.assertEqual(len(tables['并发统计']),4)
        self.assertEqual({r[-1] for r in tables['性能验收'][1:]},{'多进程并发'})
        self.config['tests'][0]['repeat']=4
        _,todo,_=acceptance.prepare(self.config,acceptance.collect([out]),'missing',bench)
        self.assertEqual(todo['tests'][0]['execution'],'parallel')
        self.assertEqual(todo['tests'][0]['repeat'],1)

    def test_recheck_before_fallback(self):
        os.environ['STUB_LIST']='reject'
        with patch('runner.snapshot',side_effect=[FREE,FREE,FREE+'| 11 | 12 | busy |']),self.assertRaises(SystemExit) as err:
            self.launch()
        self.assertEqual(err.exception.code,2)
        self.assertEqual(self.calls.read_text().splitlines(),[IDS])
        out=next((self.root/'runs').iterdir())
        a=bench.parser_for_tests().parse_args(['resume',str(out),'--yes'])
        runner.run(a,bench.plan,bench.parse,bench.report)
        self.assertCountEqual(self.calls.read_text().splitlines(),[IDS]+IDS.split(','))

    def test_retry_keeps_route(self):
        os.environ['STUB_LIST']='reject'
        fail=self.root/'fail'
        fail.touch()
        with self.assertRaises(SystemExit):
            self.launch()
        out=next((self.root/'runs').iterdir())
        self.assertEqual(insights.counts(insights.load(out)),(0,1,0))
        fail.unlink()
        os.environ['STUB_LIST']='accept'
        a=bench.parser_for_tests().parse_args(['retry',str(out),'--yes'])
        runner.run(a,bench.plan,bench.parse,bench.report)
        self.assertEqual(insights.counts(insights.load(out)),(1,0,0))
        self.assertCountEqual(self.calls.read_text().splitlines(),[IDS]+IDS.split(',')*2)

    def test_no_silent_retry(self):
        for status in ('busy','bad','partial','reject'):
            os.environ['STUB_LIST']=status
            with self.subTest(status=status),self.assertRaises(SystemExit):
                self.launch('native' if status=='reject' else 'auto')
        self.assertEqual(self.calls.read_text().splitlines(),[IDS]*4)
        for msg in ['device invalid','device busy','permission denied','timeout','unsupported size',
                    'Usage: device list not supported',DENIED+'\ndevice busy',
                    'device list 8,9,10,11: unsupported size','invalid size for multiple devices']:
            self.assertFalse(dispatch.unsupported(1,msg))
        for msg in ['device list not supported','Multi-device mode is not supported',
                    'Multiple devices are not supported','unsupported device list','不支持多卡']:
            self.assertTrue(dispatch.unsupported(1,msg),msg)
        self.assertFalse(dispatch.unsupported(124,DENIED))
        self.assertTrue(dispatch.unsupported(1,DENIED+'\nUsage: ascend-dmi --timeout'))
        for partial in ('Device 8: Ascend','8 1024 5 32','{"Latency":[]}'):
            self.assertFalse(dispatch.unsupported(0,partial+'\n'+DENIED))

    def test_methods_stay_separate(self):
        dirs=[self.launch(mode) for mode in ('serial','native','parallel')]
        records=acceptance.collect(dirs)
        data,_=acceptance.index(records)
        self.assertEqual(len(data),12)
        for key in ('native:8+9+10+11','parallel:8+9+10+11','8'):
            self.assertEqual(sum(1 for k in data if k[3]==key and k[4]=='8'),1)
        self.assertTrue(all(r[-2] is None for r in insights.compare(insights.load(dirs[1]),insights.load(dirs[2]),5)))
        ctx,_,_=acceptance.prepare(self.config,records,'merge',bench)
        self.assertEqual(len(ctx['targets']),8)
        self.config['tests'][0].update(execution='native',repeat=2)
        _,todo,_=acceptance.prepare(self.config,records,'missing',bench)
        self.assertEqual(todo['tests'][0]['repeat'],1)
        self.assertEqual(todo['tests'][0]['execution'],'native')

    def test_legacy_resume(self):
        # Simulate a V2.5.1 auto plan with separate single-card commands.
        out=self.launch('parallel')
        meta=insights.read(out/'task.json')
        meta.pop('scheduler')
        meta['args']['execution']='auto'
        runner.save(out/'task.json',meta)
        for state in (out/'state').glob('*.json'):
            state.unlink()
        self.calls.unlink()
        a=bench.parser_for_tests().parse_args(['resume',str(out),'--yes'])
        runner.run(a,bench.plan,bench.parse,bench.report)
        self.assertCountEqual(self.calls.read_text().splitlines(),IDS.split(','))
        self.assertEqual({r[5] for r in insights.load(out)['rows']},{'parallel:8+9+10+11'})

    def test_forced_native_target_cannot_be_filled_by_fallback(self):
        os.environ['STUB_LIST']='reject'
        out=self.launch()
        self.config['tests'].append(dict(self.config['tests'][0],execution='native'))
        ctx,_,_=acceptance.prepare(self.config,[],'test',bench)
        acceptance.write(ctx,self.root/'accepted',out)
        tables=insights.read(self.root/'accepted/acceptance.json')['tables']
        self.assertEqual(len(tables['性能验收']),9)
        self.assertEqual(len(tables['缺失项']),5)
        self.assertEqual({r[3] for r in tables['缺失项'][1:]},{'native:8+9+10+11'})

    def test_native_route_stays_pinned(self):
        out=self.launch()
        (out/'state'/'0.json').unlink()
        os.environ['STUB_LIST']='reject'
        a=bench.parser_for_tests().parse_args(['resume',str(out),'--yes'])
        with self.assertRaises(SystemExit):
            runner.run(a,bench.plan,bench.parse,bench.report)
        self.assertEqual(self.calls.read_text().splitlines(),[IDS,IDS])
        self.assertEqual(insights.counts(insights.load(out)),(0,1,0))

    def test_cap_and_single_remainder(self):
        a=bench.parser_for_tests().parse_args(
            ['d2h','--devices',IDS,'--backend','acl','--metric','bw','--concurrency','3'])
        jobs=bench.plan(a)
        self.assertEqual([j[3] for j in jobs],['8,9,10','11'])
        self.assertEqual(dispatch.scopes(a,jobs),{0:'native:8+9+10'})
        self.assertNotIn('多进程',dispatch.preview(a,jobs[1]))
        a.execution='native'
        self.assertEqual([j[3] for j in bench.plan(a)],[IDS])

    def test_native_parsers(self):
        job=('h2d','acl','bw','8,9','ladder')
        raw='Device 9: Ascend\n4096 5 32.0 128\nDevice 8: Ascend\n4096 5 30.0 140'
        self.assertEqual([r[0] for r in bench.parse(job,raw)],['9','8'])
        self.assertEqual(len(bench.parse(('d2h','ubmem','bw','8,9',512),'8 512 5 21\n9 512 5 22')),2)
        with self.assertRaises(ValueError):
            bench.parse(job,raw+'\n8192 5 60 123')
        flops=('flops','compute','flops','8,9','fp16')
        values=[dict(device_id=i,tflops_fp16=i*10) for i in (9,8)]
        self.assertEqual([r[3] for r in bench.parse(flops,json.dumps(dict(computing_power=values)))],[80,90])
        for invalid in [values[:1],values*2,[dict(device_id=i,tops_int8=10) for i in (8,9)]]:
            with self.assertRaises(ValueError):
                bench.parse(flops,json.dumps(invalid))

    def test_bandwidth_sources(self):
        values={}
        for i in ('0','1'):
            for group,bw in [(i,50),('native:0+1',40),('parallel:0+1',30)]:
                values['h2d','acl','bw',group,i,'4096','带宽','GB/s']=bw
        self.assertEqual(sorted(r[-1] for r in dispatch.retention(values)[1:]),[60,80])
        table={1:dict(A='拓扑',B='设备ID',C='大小(B)',D='带宽(GB/s)'),
               2:dict(A='2卡 同die (0,1)',B='0',C='4096')}
        self.assertEqual(list(galaxy.mapped('H2D阶梯',table,values)),[(2,'D','多种并发方式，未写入')])
        partial={k:v for k,v in values.items() if (k[3],k[4]) in [('native:0+1','0'),('parallel:0+1','1')]}
        self.assertEqual(list(galaxy.mapped('H2D阶梯',table,partial)),[(2,'D','多种并发方式，未写入')])
        self.assertEqual(list(galaxy.mapped('H2D阶梯',table,{k:v for k,v in values.items() if k[3]!='parallel:0+1'})),[(2,'D',40)])
