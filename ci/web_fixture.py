"""Serve the real UI with disposable results and fake NPU tools for browser tests."""
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webapp

DMI = r'''#!/bin/sh
case "$1" in
  --bw)
    if [ "$3" = p2p ]; then
      echo '{"bandwidths":[{"type":"Unidirectional Peer","results":[{"bandwidth":"48 GB/s"}]},{"type":"Bidirectional Peer","results":[{"bandwidth":"92 GB/s"}]}]}'
    else
      for d in $(echo "$5" | tr ',' ' '); do
        echo "Device $d: Ascend"
        i=1
        while [ "$i" -le 25 ]; do
          echo "$((1 << i)) 5 $((20 + i + d % 3)).7 128"
          i=$((i+1))
        done
      done
    fi ;;
  -l) echo '{"Latency":[{"latency":"125 ns"}]}' ;;
  -f)
    case "$5" in *,*) echo "Device list is not supported" >&2; exit 1 ;; esac
    if [ "$3" = int8 ]; then field=tops_int8; else field=tflops_$3; fi
    printf '{"computing_power":{"device_id":"%s","%s":401.25}}\n' "$5" "$field" ;;
  *) exit 1 ;;
esac
'''


def serve(folder):
    os.environ.update(BENCH_PROFILES=str(folder/'profiles'),BENCH_REPORT_TEMPLATES=str(folder/'library'),
                      HOME=str(folder), BENCH_DMI_DIR=str(folder), BENCH_CANN_HOME=str(folder/'cann'),
                      PATH=str(folder)+os.pathsep+os.environ['PATH'])
    (folder/'cann').mkdir()
    (folder/'cann/version.cfg').write_text('version=demo')
    for name, text in [('ascend-dmi', DMI), ('ascend-dmi-ub', DMI), ('npu-smi', """#!/bin/sh
for i in 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
 echo "| $i | Ascend | OK |"
 if [ "$i" -ge 8 ] && [ ! -f "$BENCH_DMI_DIR/busy-$i" ]; then
  echo "No running processes found in NPU $i"
 else
  echo "| $i | 9899 | busy |"
 fi
done
""")]:
        path = folder/name
        path.write_text(text)
        path.chmod(0o700)
    app = webapp.Platform(folder/'results', webapp.cardset('all'))
    with webapp.server(app, 0) as server:
        import threading
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(json.dumps(dict(url='http://127.0.0.1:'+str(server.server_port), token=app.token,
                              root=str(folder))), flush=True)
        try:
            sys.stdin.readline()
        finally:
            server.shutdown()
            app.close()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        serve(Path(tmp).resolve())
