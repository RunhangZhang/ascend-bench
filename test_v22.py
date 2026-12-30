import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import batch
import bench
import catalog
import diagnostics
import hardware
import suites
import webapp


class HardwareTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)
        ctx=patch.dict(os.environ,BENCH_PROFILES=str(self.path))
        ctx.start()
        self.addCleanup(ctx.stop)
        self.p=copy.deepcopy(hardware.EXAMPLE)
        self.p['groups']='0,1;2,3'

    def test_roundtrip(self):
        raw=hardware.workbook(self.p)
        hardware.save(raw)
        with self.assertRaises(ValueError):
            hardware.save(raw)
        cfg=hardware.attach(batch.load_config(batch.TEMPLATES/'quick.yaml'),self.p['name'])
        self.assertEqual(suites.read(suites.export(cfg))['profile'],self.p)
        self.assertEqual(hardware.load(self.p['name']),self.p)
        self.assertEqual(suites.select(cfg,[2])['profile'],self.p)

    def test_reject(self):
        for extra in [dict(name='../test'),dict(groups='1,1'),dict(groups='0,16'),dict(rules=[{}])]:
            with self.assertRaises(ValueError):
                hardware.check(dict(self.p,**extra))

    def test_matching(self):
        def match(group):
            return hardware.match(self.p,'p2p','urma','bw',group,'4096','单向','GB/s')
        r=dict(type='p2p',backend='urma',size='4KB',scope='same',unit='GB/s',expected=100,percent=90)
        self.p['rules']=[r,dict(r,scope='cross',expected=50)]
        self.assertEqual(match('0,1')[0],90)
        self.assertEqual(match('2,1')[0],45)
        self.assertEqual(match('8,9')[1],'仅采集')
        self.p['rules'].append(dict(r,size=4096,expected=200))
        self.assertEqual(match('1,0')[1],'规格冲突')

    def test_summary(self):
        state=dict(tasks=[dict(id=1,status='PASS',devices='8')])
        stats=[[],[1,'a','h2d','default','latency','8','8','4096','时延','ns',1,2100]]
        cfg=dict(tests=[dict(type='h2d')],profile=self.p)
        result,rows=suites.assess(cfg,state,stats)
        self.assertEqual(result[0][-1],'达标')
        self.assertEqual(rows[1][8],2200)
        stats.append(stats[1].copy())
        stats[2][7]='8192'
        self.assertEqual(suites.assess(cfg,state,stats)[0][0][-1],'部分仅采集')
        cfg['tests'][0].update(target=2000,unit='ns')
        self.assertEqual(suites.assess(cfg,state,stats)[0][0][-1],'未达标')

    def test_diagnostics(self):
        groups=diagnostics.grouped([('PASS','all_reduce_test','/x/all_reduce_test'),
            ('FAIL','broadcast_test','/x/broadcast_test'),('WARN','all_reduce_test 直接依赖','lib')])
        self.assertEqual(len(groups),1)
        self.assertEqual(groups[0]['status'],'FAIL')
        self.assertEqual(groups[0]['count'],'1/2 算子')

    def test_inventory(self):
        with patch('runner.snapshot',return_value='| 0 | Ascend | OK |\n| 1 | Ascend | OK |'),patch('subprocess.run',side_effect=OSError):
            self.assertEqual(hardware.inventory()['matrix'][1][2],'未知')
            self.assertEqual(hardware.inventory(self.p)['matrix'][1][2],'同组')

    def test_shell_recommend(self):
        with patch('builtins.input',side_effect=['','','','8']),patch('batch.cli') as call:
            catalog.quick(bench)
            self.assertTrue(call.called)

    def test_web(self):
        import yaml
        hardware.save(yaml.safe_dump(self.p,allow_unicode=True).encode())
        ui=webapp.Platform(self.path,{'8'})
        result=ui.suite(dict(yaml=ui.templates['quick'],indices=[1],devices='8',profile=self.p['name']))
        self.assertIn('2200 ns',ui.plan(result['yaml'])['commands'])
        self.assertFalse(ui.plan(result['yaml'])['issues'])
        self.assertNotIn('ubmem',','.join(ui.templates))

    def test_all_split_commands(self):
        import argparse
        for name in ('ascend-dmi','ascend-dmi-ub'):
            binary=self.path/name
            binary.write_text('#!/bin/sh\nexit 99\n')
            binary.chmod(0o700)
        options=argparse.Namespace(dry_run=True,devices=None,developer=True)
        count=0
        with patch.dict(os.environ,BENCH_DMI_DIR=str(self.path)),patch('subprocess.run',side_effect=AssertionError):
            for file in batch.TEMPLATES.rglob('*.yaml'):
                if not file.stem.startswith(('p2p_urma_','p2p_ubmem_','h2d_','d2h_')):
                    continue
                kind,backend,metric,scope=file.stem.split('_')
                count+=1
                cfg=batch.load_config(file)
                ids='8' if scope=='single' else '8,9'
                selected=suites.select(cfg,[1],ids)
                _,plan=batch.prepare(selected,options,bench)
                args,jobs,row=plan[0]
                groups={'matrix':['8,9','9,8'],'each':['8','9']}.get(scope,[ids])
                self.assertEqual([job[3] for job in jobs],groups)
                self.assertEqual((args.warmup,args.repeat,row['planned']),(2,5,len(groups)*5))
                for job in jobs:
                    cmd=job[5]
                    self.assertEqual(Path(cmd[0]).name,'ascend-dmi-ub' if backend=='ubmem' else 'ascend-dmi')
                    self.assertEqual(cmd[1:4],['--bw' if metric=='bw' else '-l','-t',kind])
                    self.assertEqual(cmd[-1],'-q')
                    if kind=='p2p':
                        src,dst=job[3].split(',')
                        self.assertEqual(cmd[4:8],['--ds',src,'--dd',dst])
                        self.assertEqual(cmd[-3:-1],['-fmt','json'])
                    else:
                        self.assertEqual(cmd[4:6],['-d',job[3]])
                    if backend=='acl':
                        self.assertNotIn('-s',cmd)
                    else:
                        z='4194304' if backend=='urma' and metric=='bw' else '4096'
                        self.assertEqual(cmd[cmd.index('-s')+1],z)
                    ms='UBMemory' if backend=='ubmem' and metric=='bw' else 'URMA' if backend=='urma' and metric=='latency' else None
                    self.assertEqual(cmd[cmd.index('--ms')+1] if '--ms' in cmd else None,ms)
        self.assertEqual(count,20)

    def test_editor_match(self):
        items=hardware.presets()
        self.assertEqual(len(items),11)
        self.assertEqual(len(hardware.presets(True)),14)
        values={key:dict(expected=100,percent=90) for key in items}
        p=hardware.save_baselines(dict(name='样机',cards=16,nodes=1,values=values))
        self.assertEqual(hardware.load('样机'),p)
        for k,b,m,g,z,item,u in [
                ('p2p','urma','bw','1,0','4194304','单向','GB/s'),
                ('h2d','acl','bw','8','33554432','带宽','GB/s'),
                ('d2h','default','latency','8','4096','时延','ns'),
                ('flops','compute','flops','8','fp16','算力','TFLOPS'),
                ('hccl','ccu_sched','all_reduce','16P fp32','4096','时延','us')]:
            self.assertEqual(hardware.match(p,k,b,m,g,z,item,u),(90,'规格库'))
        self.assertEqual(hardware.match(p,'h2d','acl','bw','8','4096','带宽','GB/s')[1],'仅采集')

    def test_editor_preserves_profiles(self):
        custom=dict(type='h2d',size='8KB',unit='ns',expected=300)
        private=dict(hardware.presets(True)['ubmem_lat']['rule'],expected=333)
        self.p['rules'].extend([custom,private])
        hardware.store_profile(self.p,replace=False)
        values=dict(fp16=dict(expected=400,percent=95))
        body=dict(original=self.p,name=self.p['name'],cards=16,nodes=1,groups=self.p['groups'],values=values)
        with self.assertRaises(ValueError):
            hardware.save_baselines(body)
        saved=hardware.save_baselines(dict(body,replace=True))
        self.assertEqual(hardware.editable(saved),(values,[custom,private]))
        self.assertEqual(saved['groups'],self.p['groups'])
        with self.assertRaisesRegex(ValueError,'变更'):
            hardware.save_baselines(dict(body,replace=True))

    def test_editor_rejects_invalid(self):
        for values in [{},dict(fp16=dict(expected=0)),dict(fp16=dict(expected=1,percent=-5)),
                       dict(ubmem_lat=dict(expected=10)),dict(bad=dict(expected=1))]:
            with self.assertRaises(ValueError):
                hardware.save_baselines(dict(name='demo',cards=16,nodes=1,values=values))
        self.assertEqual(hardware.names(),[])
