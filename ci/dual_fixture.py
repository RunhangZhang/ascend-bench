"""Two isolated fake NPU inventories and an in-process test SSH replacement."""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from ci.web_fixture import DMI
from hccl import OPS

SMI="""#!/bin/sh
for i in 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
 echo "| $i | Ascend | OK |"
 if [ -f "$BENCH_DMI_DIR/busy-$i" ]; then
   echo "| $i | 9899 | busy |"
 else
   echo "No running processes found in NPU $i"
 fi
done
"""

SSH="""#!/bin/sh
set -eu
node="$DEMO_DIR/os2"
if [ -f "$node/offline" ]; then echo 'demo offline' >&2;exit 255;fi
echo "$@" >> "$DEMO_DIR/contact"
export BENCH_DMI_DIR="$node" PATH="$node:$PATH" HOME="$node"
if [ -f "$node/alt/version.cfg" ]; then export BENCH_CANN_HOME="$node/alt"; fi
case "$*" in
  *" demo-os2 /opt/bench/ascend-bench _node")
    exec "$BENCH_PYTHON" -u "$DEMO_SCRIPT" --worker ;;
  *" 198.51.100.2 bash -c "*)
    echo demo-os2; echo boot2; ip -o -4 addr show
    echo __SUM__
    sha256sum "$BENCH_HCCL_DIR/bin/all_reduce_test"
    echo __NPU__
    npu-smi info ;;
  *) echo "not a fixture target" >&2;exit 2;;
esac
"""


def executable(p,text):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(text)
    p.chmod(0o700)


def setup(root):
    root=root.resolve()
    for i in (1,2):
        base=root/f'os{i}'
        base.mkdir()
        for card in (range(8) if i==1 else range(8,16)):
            (base/f'busy-{card}').touch()
        executable(base/'npu-smi',SMI)
        executable(base/'hccn_tool','#!/bin/sh\necho "link status: UP"\n')
        for name in ('ascend-dmi','ascend-dmi-ub'):
            executable(base/name,DMI.replace('case "$1" in',
                'echo "$0 $*" >> "$BENCH_DMI_DIR/ran"\nif [ -f "$BENCH_DMI_DIR/slow" ]; then sleep 1; else sleep 0.08; fi\ncase "$1" in'))
        executable(base/'ip',f'#!/bin/sh\necho "1: lo inet 127.0.0.1/8 scope host"\necho "2: demo0 inet 198.51.100.{i}/24 scope global"\n')
        executable(base/'cat',f'''#!/bin/sh
if [ "$1" = /proc/sys/kernel/random/boot_id ]; then echo boot{i}; else exec /bin/cat "$@"; fi
''')
    executable(root/'os1/ssh',SSH)
    executable(root/'mpich/bin/mpirun',"""#!/bin/sh
set -eu
echo "$*" >> "$DEMO_DIR/mpilog"
while [ "$#" -gt 1 ]; do
 case "$1" in
  -b) size=$2 ;;
  -e) limit=$2; break ;;
 esac
 shift
done
[ "$size" -gt 0 ] && [ "$limit" -ge "$size" ] || exit 1
while [ "$size" -le "$limit" ]; do
 echo "$size | 8 | 41 | success"
 size=$((size * 2))
done
""")
    for op in OPS:
        executable(root/'cann/tools/hccl_test/bin'/(op+'_test'),'#!/bin/sh\nexit 0\n')
    (root/'cann/version.cfg').write_text('version=demo\n')
    os.environ.update(DEMO_DIR=str(root),DEMO_SCRIPT=str(Path(__file__).resolve()),HOME=str(root),
           BENCH_SITE=str(root/'site.yaml'),BENCH_PYTHON=sys.executable,
           BENCH_DMI_DIR=str(root/'os1'),BENCH_CANN_HOME=str(root/'cann'),BENCH_MPI_HOME=str(root/'mpich'),
           BENCH_HCCL_DIR=str(root/'cann/tools/hccl_test'),BENCH_NODE_RESULTS=str(root/'remote'),
           PATH=str(root/'os1')+os.pathsep+os.environ['PATH'])
    for name in ('ASCEND_RT_VISIBLE_DEVICES','HCCL_TEST_USE_DEVS','ASCEND_BENCH_CONTROL','ASCEND_BENCH_SCOPE','ASCEND_BENCH_LOCATION'):
        os.environ.pop(name,None)
    return dict(name='实验服务器',ssh='demo-os2',directory='/opt/bench',allow_os1='all',allow_os2='all',
                os1_ip='198.51.100.1',os2_ip='198.51.100.2',nic='demo')


def display_hostname(name):
    import osnode
    original=osnode.inventory
    osnode.inventory=lambda *args:dict(original(*args),host=name)


def simulate_worker():
    import osnode
    import transport
    display_hostname('ascend-os2')
    if not (Path(os.environ['BENCH_DMI_DIR'])/'duplicate').exists():
        osnode.identity=lambda:'demo-boot-2'
        osnode.host_id=lambda:'demo-host-2'
    transport.worker()


def serve(folder, preset='new'):
    import dual
    import webapp
    import threading
    cfg=setup(folder)
    display_hostname('ascend-os1')
    all_cards=webapp.cardset('all')
    if preset not in ('new','readonly','remote','no-peer'):
        raise ValueError('Unknown test preset')
    if preset!='new':
        dual.register(folder/'site.yaml',cfg)
        for side in ('os1','os2'):
            for marker in (folder/side).glob('busy-*'):
                marker.unlink()
    app=webapp.Platform(folder/'results',set() if preset in ('readonly','remote') else all_cards,
                        None if preset=='no-peer' else cfg['os2_ip'],site=folder/'site.yaml',
                        remote_allowed=set() if preset=='readonly' else all_cards,
                        ssh=cfg['ssh'],directory=cfg['directory'])
    with webapp.server(app,0) as httpd:
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        print(json.dumps(dict(url='http://127.0.0.1:'+str(httpd.server_port),token=app.token,
                              root=str(folder))),flush=True)
        try:
            sys.stdin.readline()
        finally:
            httpd.shutdown()
            app.close()


if __name__=='__main__':
    if sys.argv[1:]==['--worker']:
        simulate_worker()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            serve(Path(tmp).resolve(),*sys.argv[1:])
