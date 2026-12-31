"""Opt-in Web administration. Targets and independent ceilings come from the operator."""
import threading

import batch
import dual
import dual_cli
import runner


class Registry:
    def __init__(self, file, local_allowed, remote_allowed, ssh, directory, peer):
        self.file=dual.path(file)
        self.ceilings=dict(os1=sorted(local_allowed,key=int),os2=sorted(remote_allowed or (),key=int))
        self.peer=peer
        saved=dual.read(self.file) if self.file.exists() else {}
        self.ssh=ssh or saved.get('ssh') or peer
        self.directory=directory or saved.get('directory') or '/opt/ascend-bench'
        self.lock=threading.Lock()
        if self.ssh:
            self.directory=dual.validate(dict(ssh=self.ssh,directory=self.directory))['directory']
        if saved:
            self.config()

    def saved(self):
        config=dual.read(self.file)
        if config['ssh']!=self.ssh or config['directory']!=self.directory:
            raise ValueError('SSH 目标或安装路径与启动时不一致，请核对后重启服务')
        return config

    def config(self):
        return dual.limited(self.saved(),self.ceilings)

    def handle(self,app,data):
        action=data.get('action','show')
        if action in ('show','register'):
            with app.lock:
                if action=='register':
                    if app.status()['active']:
                        raise ValueError('任务运行中不能修改站点')
                    if not self.ssh:
                        raise ValueError('首次注册请在启动命令指定 --os2-ssh 和 --os2-dir')
                    raw=data.get('config',{})
                    batch.check_fields(raw,{'name','os1_ip','os2_ip','nic','allow_os1','allow_os2'})
                    config=dual.validate(dict(raw,ssh=self.ssh,directory=self.directory))
                    # Editing metadata from a restricted or read-only session must
                    # not persist the temporary service ceiling as a new site mask.
                    replacing=data.get('replace') is True
                    previous=self.saved() if replacing and self.file.exists() else {}
                    for n in dual.NODES:
                        key='allow_'+n
                        if key not in raw and key in previous:
                            config[key]=previous[key]
                        elif not set(config[key])<=set(self.ceilings[n]):
                            raise ValueError(n.upper()+' 超出启动时的授权上限')
                    if config.get('os2_ip') and self.peer and config['os2_ip']!=self.peer:
                        raise ValueError('OS2 地址与 --peer 不一致')
                    dual.register(self.file,config,replacing)
                    app.previews.clear()
                saved=self.saved() if self.file.exists() else None
                config=dual.limited(saved,self.ceilings) if saved else None
                return dict(ssh=self.ssh,directory=self.directory,config=config,
                            saved_masks={n:saved['allow_'+n] for n in dual.NODES} if saved else {},
                            ceilings=self.ceilings,peer=self.peer)
        if action in ('status','doctor'):
            if not self.lock.acquire(blocking=False):
                raise ValueError('正在检查两侧状态')
            try:
                return dual.overview(self.config(),action=='doctor')
            finally:
                self.lock.release()
        raise ValueError('未知站点操作')

    def plan(self,source):
        config=self.config()
        if dual.joint_tasks(source):
            if not self.peer or config.get('os2_ip')!=self.peer:
                raise ValueError('32P HCCL 需要 --peer 明确授权注册的 OS2 地址')
        return dual.prepare(config,source)

    def command(self,folder,plan):
        # Private, server-created manifest. Not accepted through a client API.
        runner.save(folder/'dispatch.json',dict(plan=plan,site=str(self.file),allowed=self.ceilings))
        return ['_dispatch',str(folder)]

    def reusable(self,plan):
        # Each sibling retains the exact original cards for its own report.
        return batch.dump_config(dual_cli.frozen(next(iter(plan['parts'].values()))))
