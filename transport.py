"""SSH transport for one registered peer. No shell fragments in test requests."""
import base64
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time

import batch
import dual
import osnode
import runner
from version import VERSION

LIMIT=1024*1024
MAX_ARTIFACTS=512*LIMIT
ENTRY=Path(__file__).resolve().with_name('bench.py')


def command(config):
    # Both values are from the operator's site file, never from an uploaded suite.
    trusted=dual.validate(config)
    executable=trusted['directory']+'/ascend-bench'
    return ['ssh','-T','-oBatchMode=yes','-oStrictHostKeyChecking=yes',
            '-oConnectTimeout=8','-oServerAliveInterval=10','-oServerAliveCountMax=3',
            '-oClearAllForwardings=yes','-oForwardAgent=no','-oForwardX11=no',
            '--',trusted['ssh'], shlex.join([executable,'_node'])]


def encode(obj):
    line=json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode()+b'\n'
    if len(line)>LIMIT:
        raise ValueError('双 OS 消息超过 1 MiB，请拆分方案')
    return line


def decode(line):
    if not line or len(line)>LIMIT or not line.endswith(b'\n'):
        raise ValueError('SSH 响应中断或过长')
    try:
        msg=json.loads(line)
    except (UnicodeError,ValueError):
        raise ValueError('OS2 响应无效，请核对版本并关闭非交互登录的额外输出')
    if not isinstance(msg,dict) or msg.get('version')!=VERSION:
        raise ValueError('OS2 协议或版本不同，需要 '+VERSION)
    if msg.get('failure'):
        raise ValueError(str(msg['failure'])[:600])
    return msg


def query(config,request):
    try:
        p=subprocess.run(command(config),input=encode(request),capture_output=True,
                         timeout=110 if request['action']=='doctor' else 50)
    except subprocess.TimeoutExpired:
        raise ValueError('SSH 状态查询超时')
    if p.returncode:
        raise ValueError('SSH 连接失败，请核对主机指纹、免密认证、安装目录和版本。'+p.stderr.decode(errors='replace')[-260:])
    return decode(p.stdout)['result']


def check_id(job):
    if not isinstance(job,str) or not re.fullmatch('[a-f0-9]{32}',job):
        raise ValueError('无效的远端任务编号')
    return job


def artifact_name(name):
    if not isinstance(name,str) or len(name)>520:
        raise ValueError('回传文件名无效')
    parts=name.split('/')
    if (not 2<=len(parts)<=6 or not re.fullmatch(r'batch-\d{8}-\d{6}-\d{6}',parts[0])
            or not all(re.fullmatch(r'[\w][\w .,+-]{0,179}',s) for s in parts[1:])
            or not (Path(name).suffix in ('.log','.json','.csv','.xlsx','.txt','.err','.html')
                    or parts[-1]=='hostfile')):
        raise ValueError('回传文件路径或类型无效')
    return name


def emit(**event):
    sys.stdout.buffer.write(encode(dict(version=VERSION,**event)))
    sys.stdout.buffer.flush()


def send_artifacts(folder):
    size=0
    for file in sorted(folder.glob('batch-*/**/*')):
        if file.is_symlink() or file.resolve()!=file:
            raise ValueError('结果目录中有链接，停止回传')
        if not file.is_file() or file.name=='lock' or file.suffix=='.tmp':
            continue
        name=artifact_name(file.relative_to(folder).as_posix())
        size+=file.stat().st_size
        if size>MAX_ARTIFACTS:
            raise ValueError('原始结果超过 512 MiB，已保留在 OS2')
        emit(file=name)
        checksum=hashlib.sha256()
        with file.open('rb') as f:
            for chunk in iter(lambda:f.read(192*1024),b''):
                emit(block=base64.b64encode(chunk).decode())
                checksum.update(chunk)
        emit(sha256=checksum.hexdigest())


def event_request(config,node,part,job):
    return dict(action='run',version=VERSION,node=node,allowed=config['allow_'+node],
                recipe=part['recipe'],location=part['location'],signature=part['signature'],job=job)


def checked(request):
    current=osnode.query(request)
    if current.get('error'):
        raise ValueError(current['error'])
    if current['signature']!=request['signature']:
        raise ValueError('目标 OS、执行计划或环境与确认时不一致，停止启动')
    return current


def child(current, folder, control, stdout=None):
    recipe=folder/'node.yaml'
    with recipe.open('x',encoding='utf-8') as out:
        out.write(batch.dump_config(current['recipe']))
    env=dict(os.environ,ASCEND_BENCH_SCOPE=','.join(current['devices']),
             ASCEND_BENCH_CONTROL=str(control),ASCEND_BENCH_LOCATION=json.dumps(current['location']))
    return subprocess.Popen([sys.executable,'-u',str(ENTRY),'run',str(recipe),'--yes','--output',str(folder)],
                            env=env,stdin=subprocess.DEVNULL,stdout=stdout,stderr=subprocess.STDOUT)


def signal_file(control,value):
    tmp=control.with_suffix('.next')
    tmp.write_text(value)
    tmp.replace(control)


def before_start(control):
    marker=control.with_name('paused')
    while control.exists():
        state=control.read_text()
        if state=='stop':
            raise KeyboardInterrupt
        if state!='pause':
            break
        marker.touch()
        time.sleep(.25)
    marker.unlink(missing_ok=True)


def drive_remote(folder,request):
    current=checked(request)
    # Wait for confirmation on this same channel. Never launch on a torn-down connection.
    emit(ready=current['signature'])
    # Read only the ACK so a pause/stop sent in the same packet stays on fd 0.
    for byte in b'begin\n':
        if os.read(0,1)!=bytes([byte]):
            raise ValueError('未收到执行确认')
    control=folder/'control'
    marker=folder/'paused'
    process=child(current,folder,control,subprocess.PIPE)
    def read_control():
        # Raw fd reads keep a blocked reader away from Python's buffered I/O on shutdown.
        buffer=b''
        while process.poll() is None:
            data=os.read(0,128)
            if not data or len(buffer)>64:
                signal_file(control,'stop')
                return
            buffer+=data
            while b'\n' in buffer:
                line,buffer=buffer.split(b'\n',1)
                if line not in (b'run',b'pause',b'stop'):
                    line=b'stop'
                signal_file(control,line.decode())
                if line==b'stop':
                    return
    threading.Thread(target=read_control,daemon=True).start()
    connected=True
    refresh_at=0
    try:
        with process.stdout as stream:
            for line in iter(lambda:stream.readline(32768),b''):
                if not connected:
                    # Drain the pipe so the active benchmark can finish and save its data.
                    continue
                try:
                    paused=marker.exists()
                    update={}
                    if paused or time.monotonic()>=refresh_at:
                        # Only count completed, atomically saved states. An attempted
                        # native call followed by a fallback counts as a single job.
                        update['completed']=sum(1 for _ in folder.glob('batch-*/*/*/state/*.json'))
                        refresh_at=time.monotonic()+1.5
                    emit(log=line.decode(errors='replace'),paused=paused,**update)
                except OSError:
                    connected=False
                    signal_file(control,'stop')
    finally:
        rc=process.wait()
        runner.save(folder/'finished.json',dict(rc=rc,signature=request['signature']))
    return rc


def worker():
    """Fixed SSH entry point. Only peer-local test plans and reads of these runs."""
    try:
        request=decode(sys.stdin.buffer.readline(LIMIT+1))
        if request.get('node')!='os2':
            raise ValueError('此入口只用于 OS2')
        if request.get('action') in ('status','doctor','plan'):
            emit(result=osnode.query(request))
            return
        job=check_id(request.get('job'))
        root=Path(os.getenv('BENCH_NODE_RESULTS','~/.local/state/ascend-bench/runs')).expanduser().resolve()
        folder=root/job
        if request['action']=='run':
            folder.mkdir(parents=True,mode=0o700)
            rc=drive_remote(folder,request)
        elif request['action']=='fetch':
            done=folder/'finished.json'
            if done.resolve()!=done or not done.is_file():
                raise ValueError('任务未结束或不存在，请核对 OS2 原始目录，勿重复提交')
            rc=json.loads(done.read_text())['rc']
        else:
            raise ValueError('未知的远端操作')
        send_artifacts(folder)
        emit(done=rc)
    except (OSError,ValueError,TypeError,KeyError,ImportError,AttributeError,IndexError) as exc:
        emit(failure=str(exc)[:600])


def receive(stream,tmp,process,request,control,log=None):
    """Stage one archive privately. Publish only after all digests and the final reply."""
    size=0
    output=None
    began=request['action']=='fetch'
    try:
        while True:
            msg=decode(stream.readline(LIMIT+1))
            if 'ready' in msg and not began and msg['ready']==request['signature']:
                before_start(control)
                process.stdin.write(b'begin\n')
                process.stdin.flush()
                began=True
                threading.Thread(target=forward_control,args=(process,control),daemon=True).start()
            elif not began:
                raise ValueError('远端执行确认失败')
            elif 'log' in msg:
                print(msg['log'],end='',flush=True)
                if log is not None:
                    print(msg['log'],end='',file=log,flush=True)
                if type(msg.get('completed')) is int and request['action']=='run':
                    runner.save(tmp.parent/'remote-progress.json',dict(completed=msg['completed']))
                if msg.get('paused') and control.exists() and control.read_text()=='pause':
                    control.with_name('paused').touch()
            elif 'file' in msg and output is None:
                path=tmp/artifact_name(msg['file'])
                path.parent.mkdir(parents=True,exist_ok=True)
                checksum=hashlib.sha256()
                output=path.open('xb')
            elif 'block' in msg and output:
                block=base64.b64decode(msg['block'],validate=True)
                size+=len(block)
                if size>MAX_ARTIFACTS:
                    raise ValueError('回传超出 512 MiB，原始数据保留在 OS2')
                output.write(block)
                checksum.update(block)
            elif 'sha256' in msg and output:
                output.close()
                output=None
                if checksum.hexdigest()!=msg['sha256']:
                    raise ValueError('回传校验失败')
            elif 'done' in msg and output is None and type(msg['done']) is int:
                return msg['done']
            else:
                raise ValueError('OS2 回传顺序错误')
    finally:
        if output:
            output.close()


def forward_control(process,control):
    previous='run'
    try:
        while process.poll() is None:
            action=control.read_text() if control.exists() else 'run'
            if previous!=action:
                process.stdin.write((action+'\n').encode())
                process.stdin.flush()
                previous=action
                if action!='pause':
                    control.with_name('paused').unlink(missing_ok=True)
                if action=='stop':
                    return
            time.sleep(.2)
    except (OSError,ValueError):
        return


def remote(config,request,folder,control):
    job=check_id(request['job'])
    print('OS2 任务编号',job,'· 断线后仅取回结果：ascend-bench site fetch',job,flush=True)
    with tempfile.TemporaryDirectory(dir=folder) as work, tempfile.TemporaryFile() as err:
        tmp=Path(work)
        with subprocess.Popen(command(config),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err) as proc:
            try:
                proc.stdin.write(encode(request))
                proc.stdin.flush()
                mirror=folder/'console.log'
                with (mirror.open('a',encoding='utf-8') if folder!=control.parent else nullcontext()) as log:
                    rc=receive(proc.stdout,tmp,proc,request,control,log)
                if proc.wait(timeout=15):
                    raise ValueError('SSH 退出异常')
            except (OSError,ValueError,subprocess.TimeoutExpired,KeyboardInterrupt) as exc:
                if not proc.stdin.closed:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                if isinstance(exc,KeyboardInterrupt) and control.exists() and control.read_text()=='stop':
                    raise
                err.seek(max(0,err.seek(0,2)-512))
                message=err.read().decode(errors='replace')[-260:]
                raise ValueError(f'OS2 未确认完成 · {job} · {exc} {message}；请核对原任务，勿重复提交') from exc
        dirs=list(tmp.iterdir())
        if len(dirs)>1 or (not dirs and rc==0):
            raise ValueError('OS2 未返回唯一的批次目录')
        if dirs:
            root=dirs[0]
            if not (root/'batch.json').is_file() or (folder/root.name).exists():
                raise ValueError('结果不完整或同名批次已存在')
            root.rename(folder/root.name)
    return rc
