#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python_bin="${BENCH_PYTHON:-python3}"
"$python_bin" -m unittest
"$python_bin" - <<'PY'
import hashlib
from version import VERSION
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

files = """ascend-bench bench.py dispatch.py test_dispatch.py test_native.py acceptance.py galaxy.py report_templates.py test_report_templates.py test_acceptance.py catalog.py hardware.py test_v22.py suites.py test_suites.py environment.py test_environment.py webapp.py test_webapp.py projects.py results.py test_projects.py test_results.py test_workbench.py hccl_report.py test_hccl19.py batch.py test_batch.py spikes.py test_spikes.py diagnostics.py ub.py test_ub.py version.py test_diagnostics.py hccl.py heatmap.py insights.py runner.py
test_hccl.py test_insights.py test_offline.py test_runner.py
README.md ci/check.yml ci/web_fixture.py ci/web_smoke.cjs docs/workbench.png docs/project-missing.png docs/run-result.png docs/suite-v3.png requirements.txt topology.example.json package.sh""".split()
files += ['selection.py','scenarios.py','ci/web31.cjs','docs/scenes-v31.png','docs/commercial-v31.png','docs/picker-v31.png']
files += sorted(str(p) for p in Path('.').glob('test_*31.py'))
files += ['health.py','checkup.py','ci/web32.cjs','docs/health-v32.png','docs/acceptance-v32.png']
files += sorted(str(p) for p in Path('.').glob('test_*32.py'))
files += ['dual.py','dual_cli.py','dual_web.py','osnode.py','transport.py',
          'ci/dual_fixture.py','ci/web33.cjs','test_dual33.py','docs/dual-v33.png',
          'docs/hccl-full-v332.png','docs/hccl-selection-v332.png']
# Explicit examples only. A user-created site file may contain private endpoint details.
files += ['examples/'+name+'.yaml' for name in ('site.example','dual-auto','dual-both','dual-pairs','dual-joint')]
files += ['examples/galaxy-hccl-16p.yaml','examples/galaxy-hccl-32p.yaml']
files += sorted(str(p) for p in Path("web").iterdir() if p.suffix in (".html",".css",".js"))
files += sorted(str(p) for p in Path("templates").rglob("*.yaml"))
out = Path(f"dist/Ascend-Bench-v{VERSION}.zip")
out.parent.mkdir(exist_ok=True)
tmp = out.with_suffix(".tmp")
with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
    for name in files:
        archive.write(name, "ascend-bench/" + name)
with ZipFile(tmp) as archive:
    if archive.testzip() is not None:
        raise SystemExit("ZIP integrity check failed")
tmp.replace(out)
digest = hashlib.sha256(out.read_bytes()).hexdigest()
out.with_suffix(".zip.sha256").write_text(f"{digest}  {out.name}\n")
print(out, digest)
PY
