# Ascend Bench V3.3.2

用于昇腾 NPU 的 Web 和命令行测试工具。支持 P2P、H2D、D2H、算力、P2P 方向矩阵及 HCCL 集合通信，可从交互菜单选择测试，也可用命令行复跑同一配置。

**V3.3.2**　在「工作台 → 快速测试 → HCCL」直接多选展开方式和算子，选择单档或阶梯数据量。点[银河 PR 全测](#hccl-快速测试与银河-pr-全测)可为当前 16 卡或 32 卡规模生成 44 次打流、924 个测量点的计划。先预览，再确认用卡权限并启动。

**从 V3.3.0 / V3.3.1 升级**　两侧均更新至同一版本，在各自的安装目录用 `./ascend-bench --version` 核对。在 OS1 重启 Web 服务并刷新页面，保留原站点文件和 `--results` 目录。Shell 菜单、命令行参数和 YAML 配置继续可用。单 OS 仍直接运行 `./ascend-bench web`。

双 OS 选卡已合并到快速测试。H2D、D2H、P2P 和算力在单个 OS 内选卡，支持自动匹配和指定 OS。只有 **HCCL → 整机 · 32 卡** 联合两侧打流。站点设置、两侧卡表和环境对照位于「设备与环境 → 硬件与组网」。

**从 V3.0 或更早版本升级**　原先在 Shell 用 `--devices auto` 选择所有空闲卡的脚本需要调整，现在普通任务默认 1 张，矩阵默认 2 张，需要多卡请写明 `--count` 或固定卡号。

[快速启动](#开始使用) · [双 OS 管理](#双-os-管理) · [性能体检与异常复测](#性能体检与异常复测) · [一键场景](#一键场景) · [智能选卡](#智能选卡) · [项目验收](#项目验收) · [远程访问](#web-测试平台) · [批量测试](#yaml-批量验收) · [打包分发](#打包与分发)

![快速测试 · OS1 只有 8 卡可用，16 卡 H2D 自动选中 OS2。模拟环境](docs/dual-v33.png)

### 选择测试工具

默认自动识别。双 OS 快速测试在「高级参数 → 测试工具」切换 DMI 版本，单 OS 快速测试与场景测试在表单顶部切换。Shell 用 `--edition`，YAML 用 `settings.edition` 或单个任务的 `edition`。`auto`、`commercial`、`enhanced` 分别代表自动、商用版和增强版。`execution` 控制调度方式。自动识别以最终执行侧的工具为准。

| 当前环境 | 自动策略 | 可执行的 DMI 测试 |
|---|---|---|
| 只有 `ascend-dmi` | 商用版 | H2D / D2H 阶梯带宽、P2P URMA 带宽与矩阵、算力。多张卡逐卡或逐卡对串行 |
| 两个工具齐备 | 增强版 | P2P URMA 走 `ascend-dmi`，其他 DMI 用例走 `ascend-dmi-ub`，保留原生多卡优先和多进程回退 |
| 只有 `ascend-dmi-ub` | 增强版 | 可使用增强版对应的用例。P2P URMA 需另备 `ascend-dmi` |
| 均未安装 | 离线预览 | 默认展示增强版命令，可用 `--edition commercial` 预览商用版。执行需要补齐实际依赖 |

商用版关闭 UBMEM、独立时延、原生多卡和多进程并发。显式指定不支持的配置会报错。选两张卡执行一次 P2P 时，工具可以返回单向与双向结果，整个过程只有一个打流进程。P2P URMA 带宽沿用标准 `--bw -t p2p` 命令，请确认目标版本的默认通路。HCCL 使用 MPI 和对应的 `*_test`，独立于 DMI 策略。

自动识别只检查可执行文件、路径和文件身份。具体精度、默认通路和多卡能力受硬件与工具版本影响。用 `doctor` 检查依赖，首次使用建议先预览并试跑健康检查。串行样本也按实际 DMI 工具区分，避免将标准版与增强版的不同二进制结果混作同一基线。

![仅安装标准 DMI 时的场景菜单，模拟环境](docs/commercial-v31.png)

**本版验证**　使用模拟 SSH、NPU、DMI 和 MPI 运行离线回归，覆盖单 OS、双 OS、移动页面、忙卡拦截、授权检查、切换模式保留数据量和 YAML 交接。分别从 Web 启动 16 卡、32 卡模拟全测并下载报告。每份 Excel 都核对了 924 个测量点和 231 组 AIV / CCU 对比。截图均为模拟数据。本次没有在实机上打流，实际支持的算子与性能以目标环境为准。

<details>
<summary>过往版本的验证记录</summary>

**V2.6.0 四卡实机验证**　Ascend950PR、CANN 9.3.T5、Toolbox 27.0.0。在该环境中，ACL 和 UBMEM 双向带宽均支持指定四卡的原生命令。双向时延与 FP16 算力拒绝设备列表，`auto` 复查空闲后启动四个独立的 `ascend-dmi-ub` 进程。两种 P2P 后端均完成单卡对带宽和时延测试。本轮核对了 11 个实机用例、226 条结果与 55 行并发统计。浏览器另用模拟设备验证 19 个参数组合。源码和解压后的发布包各通过 138 项离线测试。未做整机 HCCL 压测。具体能力随工具版本和测试项而异，查看 [并发统计](#三种实测方式的统计口径) 确认实际执行方式。

**V2.5.2**　多卡并发默认优先使用原生设备列表。仅在明确拒绝列表时自动回退。Web、Shell 和 YAML 共用策略，报告分开统计串行、原生多卡和多进程并发。

**V2.5.2 离线验证**　136 项测试及 34 个预置模板预览通过。回放历史设备列表拒绝日志和 74 条实机数据。模拟四卡 H2D 原生成功、D2H 自动回退，独立复核 1,248 条正式样本、416 组指标、156 行并发统计和 50 项带宽对照。浏览器覆盖四种策略预览、测试提交及验收报告下载。未连接真实 NPU，具体工具版本的原生和多进程支持情况需在目标机器确认。

**V2.5.1 结果校验**　H2D、D2H 时延输出提供设备号时，工具会核对卡号。时延和带宽输出含可识别的传输方向时，工具也会核对方向。发现错卡、方向冲突、同卡同档带宽重复或 UBMEM 带宽数据量不符时，该命令失败。并发测试中任一命令失败，整组不计入性能统计。单卡旧版输出缺少卡号或方向时，仍按计划解析。已有历史结果不会自动重新校验。

**V2.5.1 验证范围**　122 项离线测试通过。回放 74 条历史实机记录，正常数据的解析值保持一致。使用模拟命令完成四卡 H2D、D2H 串行与并发对照，核对 1,248 条正式样本、416 组指标、50 项带宽对照及 156 行并发统计。本次未连接真实 NPU，目标环境的 ascend-dmi 多进程能力仍需实机确认。

**V2.5 验证范围**　119 项离线测试通过。浏览器模拟双卡并发及历史验收，使用模拟命令验证四卡 ACL 串并行对照、十六卡算力与银河 PR 副本回填。未连接真实 NPU。

**V2.4 验证范围**　109 项离线测试通过。浏览器模拟验证默认模板保存、映射编辑及下载，读回自定义单元格。Shell 使用银河 PR 原表和模拟样本回填 102 格。未连接真实 NPU。

**V2.3 验证范围**　101 项离线测试通过。浏览器模拟验证全测、合并、补测、原表上传和下载。使用历史记录复算均值，使用模拟样本在银河 PR 原表副本上逐格校验 102 个写入位置。本版没有连接真实 NPU。

**V2.2.2 验证范围**　89 项离线测试通过。浏览器在模拟设备上验证了新建基线、保存、重新加载、另存和验收线匹配。本版未在真实 NPU 上复测。

**V2.1 验证范围**　Linux 实机 73 项自动化测试通过。Shell 和 Web HTTP 接口在一张卡上分别执行 4KB H2D、D2H 时延各一次，验证 Excel 导入、达标与未达标两种判定、报告下载及授权卡组限制。浏览器交互用模拟设备验证。本轮只验证功能，未建立性能基线。

**历史验证范围**　V2.0.1 已用临时安装目录和模拟设备验证两种模式及浏览器诊断，未在真实 NPU 上复测。V2.0 在 Linux 测试机通过 HTTP 验证单卡 H2D 两批共 6 轮、暂停与继续、授权卡组限制、历史报告及基线对比，7 套 YAML 模板完成命令预览。浏览器交互使用模拟设备验证。V1.9 在 950PR 上实测双卡 AllReduce，覆盖 FP32 的 AIV/CCU 对比和 AIV 的 FP16、BF16 小样本，底层日志确认仅访问所选卡。4、8、16、32 卡本次只验证命令生成。V1.5 曾在 16 卡和 32 卡上分别完成 AIV、CCU 的 4KB AllReduce。其他规模、算子与精度组合需在目标环境单独验证。

</details>

## 双 OS 管理

**只管理本机时跳过本节。** 在双 OS 模式下，OS1 是运行控制台或 Shell 的系统，OS2 是通过 SSH 到达的另一套系统。每侧保留独立的物理卡号 0–15。例如 `os1:8` 和 `os2:8` 是两张不同的卡。没有 16–31 号的虚拟设备，也不会把两边各空 8 卡拼成单侧 16 卡。

### 选哪种运行方式

| 需求 | Web 测试范围 | Shell `--os` 或 YAML `placement.os` | 执行与报告 |
|---|---|---|---|
| 任意一侧找到 8 张卡 | 快速测试 → 8 卡 → 自动选 OS | `auto` | 为整套任务选择一个能执行的 OS，记录实际侧和卡号 |
| 只测控制端或只测对端 | 执行设备 → 指定 OS1 / 指定 OS2 | `os1` / `os2` | 只在指定侧执行，不自动改投另一侧 |
| 对照两侧的 H2D、D2H 等性能 | 执行设备 → 高级 → 两侧分测 | `both` | 先 OS1 后 OS2，首侧失败即停止。两份独立报告，带宽不累加 |
| 16 卡 HCCL | HCCL → 单 OS · 16 卡 | `auto` / `os1` / `os2` | 一侧完整的 0–15 号卡，单侧通信 |
| 32 卡 HCCL 整机通信 | HCCL → 整机 · 32 卡 | `joint` | 每侧 16 卡。每个测试组合只从 OS1 启动一次 MPI 作业，生成一份联合报告 |

两侧分测支持每侧 8 卡，测量的是两个独立任务。跨 OS 的 8+8 联合 HCCL 和两侧同步起跑暂未提供。P2P 卡对、矩阵和 DMI 多卡并发均限定在各自 OS 内。

### 准备和注册

1. 在两套 OS 上[安装相同版本](#打包与分发)，各自执行 `chmod +x ascend-bench`、`python3 -m pip install -r requirements.txt` 和 `./ascend-bench --version`。确认各侧能用 `npu-smi info` 及所需的 DMI 或 HCCL 工具。
2. 在 OS1 配置可非交互登录 OS2 的 SSH 别名，例如 `bench-os2`。提前核实并保存主机指纹。用户名、端口和密钥路径由 OpenSSH 配置管理，站点文件不接收密码、私钥或任意命令。OS2 只需安装工具，无需启动第二个 Web 服务。
3. 在 OS1 按下例核对非交互环境，再选择 Shell 或 Web 注册。请把示例别名、目录、地址和卡号换成实际值。示例假定 OS2 的启动器是 `/opt/ascend-bench/ascend-bench`。

```bash
ssh -T -oBatchMode=yes -oStrictHostKeyChecking=yes bench-os2 /opt/ascend-bench/ascend-bench --version
./ascend-bench site register --name bench-32p --ssh bench-os2 --directory /opt/ascend-bench \
  --allow-os1 8,9,10,11,12,13,14,15 --allow-os2 0,1,2,3,4,5,6,7
./ascend-bench site status
./ascend-bench site doctor
./ascend-bench site pick --os both --count 8
```

也可复制 [站点 YAML 示例](examples/site.example.yaml)，编辑并运行 `./ascend-bench site register --config ./site.yaml`。注册只写本机配置。默认保存到 `~/.config/ascend-bench/site.yaml`，权限为 `0600`，可用 `BENCH_SITE` 或 `--site 路径` 切换站点。用 `site show` 查看，重新注册时显式加 `--replace`，用 `site remove` 仅移除配置。未授权的侧默认只读。

**32P 准备**　只有在获准使用两侧全部设备后，才将两侧授权都设为 `all`。同时填写 `os1_ip`、`os2_ip`、`nic`，或在注册命令中加 `--os1-ip 192.0.2.1 --os2-ip 192.0.2.2 --nic enp`。文档地址须替换。除别名连接外，需按 [HCCL 运行条件](#hccl-整机与双机测试) 配好到 OS2 实际 IPv4 的免交互 SSH 与指纹，确认 MPI 可启动远端进程。

### 从 Web 启动

在 OS1 执行。已注册的站点可直接用 `./ascend-bench web --dual` 只读查看资源。首次通过 Web 注册时，用下方命令指定连接目标和安装目录，登录后进入「设备与环境 → 硬件与组网」。填好站点名、两侧授权和可选的通信地址，点「保存并检查资源」即返回快速测试。已有配置与启动参数需要一致。

```bash
./ascend-bench web --dual --os2-ssh bench-os2 --os2-dir /opt/ascend-bench \
  --allow-devices 8,9,10,11,12,13,14,15 --allow-os2-devices 0,1,2,3,4,5,6,7
```

**日常测试**　通过[本地浏览器](#2-在本机浏览器访问)登录。已注册时直接进入「工作台 → 快速测试」。

1. 选 H2D、D2H、P2P 矩阵或算力。P2P 单卡对和 H2D + D2H 阶梯带宽放在「更多测试」。
2. 选择卡数。首次打开按可用卡组推荐，手动选择 16 卡后不会自动缩减。保留「自动选 OS」或在「执行设备」指定一侧。点「手动选卡」可以固定卡号，P2P 按源卡、目的卡顺序点击。两侧分测时可分别指定不同卡号。
3. 核对实际 OS、卡号和命令。按需修改测试档位或高级参数，也可点「编辑 YAML」继续编辑。确认用卡权限后点击「开始测试」。预览和刷新都不占卡，配置改变或手动刷新后需重新确认。
4. 在「任务与报告」查看进度、日志和性能体检。分测结果支持「查看另一侧结果」，复用某侧结果时仅保留该侧的配置。暂停、继续、停止在命令边界生效。

**整机 32 卡 HCCL**　先在站点中设置两侧地址、网卡及各侧全部 16 卡的授权。仅在获准使用整机后，在 OS1 启动下面的服务。请将文档地址替换成注册时的 OS2 IPv4。

```bash
./ascend-bench web --dual --allow-devices all --allow-os2-devices all \
  --peer 192.0.2.2 --results ./results
```

在「快速测试 → HCCL」选择「整机 · 32 卡」。系统锁定 OS1 和 OS2 各自的 0–15 号卡，隐藏单侧选择和手动选卡。可自选组合或点「银河 PR 全测」，详见[打流范围与结果](#hccl-快速测试与银河-pr-全测)。只测一侧时选择「单 OS · 16 卡」，2、4、8 卡在「小卡组」中选择。切回普通测试时移除联合设置。

![HCCL 整机 32 卡全测预览，两侧各 16 卡。模拟环境](docs/hccl-full-v332.png)

**查看与排查**　打开「设备与环境 → 硬件与组网」查看两侧卡表、SSH 状态、站点设置及环境一致性。点击「详细检查」补充 UB 端口和程序摘要。资源视图在前台约每 15 秒刷新。任一侧不满足整机条件时会提示原因，OS2 离线仍可指定 OS1 运行单侧任务。

**授权与方案**　`--allow-devices` 只设置 OS1 上限，OS2 单独使用 `--allow-os2-devices`。每侧的有效范围取站点授权、服务启动授权和设备可见范围的交集。修改站点名称时，未改动的授权范围不会被临时上限覆盖。任务启动时会复查权限、设备状态和命令。场景测试也支持自动选 OS、指定单侧和两侧分测。项目验收与普通 YAML 的本机选卡控件不会用 OS2 的卡号覆盖本机配置。

### 从 Shell 和 YAML 启动

交互菜单选 **15 双 OS 管理**。以下命令只预览。双 OS 预览需要读取目标侧的实际状态、授权和工具环境，不发起性能测试。核对后去掉 `--dry-run` 并按提示确认。单 OS 使用固定卡号的离线预览不受影响。

```bash
./ascend-bench scene health --os auto --count 8 --dry-run
./ascend-bench h2d --os os2 --devices 0,1 --backend acl --metric bw --dry-run
./ascend-bench run examples/dual-both.yaml --dry-run
./ascend-bench run examples/dual-pairs.yaml --dry-run
./ascend-bench run examples/dual-joint.yaml --dry-run
```

测试 YAML 只声明执行范围和测试项。下面是 [智能单侧健康检查](examples/dual-auto.yaml) 的简写。也可在原有本地方案的顶层加入 `placement` 或执行时加 `--os`，二者选其一。没有指定执行范围的普通方案继续在本地运行。

```yaml
placement: {os: auto}
scenario: health
settings: {devices: auto, count: 8, warmup: 0, repeat: 1}
```

| 示例 | 使用方法 |
|---|---|
| [两侧各测 8 卡](examples/dual-both.yaml) | `count` 按每侧计算。两边分别使用可用的 DMI 策略 |
| [两侧手动选卡](examples/dual-pairs.yaml) | `placement.devices` 中分别列出 OS1 和 OS2 的卡号，避免再写任务级固定卡号、`count` 或 `pool` |
| [32P AllReduce](examples/dual-joint.yaml) | 从注册站点读取地址和网卡，AIV、CCU 各一次 4 KiB，不能夹带本地测试 |

### 选卡、环境差异和断线处理

- **选卡**　`site pick` 只看资源，不要求安装 DMI。预览具体测试时还会核对依赖。排除未授权、占用、健康异常和状态不明的卡。自动选 8 卡要求完整的 0–7 或 8–15，16 卡要求一侧全空。小任务默认优先利用不足 8 张的空闲半组，保留完整半组。显式 `strategy: first` 则按编号选。多侧符合时依次优先考虑物理空闲卡更少、可选卡更少的一侧，最后优先 OS1。手动指定的卡号保持原样。Shell 加 `--wait 300` 可在确认前等待空闲，预览不会等待。
- **复查**　空闲快照不申请租约或预留设备。共享环境中须先取得相应卡组的使用权。启动时重新核对 OS 身份、卡组和计划，确认后发生变化不会自动换卡。每条命令运行前再查占用。OS2 断连时仍可指定 OS1。智能单侧可选择能完成整套任务的一侧。
- **对照**　`site status --json` 输出两侧卡表和基础环境，`site doctor --json` 增加工具摘要、Python、HCCL 算子和 UB 端口观察。缺失和未确认项分别标注。单侧任务按目标环境判定，两侧分测允许有差异并分别归档。32P 要求两侧 CANN 版本与路径、MPI 和 HCCL Test 目录、MPI 及所选算子文件摘要一致，并检查地址、网卡和完整卡组。诊断通过仍需实测链路和性能。
- **报告**　Shell 结果保存到 `results/dual-时间戳/{os1,os2,joint}/batch-*/` 中对应的目录。Web 的两侧分测分别生成主任务目录与同名 `-os2` 目录。自动基线匹配和验收合并区分执行侧。异常复测沿用原站点和卡号，切勿将远端结果当成本机任务直接续测。
- **取回**　远端通过固定的 SSH 入口接收测试配置。OS2 原始批次默认保存在 `~/.local/state/ascend-bench/runs/<任务编号>/`，可在 OS2 设置 `BENCH_NODE_RESULTS`。结束后校验文件摘要并回传，单批上限 512 MiB。断线时先查控制端日志或 `placement.json` 中的 32 位任务编号，用 `./ascend-bench site fetch 任务编号 --output ./recovered` 取回已结束的结果。该操作不会重新打流。未确认完成时先检查原任务，避免重复提交。

## 性能体检与异常复测

**在 Web 上查看**　打开「任务与报告」，选择一个已结束的任务。在「性能体检」按未达标、历史劣化、同组偏差、尖峰或执行失败筛选，点「定位指标」查看卡号、档位与对比值。展开「判定口径与历史来源」可核对阈值和实际引用的历史任务。

![模拟三卡阶梯带宽测试，150 项指标中有 3 项异常，支持定位和勾选复测](docs/health-v32.png)

**复测**　勾选要重跑的异常，点「复测已选」。未勾选时可复测筛选结果或全部可复测项。核对设备、命令和采样次数，确认用卡授权后启动。Web 会重查选中项和设备状态，授权范围不足、设备忙或报告发生变化时不会按旧预览启动。结果写入新批次，保留原始数据。

- 串行只复测对应设备或有向卡对。并发保留完整卡组，原生多卡和回退后的多进程分别重建。P2P 并发只复测原组中的有向卡对。HCCL 保留卡组、算子、模式、精度和数据量范围。自定义 MPI 和 HCCL 测试路径时，先用 `BENCH_MPI_HOME` 和 `BENCH_HCCL_DIR` 指向与原记录相同的工具目录。
- 同一命令产生的多个异常会合并。例如四卡 H2D 自动阶梯中，卡 9 的两档带宽异常只生成一个四卡阶梯任务。预热和正式轮次沿用原值。
- 检测到异常不会自动占卡。原始计划缺失的旧数据仅供分析。需要补齐缺失样本时，使用[项目验收](#项目验收)里的补测功能。

### 从 Shell 体检已有结果

运行 `./ascend-bench` 选 **14 性能体检与异常复测**，或用以下命令。把 `RESULT` 换成含 `rows.json`、`batch.json` 或 `web.json` 的结果目录，编号取自本次体检报告。`health` 只分析已有结果，`scene health` 会安排新测试。

```bash
RESULT=results/batch-20260101-120000-000000
./ascend-bench health "$RESULT"
./ascend-bench retest "$RESULT" --dry-run
./ascend-bench retest "$RESULT" --ids 1,2 --save selected.yaml
./ascend-bench run selected.yaml --dry-run
# 获得原卡组使用权后，交互确认并启动
./ascend-bench retest "$RESULT" --ids 1,2
```

报告包含 `health.html`、`health.json`、`体检明细.csv`，安装 openpyxl 后还会生成 `health.xlsx`。`health --output 目录` 可另存报告。`retest` 省略 `--ids` 时选择全部可复测项，`--save` 仅保存到新文件。使用 `--profile 规格名` 或 `--baseline 历史结果目录` 手工体检后，按编号复测时请传入相同选项。报告或历史参考已变化时请重新生成报告并核对编号。

### 在 YAML 中设置判定规则

以下配置保存为 `check.yaml`，运行 `./ascend-bench run check.yaml --dry-run` 预览。Web 可粘贴到「方案与 YAML」。示例使用商用版逐卡测试。把设备换成已获分配的卡号，并按实际硬件规格设置验收线。未设置目标时仍可筛查同组偏差、历史劣化和尖峰。

```yaml
name: 三卡带宽体检
settings: {devices: [8, 9, 10], edition: commercial, warmup: 1, repeat: 10}
health:
  peer_threshold: 10
  history_threshold: 5
  min_peers: 3
  method: mad
  spikes: true
tests:
  - {type: h2d, backend: acl, metric: bw}
  - {type: d2h, backend: acl, metric: bw}
```

| 判定项 | 默认规则 |
|---|---|
| 验收线 | 同单位手工 `target` 和 `unit` 优先，其次用硬件规格。按正式样本原始均值判定，时延不得高于上限，带宽和算力不得低于下限。不同档位应按规格分别设线 |
| 同组偏差 | 同一任务、实测方式、组别、方向、档位和单位至少有 3 个可比设备或有向卡对，含自身。相对组内中位数，带宽或算力降低、时延升高超过 10% 时提示。P2P 缺少拓扑分类或规格分组时跳过，HCCL 跳过此规则 |
| 历史劣化 | 从同目录最近 20 个更早的同类结果中，按子任务查找最近的完整匹配项。主机、CANN 路径和版本、工具、卡组、拓扑、采样及实测指标需可比。性能劣化超过 5% 时提示。条件不足则跳过 |
| 尖峰 | 每组至少 10 个成功样本，默认用 MAD，可改为 `iqr` 或设置 `spikes: false`。保留尖峰参与原始均值和验收 |
| 执行失败 | 单列失败命令及原因。缺样、无有效验收线分别列出，均不算达标或未达标 |

阈值以百分数填写。Shell 对应选项为 `--peer-threshold`、`--history-threshold`、`--min-peers`、`--method` 和 `--no-spikes`。同一指标触发多条规则只计一次异常。相对性能异常用于排查，不能据此认定硬件故障，也不直接改变验收结论。

**按编号复测**　将以下内容单独保存为 `retest.yaml`，先执行 `./ascend-bench run retest.yaml --dry-run`。Shell 中相对路径从该 YAML 所在目录起算。Web 只接受当前服务已有的 `web-...` 任务编号，关闭跟随选卡后使用。省略 `ids` 可选择全部可复测项。

```yaml
retest:
  source: results/batch-20260101-120000-000000
  ids: [1, 2]
```

## 获取源码

公开仓库可直接克隆。已有发布包可跳到「打包与分发」中的校验和解压步骤。

```bash
git clone https://github.com/RunhangZhang/ascend-bench.git
cd ascend-bench
```

## 开始使用

在 Linux 解压后进入 ascend-bench 目录。需要 Bash、Python 3.9+、npu-smi，以及所选项目需要的 DMI 或 HCCL 程序。安装下列依赖可使用 YAML 和 Excel。

```bash
chmod +x ascend-bench
python3 -m pip install -r requirements.txt
./ascend-bench --dry-run
./ascend-bench
```

启动器自动加载 /usr/local/Ascend 下 cann/set_env.sh 和 toolbox/set_env.sh（存在时）。路径不同可设置 CANN_ENV、TOOLBOX_ENV、BENCH_PYTHON。可通过 [环境准备](#环境准备) 核对两套 DMI 工具的位置。无 openpyxl 仍能输出 CSV、JSON，后续可在另一台有依赖的机器补导 Excel。

### 一键场景

![工作台场景测试，模拟双工具环境选中整机基础性能](docs/scenes-v31.png)

首次使用可以从健康检查开始。示例中的 8、9 等卡号都需要替换为本次获准使用的设备。固定卡号加 `--dry-run` 可在没有 NPU 的机器上预览。

```bash
./ascend-bench scenes
./ascend-bench scene health --edition commercial --devices 8,9 --dry-run
./ascend-bench scene health --devices 8,9
```

- **Web**　启动方式见下方「Web 快速测试」。登录后进入「工作台 → 场景测试」，选场景和卡号，核对「本次计划」后确认启动。可直接保存为项目，或点「展开到 YAML 编辑」调整每一项。
- **Shell**　运行 `./ascend-bench` 选 **13 场景一键测试**。也可运行 `./ascend-bench scene 场景名 --devices 8,9`。需要 PyYAML，生成 Excel 还需 openpyxl。
- **YAML**　用 `scenario` 代替 `tests`。下面的配置保存为 `basic.yaml`，执行 `./ascend-bench run basic.yaml --dry-run`。核对计划后去掉 `--dry-run` 执行。
- **结果**　场景调用批量执行器。Web 在「任务与报告」查看，Shell 默认写入 `results/batch-时间戳/`，包含 `report.html`、`batch.xlsx` 和各子任务目录。没有验收线时显示「未设目标」，PASS 只表示运行及解析成功。

```yaml
scenario: basic
settings:
  edition: commercial
  devices: [8, 9]
  warmup: 1
  repeat: 3
```

| 场景 | 选卡 | 默认预热 + 正式 | 具体测试 |
|---|---|---|---|
| `health` 快速健康检查 | 1 张起 | 0 + 1 | H2D、D2H 阶梯带宽与 FP16 算力 |
| `basic` 整机基础性能 | 2 张起 | 1 + 3 | 健康检查各项和 32 MiB URMA 有向矩阵，仅测所选卡 |
| `fabric` 卡间互联矩阵 | 2 张起 | 1 + 3 | 32 MiB URMA，N 张卡共 N × (N−1) 个有向卡对 |
| `concurrency` 多卡并发对照 | 2 张起 | 1 + 3 | 增强版，同一组卡依次测 H2D 和 D2H 的串行、仅原生、多进程 |
| `compute` 算力专项 | 1 张起 | 1 + 3 | FP16、BF16、FP32、FP8、INT8 |
| `hccl` HCCL 专项 | 2 / 4 / 8 / 16 张 | 0 + 3 | 单机 AIV、CCU 的 FP32 AllReduce，4 KiB 和 8 KiB，内部预热 3 次、迭代 10 次 |
| `acceptance` 项目交付验收 | 2 张起 | 1 + 3 | H2D / D2H、4 MiB URMA 矩阵、多精度算力，增强版增加独立时延 |

每个场景共用一组固定设备。`--warmup` 和 `--repeat` 可覆盖默认采样次数。`scene acceptance --profile 规格名` 可加载已保存的硬件验收线，使用历史数据和 Excel 回填请保存为项目。并发对照会实际请求三种模式，若工具拒绝原生多卡，此项失败后批次停止。HCCL 需核对网卡和 MPI 配置，若需改参数，可先展开场景。

```bash
./ascend-bench suite basic.yaml --save expanded.yaml
./ascend-bench run expanded.yaml --dry-run
```

### 智能选卡

例如只在获准的 8–11 号卡中找 2 张，优先同一拓扑组，最多等待 5 分钟。场景、单项 Shell、批次 YAML 和 Web 使用同一组匹配规则。

```bash
./ascend-bench scene basic --devices auto --count 2 --pool 8,9,10,11 --strategy topology --wait 300
./ascend-bench h2d --backend acl --metric bw --devices auto --count 2 --pool 8,9,10,11 --wait 300
```

```yaml
scenario: basic
settings:
  edition: auto
  devices: auto
  count: 2
  pool: [8, 9, 10, 11]
  strategy: topology
  wait: 300
```

| 参数 | 含义 |
|---|---|
| `devices: auto` | 普通任务默认 1 张，矩阵默认 2 张，场景默认使用所需最少卡数。单卡对测试用 `pair: auto`，固定选 2 张 |
| `count` | 匹配数量。卡数不足不会缩减。`cards` 仍是卡号范围上限，默认 16，表示 0–15 |
| `pool` | 限定自动选择的候选卡号，Web 还受服务的 `--allow-devices` 限制。Shell 在共享机上请显式指定授权范围 |
| `strategy` | 默认 `first` 按编号升序。`topology` 读取方案硬件规格或本机推荐规格的 `groups`，优先同组，找不到完整同组时按编号选 |
| `wait` | 默认 0 秒。Shell 和 YAML 在初次匹配时最多等待指定秒数，固定卡号后每次执行前仍按 `wait` 复查。预览不等待，自动选卡需读取实时状态 |

在 Web 的「智能选卡」中填写数量、候选卡号、策略和等待秒数，点击「匹配空闲卡」。等待期间可取消，匹配成功后仍需核对计划并授权启动。Web 的 YAML 自动选卡在预览时立即匹配，需要等卡请使用智能选卡面板。预览固定卡号，启动时设备变忙会拒绝本次提交。直接指定卡号时请去掉 `count`、`pool` 和 `strategy`。HCCL 单项和历史验收仍需固定设备，场景会先展开再生成固定方案。

**资源边界**　空闲匹配不占用资源，也不向租约中心申请资源。多人共用机器时，请先取得用卡权限。等待期间请保持 Web 页面打开。切换页面或更改参数会取消匹配。

![智能选卡从候选池中优先匹配同一拓扑组的设备，模拟环境](docs/picker-v31.png)

### Web 快速测试

在测试机上授权本次已分配的卡。下例仅授权 8–11 号卡。远程访问时按 [SSH 转发说明](#2-在本机浏览器访问) 连接。

```bash
./ascend-bench web --port 8080 --results ./results --allow-devices 8,9,10,11
```

1. 在浏览器中打开终端提示的地址，输入本次服务的访问码。
2. 在「工作台 → 快速测试」保留默认 H2D 带宽，点「4 卡」。页面从授权范围内选择健康空闲卡，右侧同步显示计划。需要指定卡号、方向或拓扑组时展开「手动选卡」。
3. 核对设备和计划，勾选用卡授权，点击「开始测试」。可用「查看命令」检查实际参数。原生多卡命令示例为 `ascend-dmi-ub --bw -t h2d -d 8,9,10,11 -q`。
4. 结束后页面直接展示本次结果。切换档位查看各卡数据，检查实际方式，按需下载批次 Excel 或打开完整报告。「复用配置」只还原参数，修改后需重新授权确认。

HCCL 和算力在首行直接选择，P2P 单卡对在「更多测试」中。DMI 项目展开「高级参数」可选时延、UBMEM 或 URMA、数据量、执行方式和重复次数。快速、标准、稳定性三个档位分别采用 0+1、2+5、5+30 次预热与正式采样。检查选卡或工具异常时可从右上角进入设备与环境。

### HCCL 快速测试与银河 PR 全测

1. 在「快速测试 → HCCL」选择通信规模。单 OS 选 16 卡需完整授权 0–15。双 OS 选「单 OS · 16 卡」后可指定 OS1、OS2 或自动匹配。跨两侧打流选择「整机 · 32 卡」，先按[双 OS 启动说明](#从-web-启动)配置站点和对端授权。
2. **全测**时点「银河 PR 全测」。保留当前卡组和执行位置，选中 11 个算子、4 种展开方式、FP32、完整阶梯和快速档。需要同时交付 16 卡和 32 卡数据时，按规模分两批执行。2、4、8 卡会显示「当前卡组全测」，仅使用已选卡组。
3. **自选**时在「展开方式」勾选一种或多种模式，点「选择算子」勾选算子。两处均可全选。选择数据类型和数据量，单档可选 1 KB 至 1 GB 的任意 2 次幂档位，阶梯按起止值逐档翻倍。点「完整阶梯」一次选中 21 档。切换展开方式、算子或通信规模时保留数据量。
4. 核对右侧「本次计划」「查看命令」。点「编辑 YAML」可继续调整或保存方案。确认有权使用所选设备，再点击「开始测试」。修改配置会撤销此前确认。要回到默认的 AIV、AllReduce、FP32、4 KB 和快速档，点「恢复单项」。

| 页面选项 | HCCL 参数 | 打流方式 |
|---|---|---|
| Default | `-a default` | 使用工具默认模式 |
| AIV | `-a aiv` | 请求 AIV |
| CCU | `-a ccu_sched` | 请求 CCU 调度模式，Shell 和 YAML 也接受 `ccu` |
| AICPU TS | `-a aicpu_ts` | 请求 AICPU TS |
| AIV + CCU | `-a aiv`、`-a ccu_sched` | 快捷选中这两项，按相同算子、卡组和档位分别打流 |

**如何核对数量**　每个算子与展开方式的组合每轮启动一次 MPI，阶梯在同一次作业中完成。全测默认外部预热 0 次、正式采样 1 次，单个规模共 11 × 4 = 44 次正式打流，每次 21 档，合计 924 个测量点。每个点输出时延和算法带宽。两侧分测时分别生成报告。查看「任务与报告 → 下载批次 Excel」中的「HCCL性能」和「AIV与CCU对比」。单轮只提供测量结果，至少 3 轮成功配对后才会给出模式建议。

下图选中 AllReduce、AllGather 和 AIV、AICPU TS。从 8 KB 到 1 MB 共 8 档，一轮有 4 次打流、32 个测量点。

![多选算子和展开方式，自定义阶梯。模拟环境](docs/hccl-selection-v332.png)

**在 Shell 或 YAML 中复跑**　单 OS 可直接预览命令。已注册双 OS 可在 OS1 预览 [16P 全测](examples/galaxy-hccl-16p.yaml)或 [32P 联合全测](examples/galaxy-hccl-32p.yaml)。16P 示例固定使用 OS1，改为 `placement: {os: os2}` 即可在 OS2 执行。也可把示例导入「方案与 YAML」。

```bash
# 单 OS 的完整预览
./ascend-bench hccl --ranks 16 --op all --mode all --dtype fp32 --size 1KB:1GB --dry-run

# 已注册的双 OS 站点
./ascend-bench run examples/galaxy-hccl-16p.yaml --dry-run
./ascend-bench run examples/galaxy-hccl-32p.yaml --dry-run
```

这里的全测仅覆盖银河 PR 的 HCCL 通信项目。需要把既有测试结果写入原表副本时，按[性能验收报告](#性能验收报告)分别选择同一站点和执行位置的历史记录。原有综合验收模板仍保留较小的 HCCL 用例集。

### 项目验收

以四卡带宽项目为例，先在工作台选好测试和设备，再打开「项目验收 → 新建项目」。也可以从「方案与 YAML」导入配置后点击「保存为项目」。

1. 填写项目名，选择当前工作台配置、预置模板或已有方案。核对 YAML 中的卡号。使用模板时按需勾选「用工作台选卡替换方案内卡号」。
2. 可选硬件规格与报告模板。新建规格在「设备与环境 → 硬件与组网 → 新建指标基线」。工作簿及映射在「手动验收与模板管理」中保存。未指定模板仍会生成标准 Excel 和 HTML。
3. 点击「保存并查看覆盖率」。保存时固定方案、卡号、验收线和所选报告模板的副本。查看覆盖率只读取数据。下次从「继续上次的工作」进入，或在项目列表切换。项目设置中改名另存，删除项目保留历史结果。
4. 查看已覆盖数量、缺失档位、采样进度以及历史来源的采用或排除原因。已有数据齐全时直接生成报告，不占卡。有缺口时核对计划并确认授权后补测，也可改为全部重测。
5. 无需打流时直接在项目页面下载。实际运行后在「任务与报告」查看结果和验收文件。自定义映射生成 `project.xlsx`，银河 PR 自动识别生成 `galaxy.xlsx`。回填只写副本，默认只填空白格。在「未达标」和「缺样」之间切换，查看对应卡号、档位和偏差。

**数据覆盖率** = 采齐的指标数 ÷ 方案指标总数。**验收达标率** = 达标数 ÷（达标数 + 未达标数）。采齐但未设置有效验收线的指标只计入覆盖率。没有可判定项时达标率显示为「—」。多个任务按指标数汇总，先合计分子和分母，再计算百分比。

例如下图计划验收 8 项，采齐 7 项，其中 4 项达标、3 项未达标，另有 1 项缺样。覆盖率为 7/8 = 87.5%，达标率为 4/7 = 57.14%。使用 `./ascend-bench accept 方案.yaml --history 结果目录` 可按同一口径离线汇总。Excel 的「验收概览」、HTML 和 `acceptance.json` 的 `rates` 字段均包含这两项比率。

![模拟项目的覆盖率和达标率，展开未达标档位查看偏差](docs/acceptance-v32.png)

![模拟四卡 H2D 验收，96 项已覆盖，4 个缺失指标合并为一个完整补测任务](docs/project-missing.png)

**为什么四个缺口只补测一个任务？** 四卡 ACL 每卡 25 个档位，共 100 项。一个并发轮次的 64 KB 档少了一张卡的记录时，这组 4 个结果不能作为同一批完整数据使用。补测保留四卡组，并按工具要求运行整个自动阶梯。不会把不同轮次缺失的卡号相互拼接。固定卡组变忙时需要等待，快速测试则可主动重新匹配。

**历史选择**　自动匹配检查实测工具、主机、记录的 CANN 路径和版本、设备组、指标、档位、预热次数和 HCCL 通信配置。串行、原生多卡、多进程并发分别统计。其他验收项目的数据默认不参与。对于缺少必要环境记录的旧数据，请核对后在项目设置关闭自动匹配，明确选择批次或单项。已确认冲突的记录仍会排除。需要直接合并历史时也可用[手动验收](#性能验收报告)。

**存放位置**　项目保存在 `<results>/.ascend-projects/`。原始样本仍在各批次目录内，迁移请保留整个结果目录。项目可能包含模板原件的副本，请按项目数据管理，不要提交到源码仓库。

### 结果与基线

「任务与报告」合并运行进度、历史结果和对比入口。自动对比从最近 20 个更早的 Web 任务中寻找完整成功、环境记录、预热与轮次、实测方式、卡组及指标键相符的子任务。默认变化阈值为 5%，带宽和算力看增幅，时延看降幅。不同环境或缺少可比记录时，可手动选择两份单项报告并复核条件。

![模拟四卡结果页，分卡均值、实测方式和历史基线](docs/run-result.png)

## 多卡并发

本节的原生多卡和多进程示例适用于增强版，商用版自动使用串行。

H2D、D2H 带宽和时延、算力测试默认以一条命令传入所选卡号。选中 8、9、10、11 四张卡时，H2D ACL 带宽的首条命令如下。

```bash
ascend-dmi-ub --bw -t h2d -d 8,9,10,11 -q
```

### Web 和交互菜单

1. 在「工作台 → 快速测试」选择测试项和卡数。「高级参数」中默认选择「自动 · 原生优先」，整组测试时将「每组卡数上限」留空。
2. 「本次计划」自动刷新。点击「查看命令」可检查设备列表和备选命令，确认使用权后启动。自动模式仅在工具明确拒绝设备列表时回退。
3. 在「任务与报告」查看是否发生回退，在报告的「实测方式」和「设备组」核对结果。「方案与 YAML」中跟随工作台选卡仅替换设备，调度策略来自方案。
4. Shell 交互菜单可在选取多个设备后输入调度策略。需要精确控制分组时，也可直接用下面的命令或 YAML。

| 执行策略 `execution` | 四卡 H2D、D2H 或算力的行为 |
|---|---|
| `auto`（默认） | 首次预热或实测直接用 `-d 8,9,10,11`。底层工具明确拒绝设备列表时，复查全部卡空闲后回退到四个独立进程。 |
| `native` | 只执行整组原生命令。拒绝列表或结果无效时记录失败，适合确认原生支持情况。 |
| `parallel` | 直接同时启动四条单卡命令，分别使用 `-d 8`、`-d 9`、`-d 10`、`-d 11`。 |
| `serial` | 逐卡依次执行，获得独立参考值。 |

`concurrency` 取 1–256，默认留空。`auto` 下限制每组卡数，设为 2 会依次测 8,9 和 10,11 两组。`parallel` 下限制并发进程数，至少为 2，且须存在可并发的命令。`native` 保留整组，`serial` 逐卡执行，两者忽略上限。单卡或分组后落单的卡按独立样本统计。不同 YAML 任务依次执行，同时测多张卡要把卡号写在同一任务里。

P2P 单卡对保留源卡、目的卡语义。矩阵在 `auto` 下并发运行设备互不冲突的有向卡对，上限按命令数计算。HCCL 保留集合通信。两类测试均不做设备列表回退。UBMEM 直接使用独立的 `ascend-dmi-ub`。

### Shell 和 YAML

```bash
# 只预览，核实设备和使用时段后再去掉 --dry-run
./ascend-bench h2d --backend acl --metric bw --devices 8,9,10,11 --execution auto --dry-run
./ascend-bench d2h --metric latency --size 4KB --devices 8,9,10,11 --execution native --dry-run
./ascend-bench h2d --backend acl --metric bw --devices 8,9,10,11 --execution parallel --concurrency 4 --dry-run
./ascend-bench h2d --backend acl --metric bw --devices 8,9,10,11 --execution serial --dry-run
```

将下面的对照方案保存为 `compare.yaml`。每个任务可覆盖 `settings` 中的默认策略。这里显式指定三种方式，便于发现某种方式无法运行的情况。日常自动测试可只保留第一项作参考，再把第二项改为 `auto`，删除第三项。

```yaml
name: 四卡 H2D ACL 带宽对照
settings: {devices: [8, 9, 10, 11], warmup: 1, repeat: 3, execution: auto}
tests:
  - {type: h2d, backend: acl, metric: bw, execution: serial}
  - {type: h2d, backend: acl, metric: bw, execution: native}
  - {type: h2d, backend: acl, metric: bw, execution: parallel}
```

```bash
./ascend-bench run compare.yaml --dry-run
./ascend-bench accept compare.yaml --action test
```

### 回退和续测

- 自动策略只识别明确拒绝多设备参数的诊断，包括 `Failed to check 'device' option, the value of device is invalid.`。设备忙或无法确认空闲时暂停。命令超时、权限错误、未知错误、结果缺卡或重复、方向错误、各卡档位不一致都会保留失败记录。此类失败不会触发另一轮多进程测试。
- 首次成功的原生命令直接计入对应的预热或实测，不额外探测。原生多卡输出必须能按卡号归属，禁止根据输出顺序推断。只提供汇总值的版本可显式选 `parallel`，前提是该环境允许多进程。
- 同一子任务内，相同测试类型、后端、指标和设备列表沿用首次确认的方式。`routes.json` 记录选择和首次命令，回退时另记原生退出码及拒绝日志文件名。原始输出和错误分别保存在 `.log` 与 `.err`。自动回退的多个进程共用一个计划进度，拒绝列表的尝试和预热都不计入正式样本。
- 每次预热、实测和回退前复查空闲。空闲检查无法预约资源。`resume` 恢复未完成计划，`retry` 重跑失败组。续测时会比较完整命令计划，工具或参数发生变化会停止续测。新建任务若未指定策略，使用新版 `auto`。

### 三种实测方式的统计口径

| 实测方式 | 设备组示例 | 如何解读 |
|---|---|---|
| 串行 | `8` | 分卡、分规格统计。各卡均值之和只作串行参考。 |
| 原生多卡 | `native:8+9+10+11` | 一条命令，按返回的设备号统计。参与命令为 1，命令共同窗口留空。 |
| 多进程并发 | `parallel:8+9+10+11` | 直接选择和自动回退都归到这里。按进程记录主机侧起止时间，四卡需四条命令全部成功且存在共同窗口。 |

- 「并发统计」按轮次和实际组计算均值、最低、最高和总体变异系数。只有同组、同档、完整的带宽和算力可求和估计。**时延不相加**。`wave-*.json` 的时间窗口包含进程启动和退出，不能证明内核或 ACL 各档同步。原生命令也无法从外部验证设备内部并发程度。
- 「性能验收报告 → 并发对照」分别计算两种并发方式的保持率。计算式为同组各卡均值之和 ÷ 同卡同规格串行均值之和 × 100%。缺串行参考时保持率留空。合并历史时请选择相同主机、版本、拓扑与采样条件。
- 统计、历史基线比较和自定义单元格映射按完整设备组区分。自动合并保留两种并发结果，补测优先沿用已有原生组，其次沿用已有多进程组。要分别补齐两种方式，显式填写两项。银河 PR 模板中同一位置命中多种并发方式时会跳过并提示。16 卡算力要求同组集齐 0–15 卡，矩阵并发卡对不写入独立 P2P 汇总。

## 报告模板管理

首次保存项目工作簿后，Web 和 Shell 可共用同一份默认模板。选择测试方案、合并历史或补测缺失项时均可回填。测试方案决定采集哪些数据，报告模板决定把已有结果写到哪里。

### Web 快速上手

1. 打开「工作台 → 项目验收 → 手动验收与模板管理 → 交付文件 → 报告模板管理」。输入唯一名称，例如「东莞 16P」，选择可信的 .xlsx 文件（最大 8 MiB，无宏、无加密）。
2. 之前的银河 PR 原表选「银河 PR 自动识别」。其他项目选「自定义指标映射」，先从以前的报告下载 acceptance.json，在这里读取、选择指标、点击「添加映射」，填入工作表名和目标格，例如「实测」和 B2。也可直接点「添加映射」手填。每个目标格添加一条。
3. 勾选「保存后设为默认」，点击「保存模板」。以后打开验收页会预选默认项。可以切换其他项目、选择「不回填」或临时上传银河 PR 原表。临时上传优先。
4. 首次建议合并已有数据，下载 project.xlsx（自定义）或 galaxy.xlsx（银河 PR），核对 acceptance.xlsx 的「报告模板」和「回填记录」。确认后再做整批测试。
5. 修改映射时，选择模板并点「编辑所选」。不上传新文件即可沿用原工作簿，换名称保存可另存为新项目。同名替换需要确认。支持切换默认、取消默认和删除。删除默认模板后需重新指定默认项。

### Shell 示例

交互菜单进入「12 性能验收报告 → 4 报告模板管理」后输入下列 report-template 后面的子命令。也可直接执行以下命令。文件名和历史目录请换成自己的路径。

```bash
./ascend-bench report-template save 银河PR 原表.xlsx --default
./ascend-bench report-template list
./ascend-bench accept --history results/旧批次

# 自定义模板中需要有名为「实测」的工作表
cat > mapping.json <<'JSON'
[
  {"sheet":"实测","cell":"B2","kind":"h2d","backend":"default","metric":"latency","group":"8","device":"8","size":"4096","item":"时延","unit":"ns"},
  {"sheet":"实测","cell":"C2","kind":"d2h","metric":"latency","device":"8","size":"4096","unit":"ns"}
]
JSON
./ascend-bench report-template save 项目B 项目B.xlsx --mapping mapping.json
./ascend-bench report-template show 项目B
./ascend-bench accept --history results/旧批次 --report-template 项目B
./ascend-bench report-template default 项目B
./ascend-bench accept --history results/旧批次 --no-template
# 可选管理操作
# ./ascend-bench report-template save 项目B 新版.xlsx --mapping mapping.json --replace
# ./ascend-bench report-template clear
# ./ascend-bench report-template delete 项目B
```

- 映射为 1–1000 条 JSON 对象组成的数组，值均为字符串。sheet、cell、kind、metric、unit 必填。kind、backend、metric、group、device、size、item、unit 依次对应「性能验收」前八列，按原值精确匹配，size 使用字节数或精度。可选字段省略或留空即不限制。不会换算单位。
- 每格只接收唯一匹配且样本充足的指标原始均值。无样本或匹配多组会跳过并记录。不允许重复目标格，合并区域请选左上角。默认只写空格，--overwrite 允许更新副本里的数字，公式和文字保留。自定义模板由 openpyxl 读写，请先用副本检查复杂图形、控件和其他扩展格式。银河 PR 自动模式继续直接更新原表 XML。
- 默认库在运行工具的服务器账户下 ~/.ascend-bench/report-templates/library.db，可设置 BENCH_REPORT_TEMPLATES 指定目录。容器重建前请挂载持久目录。Web 与 Shell 需指向同一个库。库中含原表，Web 测试任务目录也会保存模板快照。请限制目录和 Web 访问码的使用范围，登录用户可管理共享模板。删除模板不会清除既有报告及任务快照。

## 性能验收报告

Web 和 Shell 使用同一套验收逻辑。支持按方案一键测试、多个历史批次合并、补齐缺失的成功轮次，以及在银河 PR 工作簿副本中回填指标。先安装 requirements.txt 中的 PyYAML 和 openpyxl。验收输入为本工具生成的原始 rows.json 和关联任务元数据，单独的历史 Excel 汇总表不能代替原始样本。

### Web 操作

1. 进入「工作台 → 项目验收 → 手动验收与模板管理」。选择「合并历史」可在只读服务中使用。勾选历史批次或单项，选择「仅历史 · 全部指标」即可合并。选择具体目标方案时只统计方案要求的指标并列出缺样项。
2. 如需测试新数据，先在工作台选择已分配的空闲卡，回到手动验收页选择「一键测试」或「复用历史 · 仅补缺失项」，选择目标方案。按需勾选「沿用工作台选卡」，未勾选时使用模板原有卡号。整机方案保留固定卡组。
3. 自定义方案可先在「工作台 → 方案与 YAML」载入 YAML 或标准测试方案 Excel，完成编辑后应用，再选「工作台当前 YAML」。验收规格可单独选择。方案内手工目标优先。
4. 如需回填，可选择已保存的报告模板或上传可信的银河 PR 原始 .xlsx 工作簿。多卡对可填写有向卡对，例如 2,3。默认保留已有数值，勾选允许替换后才会更新副本中匹配的数字。
5. 合并后直接下载报告。全测和补测需核对命令、卡号和用卡权限再启动。完成后在本次任务查看验收报告，或在「任务与报告 → 全部报告」筛选 `/acceptance/`。

### Shell 操作

运行 `./ascend-bench`，选择 **12 性能验收报告**。也可以用下列命令。示例路径和卡号请换成实际值。

```bash
# 合并两个历史批次并回填工作簿副本，不启动打流
./ascend-bench accept --history results/batch-A results/web-B/batch-C \
  --galaxy ./galaxy-original.xlsx --galaxy-pair 2,3

# 全测前先预览。已获分配后去掉 --dry-run，确认命令后执行
./ascend-bench accept templates/acceptance.yaml --action test --devices 8,9 --dry-run

# 按目标方案筛选历史数据并生成缺样清单
./ascend-bench accept templates/quick.yaml --devices 8 --history results/batch-A

# 复用原始样本，仅执行缺失项。全部满足则不占卡
./ascend-bench accept templates/quick.yaml --devices 8 --action missing \
  --history results/batch-A results/batch-B --galaxy ./galaxy-original.xlsx
```

`--action` 支持 merge（默认）、test 和 missing。test 不接收历史数据。missing 至少需要一份历史来源。可用 --profile 指定已保存的硬件规格，用 --output 指定结果根目录。--overwrite 仅允许在工作簿副本中更新已有数字。--dry-run 只预览，不生成最终报告。验收方案需要固定卡号，避免 auto 导致历史匹配和执行卡号不一致。

### 测试范围

| 模板 | 范围 |
|---|---|
| [quick.yaml](templates/quick.yaml) | 单卡 H2D、D2H 4 KB 时延，推荐首次验证 |
| [acceptance.yaml](templates/acceptance.yaml) | 双卡 H2D、D2H 阶梯带宽和时延、URMA 双向卡对矩阵、四种精度算力，预热 1 次、实测 3 次 |
| [galaxy_16p.yaml](templates/galaxy_16p.yaml) | **需要完整 16 卡**。多卡算力、ACL 阶梯、时延、2 → 3 URMA、16P AIV 与 CCU 的 FP32 AllReduce，含 4 KB 和 1 GB |
| [galaxy_16p_ub.yaml](templates/galaxy_16p_ub.yaml) | 完整 16 卡方案另加 UBMEM 八组搬运拓扑和有向卡对，需准备两套 DMI 程序 |

整机模板的设备分组是示例，运行前应核对实际拓扑与授权。双机请使用单独的 hccl_32p.yaml 并替换示例地址与网卡。不会自动扩展到其他节点。Web 沿用授权列表、预览票据、启动前及每条命令前的占用检查。

### 合并与补测口径

- 按测试类型、通信方式、指标、设备组、设备或有向卡对、字节或精度、项目和单位匹配。相同 rows.json 路径只计算一次。不同路径即使是复制件也会被计为独立来源。仅成功样本参与等权算术平均，预热、失败记录不计。未剔除尖峰。
- 已知不同主机或不同双机对端的结果拒绝合并。缺少主机元数据时标为未知。请自行确认同一机器的芯片、拓扑、驱动、CANN 等版本和测试条件可比。补测前确认相关历史任务已完成。
- 每个指标用目标轮数减已有成功样本数。单条命令同时产出多个指标时，按最大缺口执行，伴随输出的有效样本一并统计。例如 P2P 单向和双向带宽共用一次命令。ACL 按 2 B 至 32 MB 的 25 档检查，缺档须重新跑所在卡的整条阶梯。其他版本工具若未提供某档仍会显示缺样。HCCL 可按单档补测。
- 缺样、未设置验收线和未达标分别展示。未达到目标值不会自动重跑。中途暂停或失败后，可将之前的来源与本轮新增批次一同选中再次补测。单份补测计划上限 256 项，超出时按卡组或测试方向拆分。

### 输出和原表映射

仅合并时写入 results/accept-时间戳/，实际测试时写入批次目录的 acceptance/。acceptance.xlsx 包含性能验收、缺失项、数据来源和可选的回填记录、硬件规格；report.html 供浏览，acceptance.json 供后续处理。galaxy.xlsx 是原表副本。报告包含本机路径与环境信息，外发前请检查。

- 支持银河 PR 伙伴出口降 bin 测试表的「性能规格数据」、H2D/D2H 阶梯与 UBMEM 明细、超内 HCCL 及对应实测表。依据表头、单位和设备标识识别，支持原表中的共享字符串和内联字符串。仅接受无宏、未加密、最大 8 MiB 的可信 .xlsx 文件。原表由用户提供，仓库不包含实机工作簿。
- 16 卡算力需同组并发且集齐 0–15 卡才写总值和每卡平均。搬运带宽按卡组、卡号、档位匹配，组内均值需完整卡组。单卡 ACL 结果不会冒充并发多卡拓扑。P2P 汇总遇到多个卡对时跳过歧义项，或按指定方向筛选。HCCL 按 16P/32P FP32 默认迭代口径匹配，1 GB 对应汇总区，成套时延和算法带宽可补充缺少的明细行。
- 只写成功且样本足够的数值。默认填空及追加匹配的 HCCL 明细，不替换已有数字；覆盖选项作用于所有匹配区域，包括汇总及明细。保留公式、文本、图片和未匹配工作表。不会生成 MC2、HBM、推理等本工具没有采集的数据。请以「回填记录」核对每个地址、旧值、新值和跳过原因。

## 在页面填写验收基线

页面提供 16 个常用指标，包括 H2D、D2H 和 P2P 的 UBMEM 指标。编辑规格无需占卡。在仓库目录执行以下命令，然后按 [Web 测试平台](#web-测试平台) 的说明登录。

```bash
./ascend-bench web --port 8080
```

未指定授权卡号时可以管理规格和预览测试。要执行测试，请按实际分配的卡号重新启动服务。

进入 **设备与环境 → 硬件与组网 → 新建指标基线**，填写规格名称，确认每机卡数和节点数。勾选指标后填入基线值和比例，页面会显示验收线。默认比例为 100%，无预设性能数值。点击「保存到规格库」，再点「用于方案与 YAML」，选择测试模板并点击「按规格生成」。

| 常用指标 | 匹配档位 | 方向 |
|---|---|---|
| H2D、D2H ACL 带宽 | 单卡 32 MB 阶梯档 | GB/s 下限 |
| H2D、D2H UBMEM 带宽 | 单卡 4 KB | GB/s 下限 |
| H2D、D2H 时延 | 单卡 4 KB | ns 上限 |
| P2P URMA 单向、双向带宽及时延 | 带宽 4 MB，时延 4 KB | GB/s 下限、ns 上限 |
| FP16、BF16 算力 | 单卡 | TFLOPS 下限 |
| 16 卡 FP32 AllReduce 时延 | AIV、CCU 各 4 KB，默认迭代设置 | μs 上限 |
| P2P UBMEM 单向、双向带宽及时延 | 4 KB | GB/s 下限、ns 上限 |

例如带宽基线 100 GB/s、比例 90% 对应下限 90 GB/s，时延基线 2000 ns、比例 110% 对应上限 2200 ns。只匹配相应档位，其他数据量需另设规则。自动阶梯按实测档位匹配。任务中已手填的验收线优先。

在规格库中选中规格并点「编辑当前基线」。修改名称可另存，覆盖原规格需确认。取消勾选会移除对应的常用规则，其他自定义规则保留。Excel 和 YAML 仍可导入。这里维护的是规格验收线，历史报告间的「基线对比」保持独立。

## 在 Web 页面选卡

如果当前操作者获准使用本机全部 16 张卡，启动时可一次授权整个范围。共享服务器上仅获分配部分设备时请改用 `--allow-devices 8,9` 等明确列表。省略授权参数仍是只读预览模式。

```bash
./ascend-bench web --allow-devices all --port 8080
```

登录后打开「工作台 → 快速测试 → 手动选卡」。授权范围和可选卡数分开显示。`all` 覆盖本版支持的物理编号 0–15，不会预约卡或自动启动任务。页面只允许选中探测到的、已授权且健康空闲的设备。

| 操作 | 行为 |
|---|---|
| 全选空闲卡 / 清空 | 替换或清空当前选择，不会随后台刷新自动增加卡号 |
| 智能选卡 | 可限制卡号、指定数量，按编号或拓扑分组推荐。支持等待与取消 |
| 按拓扑组选卡 | 在「拓扑来源」选择已导入的硬件规格，再选完整卡组。分组取自 groups，例如 `8,9;10,11`。含忙碌、缺失或未授权设备的组不可选 |
| 手动选卡 | 点击卡片选中或取消。P2P 需要两张卡，先点源卡，再点目的卡。矩阵至少需要两张卡 |

**快速测试**直接使用工作台选择。**方案与 YAML**默认保留原配置。勾选「跟随工作台选卡」后，工作台选择会用于所有保留任务的预览、执行、保存 YAML 和导出 Excel。原始编辑框不改写，取消勾选即可恢复方案中的设备配置。拓扑来源仅用于选卡，验收规则仍由「硬件规格」和「按规格生成」控制。

例如只测 9 → 8，先清空，依次点 9、8，进入「方案与 YAML」，选 P2P 指定卡对模板，勾选跟随。预览应显示 `--ds 9 --dd 8`。小卡组 HCCL 必须按升序选足模板要求的卡数。整机或双机 HCCL 保留固定资源范围，需关闭跟随并核对原方案。混合方案中任一任务不兼容时，预览会提示调整。

选卡变化会使旧预览失效。已选设备变忙时不会替换成其他设备。启动前服务会重新获取设备状态，每条预热和正式命令前也会检查。检查无法覆盖两次采样之间的状态变化，也无法识别所有尚未绑定设备的启动中作业，请先核实调度和使用权。

V2.2.1 通过 86 项离线测试。浏览器模拟验证了全选、清空、定量推荐、拓扑组选卡、方案和导出联动，以及预览后设备变忙时拒绝启动。未连接真实 NPU。

## 推荐参数与硬件规格

V2.2.0 通过 82 项离线自动化测试，覆盖 20 个新增模板的命令参数、卡号、方向、预热和重复次数。浏览器用模拟设备验证六类默认配置、规格导入、诊断、组网和测试报告。共享服务器处于占用状态，本版未做真实 NPU 复测。使用前请核对本机工具版本和实际命令。

### 推荐参数与测试说明

运行 `./ascend-bench`，选择 **11 推荐参数测试**。回车使用 H2D 阶梯带宽，输入 `l` 可改测时延。Web 在「工作台 → 快速测试 → 高级参数」展示测试方向、指标、工具和性能方向。切换测试类型或点击「恢复推荐参数」重新填写默认值。快速验证、标准测试、稳定性分别预热 0、2、5 次，正式执行 1、5、30 次。

| 类型 | 初始值 | 范围 |
|---|---|---|
| H2D、D2H | ACL 自动阶梯带宽，切到时延为 4 KB | 单卡 |
| P2P、矩阵 | URMA 带宽 4 MB，时延及 UBMEM 默认 4 KB | 源卡和目的卡，或全部有向卡对 |
| 算力 | FP16 | 单卡 |
| HCCL | AIV、AllReduce、FP32、4 KB | 双卡 |

Web 只推荐授权范围内显示健康空闲的卡。卡数不足时不会扩大授权。Shell 推荐根据设备快照选卡，必须先确认资源使用权。空闲快照无法识别尚未绑定设备的启动中作业，使用共享机器时请核对调度和预约。

### 按方向和范围选择模板

Web 在「方案与 YAML」选择 H2D、D2H、P2P 或 HCCL。Shell 选 **8 测试方案与表格验收**，或用 `./ascend-bench templates` 查看全部 34 个模板。多卡模板默认原生优先，文件名中的 each 保留兼容性。需要逐卡串行时请设 execution 为 serial。模板中的 0、1 是示例卡号，使用前请替换。

| 模板前缀 | 方式 | 范围后缀 |
|---|---|---|
| h2d、d2h | acl_bw、default_latency | single、each |
| h2d、d2h | ubmem_bw | single、group |
| p2p | urma_bw、urma_latency、ubmem_bw、ubmem_latency | pair、matrix |

H2D、D2H 的 ACL 阶梯通过当前 DMI 程序的 --bw 自动生成，省略 `-s`。P2P URMA 带宽不传 --ms，URMA 时延传 --ms URMA。UBMEM 使用独立的 ascend-dmi-ub，带宽传 --ms UBMemory，时延不传 --ms。实际通信路径需结合设备和工具版本确认。

### 一次导入硬件规格，按方案生成验收线

Web 打开「设备与环境 → 硬件与组网」，先导出示例，编辑后导入，按需设为推荐规格。点击「用于方案与 YAML」，选择模板，勾选「跟随工作台选卡」或在「选择任务与验收线」里替换卡号并应用，再点击「按规格生成」。确认预览中的卡号、命令和目标后才启动。推荐规格只预选，仍需点击生成。

Shell 选 **10 硬件规格库** 管理 Excel 或 YAML，选 **8** 应用推荐规格。非交互命令显式指定 --profile。以下只生成文件、预览命令，不执行性能测试。

```bash
./ascend-bench profiles --export hw.xlsx
# 按实际规格编辑，再导入。若已更名，后续命令也需要使用新名称
./ascend-bench profiles --import hw.xlsx --default 示例规格
./ascend-bench suite templates/quick.yaml --devices 8 --profile 示例规格 --save demo.xlsx
./ascend-bench run demo.xlsx --dry-run
./ascend-bench run templates/p2p_urma_bw_matrix.yaml --profile 示例规格 --dry-run
```

规格保存在当前账号的 ~/.config/ascend-bench/profiles，可用 BENCH_PROFILES 指定独立目录。修改后重新导入需显式 --replace，另存时请更改规格名称。仅导入可信文件。已生成的方案内嵌规格快照，重新导入库不会改写旧报告。

- 「硬件规格」表使用 name、chip、cards、nodes、fabric、groups。cards 为每机卡数。groups 使用分号划分组、英文逗号分隔组内卡号，例如 `0,1;2,3`。物理分组必须依据真实硬件资料填写。
- 「性能规格」表每行一条规则。type 使用 h2d、d2h、p2p、flops 或 hccl。矩阵按 p2p 卡对匹配。unit、expected 必填。percent 默认 100，示例中 2000 ns × 110% 得 2200 ns 上限，带宽 100 GB/s × 90% 得 90 GB/s 下限。示例值不代表硬件标称性能。
- backend、metric、scope、size、item 可留空。scope 允许 single、multi、same、cross、具体设备组如 `8,9` 或 HCCL 卡数如 `16P`。size 可填字节、4KB 等档位或 fp16 等精度。item 区分单向、双向、算法带宽、时延等。具体字段请参照「性能分布」中的方式、指标、设备组和项目列。
- 手工目标优先。规格候选按匹配具体程度计分，精确设备组 3 分，同组或跨组 2 分，其他指定范围 1 分，其他可选字段每指定一项加 1 分。同分不同目标标为规格冲突。未匹配项仅采集，逐档验收结果及来源见 batch.xlsx 的「验收明细」。预览最多展示每项 16 个验收点，自动阶梯按实际输出档位匹配。

### 分组诊断和组网

Shell 选 **7** 或运行 `./ascend-bench doctor`，加 --details 展开证据。Web 在「环境诊断」按组展开，HCCL 打流工具一项汇总算子二进制与相关依赖。依赖通过不能证明打流成功，双机仍须检查对端及 SSH。

Shell 选 **9**，或运行 `./ascend-bench network --profile 示例规格`。Web 在「设备与环境 → 硬件与组网」刷新探测。展示本机 CPU、NUMA、网卡地址和状态、NPU 表、版本及驱动拓扑原文。缺失数据标记为未知。组网模式和同组、跨组矩阵来自导入规格，不按卡号推测 FullMeshV2 或 die 分组。

## 环境准备

### 路径与环境变量

P2P URMA 依赖标准工具，其他 DMI 测试依赖独立的 UB 工具。可只准备当前项目需要的程序。完整测试与全协议矩阵需同时准备两者。HCCL 仍使用自己的打流程序，UB 链路诊断不依赖 UBMEM 性能工具。

| 组件 | 默认查找方式 | 多版本环境指定方法 |
| --- | --- | --- |
| CANN | 加载 /usr/local/Ascend/cann/set_env.sh，识别已加载环境、cann 以及旧版 ascend-toolkit/latest 布局 | BENCH_CANN_HOME 指向 CANN 根目录，CANN_ENV 可单独指定脚本 |
| Toolbox | 加载 /usr/local/Ascend/toolbox/set_env.sh | BENCH_TOOLBOX_HOME 指向 Toolbox 根目录，TOOLBOX_ENV 可单独指定脚本 |
| Ascend-DMI | 先检查 PATH，再检查 Toolbox 下的 latest/Ascend-DMI/bin、Ascend-DMI/bin 和唯一的版本目录，兼容 ASCEND-DMI 大写目录 | BENCH_DMI_DIR 直接指向所需工具所在的 bin 目录，优先于 PATH |
| HCCL | 从 CANN 的 tools/hccl_test 查找 | BENCH_HCCL_DIR 或 --hccl-dir |

通常无需设置路径。若存在多个版本且未选中有效默认版本，请在当前终端显式指定路径，避免不同版本混用。例如：

```bash
export BENCH_CANN_HOME=/usr/local/Ascend/cann
export BENCH_DMI_DIR=/usr/local/Ascend/toolbox/latest/Ascend-DMI/bin
./ascend-bench doctor --target h2d
```

### DMI 工具准备与检查

商用环境只需标准 ascend-dmi。下方目录示例展示完整增强版配置。建议使用同一平台和 Toolbox 版本的两个匹配程序。安装包不附带厂商二进制，也不会改写系统目录。不要把标准 `ascend-dmi` 复制或软链接成 `ascend-dmi-ub`。

```text
Ascend-DMI/bin/
├── ascend-dmi
└── ascend-dmi-ub
```

```bash
# 只读检查依赖。增强版 P2P 诊断覆盖两种协议，H2D 诊断只要求对应工具
./ascend-bench doctor --target p2p
./ascend-bench doctor --target h2d

# 先预览四卡 UBMEM 定长带宽。运行前换成自己获准使用的空闲卡
./ascend-bench h2d --backend ubmem --metric bw --devices 8,9,10,11 --size 4KB --execution native --dry-run
./ascend-bench run templates/h2d_ubmem_bw_group.yaml --devices 8,9,10,11 --dry-run
./ascend-bench p2p --backend urma --metric latency --pair 8,9 --size 4KB --dry-run
./ascend-bench p2p --backend ubmem --metric latency --pair 8,9 --size 4KB --dry-run

# 只授权指定四张卡供页面选择，执行前仍检查空闲
./ascend-bench web --allow-devices 8,9,10,11
```

- 交互菜单选 **7 环境诊断** 检查依赖，选 **8 测试方案与表格验收** 查看全部模板。旧版 `templates/developer/` 下的内置 YAML 已移到 `templates/`，通过本工具读取旧路径时仍可定位同名文件。
- 在 Web 的 **环境诊断** 页面查看两个程序的实际路径与检查结果。未授权设备的只读服务也可生成 HTML 和 JSON 诊断报告。预览命令无需占卡。
- 带宽和时延子命令支持的参数可能不同。测试较慢时保留默认的单条命令 300 秒超时。命令超时会记为失败，不能据此判断是否支持设备列表。

## Web 测试平台

Web、Shell 菜单和 YAML 使用同一套测试计划、选卡检查和统计逻辑。Web 服务使用 Python 标准库，前端资源随包提供，无需 Node.js、前端构建或外网。提交测试需要 PyYAML，Excel 导出需要 openpyxl。

### 1. 在测试机启动

进入工具目录，为当前用户准备独立、可信的结果目录。在共享机器上请使用有相应设备权限的普通用户。首次可以仅浏览设备、预览配置和查看报告。

```bash
./ascend-bench web --port 8080 --results ./results
```

需要执行测试时，按 Ctrl+C 退出上一个服务，核对资源分配和占卡状态后，显式授权本次使用的物理卡。下例仅允许使用 8 号卡，请替换为实际获准的设备。

```bash
./ascend-bench web --port 8080 --allow-devices 8 --results ./results
```

| 参数 | 说明 |
| --- | --- |
| --port | 默认 8080，设为 0 时由系统选择可用端口，以启动输出为准 |
| --allow-devices | all 表示允许物理卡 0–15，或传入明确列表如 8,9。默认只读 |
| --dual / --site | 开启[双 OS 管理](#双-os-管理)，后者同时指定站点文件 |
| --os2-ssh / --os2-dir | 首次通过 Web 注册时由操作者指定的 SSH 目标和 OS2 安装目录 |
| --allow-os2-devices | 独立设置 OS2 可用卡号或 all，默认只读 |
| --results | 历史报告和新任务的根目录，默认当前工作目录下的 results |
| --peer | 双机 HCCL 的唯一许可对端 IPv4，默认不允许启动双机任务。还需授权全部 16 张卡并满足下文双机条件 |

### 2. 在本机浏览器访问

服务只监听测试机的 127.0.0.1。浏览器也在测试机上时，打开终端显示的地址即可。远程使用时，在自己的电脑上另开终端，把以下用户名、测试机地址及端口替换为实际值。

```bash
ssh -N -L 127.0.0.1:18080:127.0.0.1:8080 user@server
```

保持 SSH 连接，打开 [本地控制台](http://127.0.0.1:18080/) 并输入测试机终端显示的访问码。不要共享启动日志、访问码或浏览器 Cookie。服务重启后重新登录。此工具面向单个可信操作者，不提供多租户权限隔离，不要将服务暴露到公网。未指定卡号时仍可生成离线对比文件。结果目录中的报告可能包含机器信息，避免指向多人共写的目录。

### 3. 执行、监控和复核

1. 在「工作台 → 快速测试」选择测试和设备，或在「方案与 YAML」导入、编辑和下载配置。网页、命令行 YAML 和 Shell 都支持 `devices: auto`。
2. 自动计划显示设备、指标和采样方式。「查看命令」展示每项前 50 种命令。提交时按原配置复算，票据一次有效，最长 5 分钟，最多同时保留 16 份。其他页面的只读预览不会覆盖当前确认。配置、设备状态变化后需重新核对。授权不会预约设备，启动前及每条命令前都会复查。
3. 在「任务与报告」查看当前任务的进度及最后约 32 KiB 的控制台日志。进度按结束的正式命令计数。每个服务同时只运行一个网页任务。暂停、继续和停止只控制本服务发起的任务，暂停与停止在命令间生效，不强制中断正在执行的底层程序。关闭浏览器不会停止任务。停止后保留已完成的数据，不会自动补跑剩余项。
4. 在「任务与报告 → 全部报告」按日期或路径筛选，打开综合报告和单项报告，下载 Excel、CSV。已有 Shell 测试放在同一结果根目录也可浏览。网页任务的目录为 `results/web-时间戳/`，含 suite.yaml、web.json、console.log 和各批次子目录。复制报告时保留完整目录。
5. 在「基线对比」选择两份含 rows.json 的单项报告，将成功的历史批次作为基线。默认变化阈值为 5%，结果写入 `compare-时间戳/`。请确认比较规格、设备和环境一致。原有命令行 baseline、compare 及离线 analyze 仍可独立使用。
6. 用完后在服务终端按 Ctrl+C，等待当前命令结束并退出。不要使用针对全部 MPI 或测试进程的清理命令。

## HCCL 小卡组与模式对比

单机可选择 2、4、8 或 16 卡，双机为 32 卡。原有单机 HCCL 命令的 2、4、8 卡需要明确列出本机物理卡号，数量与 ranks 一致，在 0–15 中升序选择，不可重复。注册双 OS 后，单侧小卡组还可用 `devices: auto` 按 ranks 匹配。16 卡和 32 卡沿用整机模式，省略 devices。

### 双卡快速验证

以下命令只预览。先核对设备分配、网卡和 CANN 的可见设备映射，确认后去掉 --dry-run。设备号为示例，不能直接视为空闲卡。

```bash
./ascend-bench hccl --ranks 2 --devices 8,9 --mode aiv --op all_reduce \
  --dtype fp32 --size 4KB --iters 10 --warmup-iters 3 --dry-run

./ascend-bench hccl --ranks 2 --devices 8,9 --mode aiv,ccu --op all_reduce \
  --dtype fp32 --size 4KB:8KB --iters 10 --warmup-iters 3 --repeat 3 --dry-run

./ascend-bench hccl --ranks 4 --devices 8,9,10,11 --mode aiv \
  --dtype fp16,bf16 --op all_reduce --size 4KB --dry-run
```

也可复制 [双卡模板](templates/hccl_pair.yaml)，把任务内的 devices 改为已分配的卡号，然后预览。

```bash
cp templates/hccl_pair.yaml pair.yaml
./ascend-bench run pair.yaml --dry-run
```

- 小卡组以 ASCEND_RT_VISIBLE_DEVICES 和 MPICH Hydra 的 -genv 设置相同的可见设备列表，hostfile 槽位、MPI 进程数及 hccl_test 的 -p 使用同一卡数。若上层已有设备限制，所选卡必须在其中。存在 HCCL_TEST_USE_DEVS 时拒绝启动，避免物理卡号与逻辑卡号重复映射。不要解除调度器的设备限制。异构环境、容器或不同工具版本首次上机前需另行确认映射。
- --dtype 支持 fp32（默认）、fp16、bf16（传给底层的是 bfp16），可以逗号多选或使用 all。算子与硬件的实际类型支持以本地工具为准。
- --warmup-iters 和 --iters 分别控制单次 hccl_test 内部预热和正式迭代，对应 -w 和 -n。范围分别为 0–100000 和 1–100000。省略时保留底层默认值。显式设置时会检查输出头中的 warmup_iters is 和 iters is，输出缺失或数值不符会判失败。--warmup 和 --repeat 则控制整条命令的外部预热和重复次数。
- 示例第二条会启动 6 次独立命令，各包含两档数据量。模式对比使用每次命令输出的平均时延，不能推断单次迭代的长尾。

### 如何读报告

在子任务与批次的 HTML、CSV 和可选 Excel 中查看「HCCL性能」与「AIV与CCU对比」。同一任务中按算子、规模、卡组、数据类型、显式迭代配置和字节数分别对比。旧批次可通过 `./ascend-bench analyze 结果目录` 离线生成。

- AIV 相对 CCU 时延降低百分比为 (CCU 均值 − AIV 均值) ÷ CCU 均值 × 100%。正数表示 AIV 更快，负数表示 CCU 更快。
- 两种模式须在同一子任务中运行。出现失败、缺测、轮次不匹配或少于 3 轮时不给出优选建议。配对完整且相差至少 3% 时标出平均时延较低的请求模式。3% 为筛查阈值，未做显著性检验。实际执行引擎需查底层日志。
- BusBW 是归一化估算值，不能用作物理端口实测值。按 [NCCL Tests 的通信量模型](https://github.com/NVIDIA/nccl-tests/blob/master/doc/PERFORMANCE.md) 将日志中的 AlgBW 乘以下表系数。N 为总进程数，要求底层测试的字节数定义与对应模型一致。

| 算子 | BusBW / AlgBW |
| --- | --- |
| AllReduce | 2 × (N−1) / N |
| AllGather、ReduceScatter、AllToAll | (N−1) / N |
| Broadcast、Reduce | 1 |
| Scatter 及变长算子 | 留空 |

## 测试方案与表格验收

方案以 YAML 或标准 Excel 文件保存，适合把同一批任务带到其他机器复跑。先确认调度系统分配的卡组，核对物理拓扑，确认没有其他任务或即将启动的作业。设备快照只反映采样时刻，工具不提供独占预约。多人排队时请先获得使用时段。

### Shell 操作

运行 `./ascend-bench` 选择 **8 测试方案与表格验收**，或运行 `./ascend-bench suite`。选择预置编号或输入已有文件路径，输入任务序号和设备组，可逐项填写目标值与单位。另存为新文件后预览命令，确认后执行。复用已有方案时也可直接用命令行。

```bash
# 示例卡号需替换为实际分配的空闲卡
CARD=8
./ascend-bench suite templates/quick.yaml --devices "$CARD" --save demo.xlsx
# 在测试方案工作表填好目标值和单位并保存
./ascend-bench run demo.xlsx --dry-run
./ascend-bench run demo.xlsx --output results

# 从专项方案选第 3、4 项，只保留时延测试
./ascend-bench suite templates/transfer.yaml --select 3,4 --devices "$CARD" --save latency.yaml
```

`suite --devices` 会替换所选任务的设备组，P2P 按源卡、目的卡顺序填两张卡。整机 HCCL 不可替换，混合拓扑请分别编辑各行。方案另存不会覆盖已有文件。UBMEM 任务与其他任务使用相同的导出、预览和执行流程。

### Web 操作

1. 启动 `./ascend-bench web --allow-devices 8`，按下文方式登录。进入「工作台 → 方案与 YAML」。
2. 选择模板或导入 YAML，点击「选择任务与验收线」。也可以直接导入由本工具生成的 Excel。
3. 勾选任务，按需填写目标值、单位和设备组。点击「应用到方案」，检查下方配置。可导出 Excel 或保存 YAML 供后续复用。
4. 核对自动生成的计划、卡号和验收目标，确认使用权后启动。任务结束后直接下载 `batch.xlsx`。需要反复验收同一套数据时点「保存为项目」。

![应用任务和验收线后的自动计划，使用模拟设备](docs/suite-v3.png)

### 表格填写与结果判读

- 使用工具导出的「测试方案」表，保留表头，每行一个任务，最多 256 项。设备、数据量等多值用英文逗号分隔。只填常量，不接受公式。Excel 输入上限 350000 字节。历史自由排版工作簿需要先映射到标准模板。
- I、J 列分别是目标值和单位，可同时留空。YAML 在任务中写 `target: 500` 和 `unit: ns`。普通时延用 ns，HCCL 时延用 us，带宽用 GB/s，算力用 TFLOPS 或 TOPS。混合单位的任务只评估所选单位。不同档位有不同目标时请拆行。
- 每组取正式样本原始均值。时延达成率为目标值除以实测值，带宽和算力为实测值除以目标值，均换算为百分比。取达成率最低的一组，达到 100% 即达标。预热不计入，尖峰分析不会改变验收结果。
- 执行 PASS 和验收达标分开统计。缺少有效指标、未完成、未设目标均不会判为达标。进程退出码表示执行状态，自动化验收请读取 batch.json 中的 acceptance。
- 批次目录下的 batch.xlsx 在「测试方案」X–AB 列回填实际设备、执行状态、最差组均值、达成率和结论，并附验收汇总与明细。重新导入时忽略旧结果。原文件不变，不复制自定义样式、其他工作表或公式。设备覆盖参数只影响实际设备，复跑前仍需核对原配置。

## YAML 批量验收

### 从单卡快检开始

在已有测试环境安装依赖。YAML 任务需要 PyYAML 6.x，导出 Excel 需要 openpyxl。普通单项命令仍可不安装这两个包。示例卡号仅作演示，先换成已分配的空闲卡。

```bash
python3 -m pip install -r requirements.txt
./ascend-bench templates
CARD=8
./ascend-bench run templates/quick.yaml --devices "$CARD" --dry-run
./ascend-bench run templates/quick.yaml --devices "$CARD"
```

预览会展开每种命令并显示重复次数、正式命令总数和卡号。执行前整批确认一次，随后按顺序运行，每次预热和实测前仍会检查设备。只能在资源已获分配时使用 --yes 跳过人工确认。预览不占卡，使用 auto 时会读取实时设备状态。

### 预置模板

| 配置 | 默认范围 | 用途 |
| --- | --- | --- |
| [transfer.yaml](templates/transfer.yaml) | 卡 0 | H2D、D2H 阶梯带宽及三档时延 |
| [bandwidth.yaml](templates/bandwidth.yaml) | 卡 0、1 | 双向主机传输及 URMA 卡间带宽矩阵 |
| [compute.yaml](templates/compute.yaml) | 卡 0 | FP16、BF16、FP32、INT8 算力 |
| [quick.yaml](templates/quick.yaml) | 卡 0 | 4KB H2D、D2H 时延各一次 |
| [hardware.yaml](templates/hardware.yaml) | 卡 0、1 | H2D、D2H、URMA P2P、FP16 和 BF16 算力 |
| [p2p_matrix.yaml](templates/p2p_matrix.yaml) | 卡 0、1 | 双向 URMA 时延和带宽矩阵 |
| [stability.yaml](templates/stability.yaml) | 卡 0 | H2D 和 D2H 时延，各预热 2 次、实测 30 次 |
| [hccl_pair.yaml](templates/hccl_pair.yaml) | 卡 8、9 | 双卡 AIV 与 CCU 对比，使用前修改卡号 |
| [hccl_16p.yaml](templates/hccl_16p.yaml) | 单机全部 16 卡 | AIV 和 CCU 的 4KB AllReduce |
| [hccl_32p.yaml](templates/hccl_32p.yaml) | 双机全部 32 卡 | 同上。先替换文档地址并核对通信网卡，保留示例地址只能预览 |

硬件验收模板中的 devices 和 pair 需要分别修改。HCCL 模板须满足下文的 MPI、SSH 和相应卡组空闲条件。模板的 PASS 表示命令和数据校验通过，性能是否达标仍需结合基线与验收要求判断。

### 自定义一批测试

将以下内容保存为 single.yaml。两种数据量各测两轮，第二项单独指定一轮，合计 5 条正式命令。

```yaml
name: 单卡传输验收
settings:
  devices: [8]
  repeat: 2
  timeout: 300
  wait: 0
tests:
  - name: 主机到设备时延
    type: h2d
    metric: latency
    size: [4KB, 8KB]
  - name: 设备到主机带宽
    type: d2h
    backend: acl
    metric: bw
    repeat: 1
```

```bash
./ascend-bench run single.yaml --dry-run
./ascend-bench run single.yaml --output results
```

- 顶层支持 name、settings、profile、health 和 tests 或 scenario。独立复测文件使用 [retest 配置](#在-yaml-中设置判定规则)。tests 为 1–256 个任务的列表。配置最大 256 KiB，拒绝重复键、未知字段、锚点、别名和可执行对象标签。整份配置先生成计划，再执行。运行时工具及设备状态仍需逐项核实。
- settings 可设 devices、cards、count、pool、strategy、edition、execution、concurrency、repeat、warmup、timeout、wait。任务内同名项覆盖全局参数。cards 是设备编号范围上限，默认 16。仅适用于 devices 的任务可以用命令行 --devices 覆盖所有选卡设置。批次含 p2p 或 hccl 时不能使用该覆盖选项。
- h2d 和 d2h 支持 devices、backend、metric、size，flops 使用 devices、precision。p2p 需明确 pair，matrix 需至少两个设备，二者均支持 backend、metric、size。hccl 支持 ranks、devices、hosts、nic、mode、op、size、dtype、iters、warmup_iters。HCCL 大小用单档或范围，例如 "1KB:1GB"。各字段选项和单项命令一致。
- 未指定 count 时，批次的 devices: auto 为普通测试选编号最小的一张健康空闲卡，matrix 的 devices: auto 和 p2p 的 pair: auto 选前两张。计划生成后不自动换卡。p2p 和 hccl 忽略全局 devices，前者按 pair 选卡，后者在 2/4/8 卡时要求任务内指定 devices，16/32 卡使用完整节点。

### 综合报告与异常处理

执行时会输出 results/batch-时间戳 目录，每项结束后自动更新综合报告。整个目录一起复制即可保留相对子报告链接。

| 文件 | 用途 |
| --- | --- |
| report.html | 批次总览、任务状态、性能分布、尖峰明细及子报告链接 |
| batch.xlsx | 测试方案、验收汇总、验收明细、批次汇总、性能分布、尖峰明细等 |
| 批次汇总.csv、性能分布.csv、尖峰明细.csv | 可单独导入表格工具，各任务分别统计 |
| config.json、batch.json | 原 YAML 内容快照、实际设备、计划数量、状态和子目录 |
| 001-h2d/时间戳 等 | 子任务的参数、原始日志、rows.json、单项报告和续测状态 |

仅重建综合报告时运行以下命令，不会启动测试或改写子任务样本。

```bash
./ascend-bench batch-report results/batch-实际时间戳
```

子任务失败、设备检查暂停或人工中断后，批次停止，后续任务显示未执行。原单项的 resume、retry 需指向有 task.json 的子目录，完成后可运行 batch-report 刷新汇总。整批不会自动续跑未执行项目，若要继续请将剩余项目单独保存为新 YAML。少于 10 条成功样本时不判定尖峰。

## 性能统计与尖峰分析

新批次自动使用 MAD 生成统计。每种规格需要至少 10 条成功样本才能判定尖峰。只需离线分析时，直接执行第二组命令，无需安装 NPU 软件。

### 采集重复样本

先确认资源使用权，将卡号替换为已分配且空闲的设备。不要同时指定 --profile，它会覆盖预热和重复次数。

```bash
CARD=8
./ascend-bench h2d --devices "$CARD" --metric latency --size 4KB --warmup 2 --repeat 20
./ascend-bench d2h --devices "$CARD" --backend acl --metric bw --warmup 1 --repeat 12
```

### 离线比较两种规则

将 RUN 设置为单次运行目录。也可以传入已有的 14 列 rows.json。两次分析分别写入新目录，避免覆盖旧报告。

```bash
RUN=results/实际批次
./ascend-bench analyze "$RUN" --method mad --output reports/mad
./ascend-bench analyze "$RUN" --method iqr --output reports/iqr
```

| 文件 | 查看内容 |
| --- | --- |
| report.html | 性能分布、带阈值线的轮次曲线、尖峰明细。曲线只展示尖峰率最高的前 8 个有尖峰的组 |
| 性能分布.csv | 样本数、原始均值、中位数、最小值、最大值、P01/P05/P90/P95/P99、总体标准差、CV、截尾均值、界值及处理前后对比 |
| 尖峰明细.csv | 测试规格、序号、轮次、实测值、方向、界值与原始日志名 |
| spikes.json | 规则、最小样本数、失败行数，以及 groups 与 events 数组 |
| benchmark.xlsx | 安装 openpyxl 后，额外包含「性能分布」和「尖峰明细」工作表 |

### 如何理解结果

- 按测试类型、方式、指标、设备组、设备或卡对、规格、项目和单位分组。只计成功样本，预热和失败不纳入分母。失败信息保留在明细中。
- 分位数按排序后从 0 开始的索引 (n−1)×p 线性插值。总体标准差以 n 为分母，CV 为总体标准差除以原始均值再乘 100%。关注低带宽、低算力时优先看 P01 和 P05。小样本 P99 受极值影响大，建议采集至少 100 轮再评估长尾。
- MAD 为绝对中位差，即各样本到中位数的绝对偏差的中位数。默认界值为中位数 ± 3.5 × 1.4826 × MAD。IQR 为 Q3−Q1，上界为 Q3 + 1.5 × IQR，下界为 Q1 − 1.5 × IQR。对应离散度为零时，回退到中位数 ± 5%。
- 只标记时延严格高于上界、带宽或算力严格低于下界的样本。尖峰率为命中数除以该组成功样本数。少于 10 个样本时，尖峰数、尖峰率和去尖峰均值留空。双侧 10% 截尾均值按两端各去掉 floor(n/10) 条计算，与按界值去尖峰独立。
- 尖峰是统计提示，可能反映真实的性能波动。请结合原始日志复核。去尖峰均值仅用于对照，原始样本、统计表均值及基线比较口径保持不变。HCCL 的一个样本是一次命令在对应数据量下输出的均值，无法反映命令内部每次迭代的波动。

## 环境自检

换机器后先运行 doctor。它只检查本机，不启动打流、不连接对端、不安装依赖、不改系统配置。无需 32 卡。仅做离线分析可直接使用 diagnose。

```bash
./ascend-bench --version
./ascend-bench doctor
./ascend-bench doctor --target h2d
./ascend-bench doctor --target hccl --output reports/preflight
./ascend-bench doctor --target hccl --mpi-home /usr/local/mpich \
  --hccl-dir /usr/local/Ascend/cann/tools/hccl_test
```

| 检查范围 | 内容 |
| --- | --- |
| 全部目标 | 系统、Python、CANN 目录、可识别的 CANN/驱动/固件版本、npu-smi 健康和占用、libascendcl |
| p2p | 商用版检查 ascend-dmi（URMA），增强版额外检查 ascend-dmi-ub（UBMEM） |
| h2d、d2h、flops | 商用版检查 ascend-dmi，增强版检查 ascend-dmi-ub |
| hccl | mpirun、Hydra 提示、11 个算子程序、libhccl |
| p2p、hccl | 额外检查 liburma |

- 默认目标 all。只有设备健康为 OK、明确无进程且未发现冲突时才计入健康空闲数。占用或信息不全显示 WARN。该快照不提供资源预约，实际执行仍须复查。
- CANN 搜索 ASCEND_HOME_PATH、ASCEND_TOOLKIT_HOME、ASCEND_HOME 和 /usr/local/Ascend 下常用目录。HCCL 从各目录的 tools/hccl_test 查找。MPI 优先 MPI_HOME 或默认 /usr/local/mpich，其后才尝试 PATH。显式参数优先于 BENCH_MPI_HOME、BENCH_HCCL_DIR，后两者优先于自动发现。实际 hccl 命令共用发现逻辑。使用多套环境时请核对 --dry-run 的路径，避免误用 Open MPI。
- 通过 LD_LIBRARY_PATH 和常用目录查找动态库。如有 readelf，还会静态检查工具的 ELF 直接依赖。未完整模拟加载器缓存、RUNPATH 或传递依赖，找不到库时给出 WARN，找到文件也不能保证 ABI 兼容。
- 启动器会加载上文列出的环境脚本。如果脚本本身报错，可运行 `python3 bench.py doctor` 核对当前 shell 环境。

## UB 链路检查与 HCCL 关联诊断

`doctor` 的 all 和 hccl 目标自动从本机 npu-smi 枚举设备，用 hccn_tool 逐卡只读查询 u1 p0、u1 p1，分别记为 `1:0`、`1:1`。每个端口最多等待 4 秒，整轮链路查询预算 60 秒。NPU 健康、空闲与链路 UP 是三个独立状态。

```bash
# 先观察所有默认端口
./ascend-bench doctor --target hccl --output reports/observe

# 仅在实际组网要求每张卡这两个端口都 UP 时使用
./ascend-bench doctor --target hccl --ub-required 1:0,1:1 --output reports/required

# 端口要求因卡而异时用配置文件。* 是默认值，卡号覆盖默认值，空数组表示没有必需端口
echo '{"*":["1:0"],"0":["1:0","1:1"],"1":[]}' > ub-ports.json
./ascend-bench doctor --target hccl --ub-config ub-ports.json --output reports/per-card

# 仅检查软件和 NPU 状态
./ascend-bench doctor --target hccl --skip-ub
```

三个 UB 参数互斥。配置中额外指定的 unit:port 也会查询。默认端口即使未列为必需也会出现在报告中。

| 端口结果 | 报告状态 | 如何处理 |
| --- | --- | --- |
| UP | PASS | 已检测到链路 |
| DOWN，观察端口 | INFO | 确认是否实际使用 |
| DOWN，必需端口 | FAIL | 检查对应端口、线缆、对端及组网配置 |
| UNKNOWN | WARN | 检查 hccn_tool、权限、输出格式或超时 |

报告包含每卡每端口结果及 UP、DOWN、UNKNOWN 计数。没有发现设备时请先检查 npu-smi。退出码 0 仍可能有 WARN 或观察端口 DOWN，验收时请核对期望端口数量与 UNKNOWN 数量。

### 将日志与链路快照一起分析

```bash
./ascend-bench diagnose /path/to/one-run \
  --doctor-report reports/required/doctor.json --output reports/triage
```

将同一节点、同一轮任务的算子输出、plog 和可选链路文本放到独立目录。分析只读文件，不会再次查询设备。报告会标注快照时间及证据来源。

- 只有 `retcode: 9` 时提示缺少通道超时证据。
- 同时出现建链超时，但缺少链路 DOWN 证据时，建议核对实际通信端口。
- 再出现 `link status: DOWN`、`port_link: no link` 或快照中的必需端口 DOWN 时，提示优先核查 UB。快照中的观察端口 DOWN 不参与推断。原始文本没有端口角色，需人工核实。
- 工具按输入集合关联线索，不自动匹配节点、时间窗口或 Rank。当前 UP 不能排除历史故障，当前 DOWN 也不能证明历史根因。避免将不同批次混入同一目录。

## 离线诊断历史日志

```bash
./ascend-bench diagnose /path/to/all_reduce_aiv.log
./ascend-bench diagnose results/实际批次 --output reports/triage
```

单文件可直接传路径。目录递归扫描 .log、.err、.txt，并读取顶层 rows.json 中的失败记录。识别 HCCL 非零 retcode、MPI 中断、动态库加载错误、连接超时、设备占用、校验和数据量异常等。每份日志按类别保留首条命中及行号，原始文件保持不变。诊断会包含旧重试、预热日志等历史异常；当前批次状态以 status 为准。命中表示需要核查，不能仅凭 retcode 19 判定为硬件故障。无命中也不证明测试通过。

两个子命令默认在 reports 下新建带时间戳的目录，写出 doctor.json 和 doctor.html 或 diagnose.json 和 diagnose.html。指定 --output 时会覆盖同名报告。JSON 中 checks 的每行依次为状态、项目或位置、证据及提示。退出码 0 表示无 FAIL，1 表示有 FAIL 或输入、运行错误，参数解析错误为 2。报告可能包含路径和日志原文，分享前请脱敏。

## 离线回归与持续集成

```bash
python3 -m unittest
bash package.sh
```

测试使用模拟设备和精简日志，不会调用真实 MPI 或占卡。源码仓库的 [ci/check.yml](ci/check.yml) 是待启用的 GitHub Actions 模板，可由拥有工作流写入权限的维护者复制至 .github/workflows/check.yml 并提交。启用后，主分支推送、版本标签和 PR 会在 Python 3.9、3.12 上测试、打包、解压复验并保留构建产物。发布 Release 为单独步骤。

可选的浏览器回归使用 Node.js 20+、Playwright 和 Chromium。先在开发环境准备浏览器依赖，运行时仅访问本地临时 Web 服务，模拟工具和结果在测试退出时清理。使用已有 Chromium 时可设置 `PW_CHROME` 指向可执行文件。使用正式 Web 服务无需这些依赖。

```bash
npm install --no-save --package-lock=false playwright
npx playwright install chromium
BENCH_PYTHON=python3 node ci/web_smoke.cjs
BENCH_PYTHON=python3 node ci/web31.cjs
BENCH_PYTHON=python3 node ci/web32.cjs
BENCH_PYTHON=python3 node ci/web33.cjs
```

## 打包与分发

在源码目录运行以下命令。打包机需要 Bash、Python 3.9+、PyYAML 6.x 和 openpyxl 3.1+，无需 NPU 或 CANN。脚本先执行离线单元测试，再按文件清单生成 ZIP 并校验，重复运行会更新同名产物。

```bash
python3 -m pip install -r requirements.txt
bash package.sh
ls dist/Ascend-Bench-v3.3.2.zip*
```

将 ZIP 和同目录的 .zip.sha256 文件一起复制到目标 Linux 主机的空目录，切换到该目录后执行以下命令。

```bash
sha256sum -c Ascend-Bench-v3.3.2.zip.sha256
unzip Ascend-Bench-v3.3.2.zip
cd ascend-bench
chmod +x ascend-bench
./ascend-bench scene health --devices 0 --dry-run
```

包内含源码、启动器、测试、打包脚本和依赖清单。Python 环境、驱动、CANN、Toolbox、MPI 及测试结果需单独准备。离线安装 YAML 和 Excel 依赖时，在与目标 Python 和平台一致的联网环境运行 `python3 -m pip download -r requirements.txt -d wheels`，复制 wheels 目录后运行 `python3 -m pip install --no-index --find-links wheels -r requirements.txt`。

## HCCL 整机与双机测试

运行 `./ascend-bench --dry-run`，选择 6 → 规模和卡组 → 数据类型及内部迭代 → 节点和网卡 → 模式 → 算子 → 数据量。顶层全测不包含 HCCL。示例中的 192.0.2.1 和 192.0.2.2 为文档地址，实测时替换为本机和对端的 IPv4，并核对通信网卡。

```bash
./ascend-bench hccl --ranks 16 --mode ccu --op all_reduce --size 4KB --dry-run
./ascend-bench hccl --ranks 32 --hosts 192.0.2.1,192.0.2.2 --nic enp --mode aiv --op all_reduce --size 4KB --dry-run
```

预览只生成计划。确认资源已获分配、每机 0–15 卡均空闲后，去掉 --dry-run 执行。只在第一台启动。每次执行前检查卡状态，双机还检查节点身份和测试二进制摘要。检查无法锁定资源，排队环境仍须协调占用。

- 现场为 950PR、CANN 9.3.T5、MPICH Hydra 4.1.3。各节点需同路径同版本的 CANN、hccl_test、MPI，加载 CANN 环境，确保 npu-smi、ip 可用。双机需提前验证 SSH 免密及主机指纹。MPI 使用 -envall，请在可信节点、无敏感凭据的环境运行。
- 默认 --mpi-home /usr/local/mpich，--hccl-dir /usr/local/Ascend/cann/tools/hccl_test，后者应包含 bin/all_reduce_test 等。可配置 BENCH_MPI_HOME、BENCH_HCCL_DIR、BENCH_HOSTS、BENCH_NIC。
- 单机默认 127.0.0.1 和 enp23s0u2u4c2，双机默认网卡前缀 enp。按实际环境修改 --nic 和 --hosts。每节点 16 个进程，结果目录单独生成 hostfile。
- --mode 支持 default、aiv、ccu_sched（别名 ccu）、aicpu_ts。记录的是 -a 请求模式，实际执行引擎需另行核实。现场未启用 ccu_ms。
- --op 支持 all_reduce、reduce_scatter、reduce_scatterv、reduce、all_gather、all_gatherv、alltoall、alltoallv、alltoallvc、broadcast、scatter。模式和算子均可逗号多选或填 all，每种规模、每种数据类型的全部组合共 44 项。
- 默认 FP32，--size 可填单档或范围，默认 all 从 1KB 到 1GB 翻倍，共 21 档。按算子、规模、模式和数据量核对时延及算法带宽，基线对比请保持节点、网卡与软件环境一致。
- 遇到错误日志、校验失败或缺档时查看原始日志，即使 mpirun 返回 0 也可能失败。历史 32 卡 AIV 的 all_reduce 和 broadcast 曾出现 retcode 19。下面的报告和续测命令同样适用。

## 报告与基线对比

完成测试后直接打开结果目录的 report.html。已保存部分结果的暂停任务也会生成报告。浏览器内可搜索筛选，悬停曲线查看数据。若要查看 P2P 热力图，请把同目录 matrix.html 一起保留。

已有 V1.3.1 结果可直接使用。先将示例中的路径替换成实际结果目录。

```bash
OLD=results/旧批次
NEW=results/新批次
./ascend-bench report "$NEW" --output reports/current
./ascend-bench baseline save B116 "$OLD"
./ascend-bench compare B116 "$NEW" --threshold 5 --output reports/check
```

- report 生成 report.html、性能分布和尖峰分析文件。使用 --report "$NEW" 可在原结果目录重建 HTML、CSV 及可选 Excel。
- baseline save 将成功样本和元数据保存到当前工作目录 baselines/B116.json。快照独立于原始结果，拒绝覆盖同名文件及含已知失败或未完成命令的批次。保留原测试目录用于追溯。无完整计划的 rows.json 不能确认覆盖率。
- compare 的两个位置参数依次为基线、当前，均支持结果目录、rows.json 或快照文件，也能按已保存的基线名查找。同名路径优先。输出 comparison.html 和 UTF-8 BOM 的 comparison.csv。未指定 --output 时在 reports 下新建时间戳目录，指定目录时同名输出会被替换。
- report/compare 不执行底层测试。基线文件和结果目录应来自可信来源。基线含主机名和原始日志文件名，分享前核对信息。
- 统计按类型、方式、指标、设备组、实际设备或有向卡对、字节或精度、方向项目和单位精确匹配。成功轮次取算术平均。带宽和算力改善率为 (当前 / 基线 − 1) × 100%，时延反向计算。小于 −5% 为劣化，大于 +5% 为提升，边界包含在范围内。可用 compare --threshold 改门槛，独立于矩阵的默认 10%。
- 比较页按指标计数，运行页按命令计数。未配对项标新增或缺测；含失败的规格不算改善率。失败原因见异常表。采样次数、预热、主机及环境不同会影响结论。CANN 路径不能代替内部版本，比较升级前后请额外核实驱动、硬件拓扑与软件版本。单次结果只作排查线索。

## 先预览，再选卡

```bash
chmod +x ascend-bench
./ascend-bench matrix --devices 8,9,10 --size 4KB --dry-run
./ascend-bench p2p --pair auto --backend urma --metric latency --size 4KB
./ascend-bench h2d --devices auto --metric latency --size 4KB --profile standard
./ascend-bench matrix --devices 8,9,10 --size 4KB --repeat 3 --wait 60
```

- --pair auto 选择编号最小的两张健康空闲卡。--devices auto 默认选择 1 张健康空闲卡，矩阵默认 2 张。更多设备用 --count 指定，--pool 限制选卡范围。auto 需要读取设备，离线预览需明确编号。设备 ID 与菜单序号不同，确认前检查目标卡列表。
- 每条命令和预热前重读 npu-smi。仅允许同时满足健康 OK、明确无进程且进程表无冲突的卡。已取消 --allow-busy。状态不明、卡忙或异常时默认立即暂停，--wait 指定每次最多等待秒数。--yes 只跳过确认。检测与启动之间仍有竞态，不能取代集群调度或资源预约，已经启动的命令不会因外部占用被强制终止。
- --profile quick、standard、stable 分别为预热/正式 0/1、2/5、5/30，覆盖 --warmup 和 --repeat。预热在每种命令首次执行前进行，每次启动新进程，不能消除进程内冷启动。预热日志单独保留，预热失败计为任务失败。
- 运行时显示任务目录。以下命令用实际路径替换 RUN。每条完成后原子写入 state/，可在中断后继续。resume 仅跑未完成项，retry 只重跑失败项。保留旧日志，最新状态参与报表。原机续测时重建并核对计划，不自动换卡。暂停退出码 2，命令失败 1。请勿并发运行多个任务争用同一批设备。

```bash
RUN=results/实际目录
./ascend-bench status "$RUN"
./ascend-bench resume "$RUN"
./ascend-bench retry "$RUN"
python3 -m unittest
```

## P2P 方向矩阵

菜单 5 或 matrix。N 张卡生成 N×(N−1) 个有向卡对，每对全测覆盖 URMA、UBMEM 各自的带宽和时延。第一次建议 --size 4KB。完成后查看 matrix.csv 和离线 matrix.html。只希望测一个项目可加 --backend urma --metric bw。矩阵只包括本机所选卡。

物理拓扑采用人工配置。复制 topology.example.json，按实际连接资料修改每个有向卡对的分类，再添加 --topology 文件路径。未提供分类时只展示数值。相同分类至少 3 条有效有向链路才标注，默认与同类中位数比较，带宽降低或时延升高超过 10% 标橙，可用 --threshold 修改百分数。此规则用于筛查，不代表硬件故障诊断。

## 菜单

选项编号从 1 开始；设备 ID 从 0 开始。A 立即选择当前分支所有下级默认项，B 返回，Q 退出。C 输入实际卡号、卡对或大小。精度、时延设备和数据量可按菜单编号多选 1,3 或 1-4。运行前用 p 展开命令，y 确认启动。

- P2P → urma / ubmem → bw / latency → 卡对 → 数据量。默认只用 2→3，C 可输入 0,8。带宽一次返回单向和双向值。全测不枚举全部卡对。ubmem 带宽档位 512B~128KB（9 档），urma 带宽 1KB~32MB（11 档），时延 512B~128KB（9 档）。
- H2D / D2H → ubmem（定长带宽）、acl（自动阶梯带宽）、default（独立时延）。时延多卡默认原生优先，不传 --ms，512 B 到 128 KB 共 9 档，按 ns 输出。带宽单位 GB/s。ACL 不指定 -s，由设备生成档位，多卡默认一组一条阶梯命令。
- flops → 精度 → 卡号。支持 FP16、BF16、FP32、HF32、INT8、HIF8、MXFP4、FP8、MXFP8。按返回字段区分 TFLOPS 和 TOPS。
- 主菜单 A 采用 16 卡配置、auto 且不限分组时，每轮共 211 个计划，包括 P2P 38 个、H2D 和 D2H 各 82 个、算力 9 个。实际进程数随回退情况变化。预设带宽组复用历史 8 组设备编号，不代表新机器实际物理拓扑。

## 首次上机建议

先预览，再各测一个最小样本。下列实测命令均会显示 npu-smi info 并等待人工确认。确认所选卡健康、空闲、温度正常且已取得使用权。工具不自动锁卡、不判定温度或抢占其他任务。-q 会跳过底层交互提示，时延测试可能增加功耗。--yes 仅供外部调度已经完成检查的环境使用。

```bash
./ascend-bench h2d --metric latency --devices 0 --size 4KB --dry-run
./ascend-bench h2d --metric latency --devices 0 --size 4KB
./ascend-bench d2h --metric latency --devices 0 --size 4KB
./ascend-bench p2p --backend ubmem --metric bw --pair 2,3 --size all
./ascend-bench p2p --backend urma --metric latency --size 512B,4KB --repeat 3
./ascend-bench h2d --backend ubmem --devices '0,1;0,2' --size 512B
./ascend-bench d2h --backend acl --devices 0,1
./ascend-bench flops --precision fp16,bf16 --devices 0,1
./ascend-bench all --dry-run
```

--cards 默认 16，设备 ID 按 0 至 cards-1 校验。小于 4 卡时显式指定 --pair 0,1。--repeat 默认 1。--timeout 是单条命令超时秒数，默认 300。--output 修改结果根目录。大小按 1KB=1024B 计算。

## 结果和限制

results/时间戳/ 下有 plan.json、environment.txt、逐条 .log 和 .err、rows.json、统计.csv、明细.csv、可选并发统计及 benchmark.xlsx。统计只计算成功项，失败行详见明细。PASS 表示退出码为零且解析出正数，不代表达到验收阈值。失败后继续下一条，存在失败时整体返回 1。用 Ctrl+C 结束时汇总已完成项。

```bash
python3 bench.py --report results/实际时间戳
python3 test_offline.py
```
