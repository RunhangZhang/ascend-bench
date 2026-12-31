"""V3.1 edition selection and environment diagnosis, without a device or Toolbox."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import diagnostics
import environment as env


class EditionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.standard = self.root / env.STANDARD
        self.ub = self.root / env.UB
        context = patch.dict(os.environ, BENCH_DMI_DIR=str(self.root), BENCH_CANN_HOME=str(self.root))
        context.start()
        self.addCleanup(context.stop)

    @staticmethod
    def install(*files):
        for path in files:
            path.write_text('#!/bin/sh\nexit 88\n')
            path.chmod(0o700)

    def test_discovery_never_invokes_binaries(self):
        with patch('subprocess.Popen', side_effect=AssertionError):
            empty = env.capabilities()
            self.assertFalse(empty['standard'] or empty['ub'])
            self.assertEqual(empty['edition'], 'enhanced')
            self.install(self.standard)
            caps = json.loads(json.dumps(env.capabilities()))
            self.assertEqual(caps['edition'], 'commercial')
            self.assertTrue(caps['standard'])
            self.assertFalse(caps['ub'])
            self.assertEqual(caps['tools'][env.STANDARD]['path'], str(self.standard))
            self.assertIn(env.UB, caps['tools'][env.UB]['issue'])
            self.install(self.ub)
            self.assertEqual(env.resolve(), 'enhanced')
            self.assertTrue(env.capabilities()['ub'])
            self.standard.unlink()
            self.assertEqual(env.resolve(), 'enhanced')
            self.assertFalse(env.capabilities()['standard'])
            self.assertTrue(env.capabilities()['ub'])

    def test_aliases_do_not_enable_ub(self):
        self.install(self.standard)
        for link in (os.symlink, os.link):
            link(self.standard, self.ub)
            self.assertEqual(env.resolve(), 'commercial')
            self.assertIn('独立程序', env.issue(env.UB))
            self.ub.unlink()
        self.ub.touch()
        self.assertEqual(env.resolve(), 'commercial')

    def test_edition_policy(self):
        self.install(self.standard, self.ub)
        with self.assertRaises(ValueError):
            env.resolve('unknown')
        for kind, backend, metric in [('p2p','urma','bw'), ('matrix','urma','bw'),
                                      ('h2d','acl','bw'), ('d2h','acl','bw'),
                                      ('flops','compute','flops')]:
            self.assertTrue(env.supports(kind,backend,metric,'commercial'))
            self.assertEqual(env.command(kind,backend,'commercial'),str(self.standard))
            expected = self.standard if backend == 'urma' else self.ub
            self.assertEqual(env.command(kind,backend),str(expected))
        for args in [('h2d','default','latency'), ('d2h','ubmem','bw'),
                     ('p2p','urma','latency'), ('matrix','ubmem','bw')]:
            self.assertFalse(env.supports(*args,'commercial'))
            self.assertTrue(env.supports(*args,'enhanced'))
        self.assertTrue(env.supports('hccl','aiv','all_reduce','commercial'))

    def test_doctor_and_explicit_override(self):
        self.install(self.standard)
        npu = SimpleNamespace(returncode=0, stdout='| 8 | Ascend | OK |\nNo running processes found in NPU 8')
        args = SimpleNamespace(mpi_home=None, hccl_dir=None, target='h2d', edition='auto')
        with patch('subprocess.run', return_value=npu) as run, patch('diagnostics.libraries',return_value=[]):
            rows = list(diagnostics.doctor(args))
            self.assertEqual(run.call_args.args[0], ['npu-smi','info'])
            self.assertNotIn('FAIL', [row[0] for row in rows])
            ready = diagnostics.capabilities(diagnostics.grouped(rows))
            self.assertEqual(ready['H2D / D2H'], '依赖通过')
            self.assertEqual(ready['算力'], '依赖通过')
            self.assertEqual(ready['UBMEM'], '商用版不支持')
            args.edition = 'enhanced'
            self.assertIn(('FAIL',env.UB,env.issue(env.UB)), list(diagnostics.doctor(args)))
