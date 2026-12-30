# Ascend Bench V1.5

用于昇腾 NPU 的命令行测试工具。支持 P2P、H2D、D2H、算力、P2P 方向矩阵及 HCCL 集合通信，可从交互菜单选择测试，也可用命令行复跑同一配置。

**验证范围**　950PR 单机 16 卡和双机 32 卡的 AIV、CCU 各完成一次 4KB AllReduce，四项数据校验通过。其余 10 个集合算子及全数据量组合尚未完成实机验证。HTML 页眉仍显示旧版 1.4，工具版本以本发布包为准。

## 获取源码

有仓库访问权限时可直接克隆。已有发布包可跳到「打包与分发」中的校验和解压步骤。

```bash
git clone https://github.com/RunhangZhang/ascend-bench.git
cd ascend-bench
```

## 开始使用

在 Linux 解压后进入 ascend-bench 目录。需要 Bash、Python 3.9+、npu-smi，以及所选测试需要的 ascend-dmi 或 ascend-dmi-ub。推荐先在现有测试环境安装 Excel 导出依赖。

```bash
chmod +x ascend-bench
python3 -m pip install -r requirements.txt
./ascend-bench --dry-run
./ascend-bench
```

启动器自动加载 /usr/local/Ascend 下 cann/set_env.sh 和 toolbox/set_env.sh（存在时）。路径不同可设置 CANN_ENV、TOOLBOX_ENV、BENCH_PYTHON。确认 command -v ascend-dmi 和 command -v ascend-dmi-ub 指向正确版本。无 openpyxl 仍能输出 CSV、JSON，后续可在另一台有依赖的机器补导 Excel。

## 打包与分发

在源码目录运行以下命令。打包机需要 Bash 和 Python 3.9+，无需 NPU 或 CANN。脚本先执行离线单元测试，再按文件清单生成 ZIP 并校验，重复运行会更新同名产物。

```bash
bash package.sh
ls dist/Ascend-Bench-v1.5.zip*
```

将 ZIP 和同目录的 .zip.sha256 文件一起复制到目标 Linux 主机的空目录，切换到该目录后执行以下命令。

```bash
sha256sum -c Ascend-Bench-v1.5.zip.sha256
unzip Ascend-Bench-v1.5.zip
cd ascend-bench
chmod +x ascend-bench
./ascend-bench h2d --devices 0 --metric latency --size 4KB --dry-run
```

包内含源码、启动器、测试、打包脚本和依赖清单。Python 环境、驱动、CANN、Toolbox、MPI 及测试结果需单独准备。离线安装 Excel 依赖时，在与目标 Python 和平台一致的联网环境运行 `python3 -m pip download -r requirements.txt -d wheels`，复制 wheels 目录后运行 `python3 -m pip install --no-index --find-links wheels -r requirements.txt`。

## HCCL 快速开始

运行 `./ascend-bench --dry-run`，选择 6 → 规模 → 节点和网卡 → 模式 → 算子 → 数据量。顶层全测不包含 HCCL。示例中的 192.0.2.1 和 192.0.2.2 为文档地址，实测时替换为本机和对端的 IPv4，并核对通信网卡。

```bash
./ascend-bench hccl --ranks 16 --mode ccu --op all_reduce --size 4KB --dry-run
./ascend-bench hccl --ranks 32 --hosts 192.0.2.1,192.0.2.2 --nic enp --mode aiv --op all_reduce --size 4KB --dry-run
```

预览只生成计划。确认资源已获分配、每机 0–15 卡均空闲后，去掉 --dry-run 执行。只在第一台启动。每次执行前检查卡状态，双机还检查节点身份和测试二进制摘要。检查无法锁定资源，排队环境仍须协调占用。

- 现场为 950PR、CANN 9.3.T5、MPICH Hydra 4.1.3。各节点需同路径同版本的 CANN、hccl_test、MPI，加载 CANN 环境，确保 npu-smi、ip 可用。双机需提前验证 SSH 免密及主机指纹。MPI 使用 -envall，请在可信节点、无敏感凭据的环境运行。
- 默认 --mpi-home /usr/local/mpich，--hccl-dir /usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test，后者应包含 bin/all_reduce_test 等。可配置 BENCH_MPI_HOME、BENCH_HCCL_DIR、BENCH_HOSTS、BENCH_NIC。
- 单机默认 127.0.0.1 和 enp23s0u2u4c2，双机默认网卡前缀 enp。按实际环境修改 --nic 和 --hosts。每节点 16 个进程，结果目录单独生成 hostfile。
- --mode 支持 default、aiv、ccu_sched（别名 ccu）、aicpu_ts。记录的是 -a 请求模式，实际执行引擎需另行核实。现场未启用 ccu_ms。
- --op 支持 all_reduce、reduce_scatter、reduce_scatterv、reduce、all_gather、all_gatherv、alltoall、alltoallv、alltoallvc、broadcast、scatter。模式和算子均可逗号多选或填 all，全部组合每种规模 44 项。
- FP32，--size 可填单档或范围，默认 all 从 1KB 到 1GB 翻倍，共 21 档。按算子、规模、模式和数据量核对时延及算法带宽，基线对比请保持节点、网卡与软件环境一致。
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

- report 生成独立 report.html。使用 --report "$NEW" 可在原结果目录重建 HTML、CSV 及可选 Excel。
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

- --pair auto 选择编号最小的两张健康空闲卡。--devices auto 选取当时全部健康空闲卡，UBMEM 带宽会将所选卡作为一个并发组。auto 需要读取设备，离线预览需明确编号。设备 ID 与菜单序号不同，确认前检查目标卡列表。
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

菜单 5 或 matrix。N 张卡生成 N×(N−1) 个有向卡对，每对默认覆盖 4 种测试。第一次建议 --size 4KB。完成后查看 matrix.csv 和离线 matrix.html。只希望测一个项目可加 --backend urma --metric bw。矩阵只包括本机所选卡。

物理拓扑采用人工配置。复制 topology.example.json，按实际连接资料修改每个有向卡对的分类，再添加 --topology 文件路径。未提供分类时只展示数值。相同分类至少 3 条有效有向链路才标注，默认与同类中位数比较，带宽降低或时延升高超过 10% 标橙，可用 --threshold 修改百分数。此规则用于筛查，不代表硬件故障诊断。

## 菜单

选项编号从 1 开始；设备 ID 从 0 开始。A 立即选择当前分支所有下级默认项，B 返回，Q 退出。C 输入实际卡号、卡对或大小。精度、时延设备和数据量可按菜单编号多选 1,3 或 1-4。运行前用 p 展开命令，y 确认启动。

- P2P → ubmem / urma → bw / latency → 卡对 → 数据量。默认只用 2→3，C 可输入 0,8。带宽一次返回单向和双向值。全测不枚举全部卡对。ubmem 带宽档位 512B~128KB（9 档），urma 带宽 1KB~32MB（11 档），时延 512B~128KB（9 档）。
- H2D / D2H → ubmem（带宽）、acl（自动阶梯带宽）、default（独立时延）。时延逐卡执行，不传 --ms，512 B 到 128 KB 共 9 档，按 ns 输出。带宽单位 GB/s。ACL 不指定 -s，由设备生成档位，且只逐卡执行（多卡/设备组自动展开为单卡）。
- flops → 精度 → 卡号。支持 FP16、BF16、FP32、HF32、INT8、HIF8、MXFP4、FP8、MXFP8。按返回字段区分 TFLOPS 和 TOPS。
- 主菜单 A 在默认 16 卡配置下执行 638 条命令，每轮包括 P2P 38 条、H2D 和 D2H 各 228 条、算力 144 条。预设带宽组复用历史 8 组设备编号，不代表新机器实际物理拓扑。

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

results/时间戳/ 下有 plan.json、environment.txt、逐条 .log 和 .err、rows.json、统计.csv、明细.csv、可选算力汇总及 benchmark.xlsx。统计只计算成功项，失败行详见明细。PASS 表示退出码为零且解析出正数，不代表达到验收阈值。失败后继续下一条，存在失败时整体返回 1。用 Ctrl+C 结束时汇总已完成项。

```bash
python3 bench.py --report results/实际时间戳
python3 test_offline.py
```
