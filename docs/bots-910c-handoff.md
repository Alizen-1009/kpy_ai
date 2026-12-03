# BOTS 交接文档：Ascend 910C DeepSeek-V4.1-Flash 压测、`_pool_kernel` 修复验证与 PD 分离/互联测试

**适用仓库**：`/Users/alizen/Dev/kpy_ai`（分支 `main`，保留现有 `run-20261201/`、`run-20261202-dspark/`、`c16-pool-kernel-diag/` 等未提交实验证据，严禁覆盖或篡改）。  
**当前技术范围**：只聚焦 **vLLM-Ascend**（DeepInfer 已搁置）。硬件为单机 Ascend 910C（8 张物理卡 / 16 个 die，每张物理卡 2 个 die，Host RAM ~1 TiB）。模型为发布的混合 W4A8 权重 `chiro2001/DeepSeek-V4.1-Flash-w4a8-Ascend`（revision `50029772e7757c3d9cec50481661091b369af901`），固定 arm64 镜像 `sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef`。

---

## 1. 已完成工作与核心结论总览

| 模块 | 状态 | 核心结论与已验证数据 | 证据入口（相对仓库根） |
|---|---|---|---|
| **单实例 SPEC0 基线 A**（4 卡 / 8 die，TP8/EP8/DP1，`max_num_seqs=32`，单槽 decode 图） | **已完成**（C1–C256 九档 × 3 轮，6,147/6,147 全成功） | C1 = **30.12 tok/s**（TTFT P95 0.35s）；C2 跌至 11.80 tok/s；**C32 = 143.65 tok/s**（吞吐拐点，TTFT P95 5.89s）；C64 峰值 **147.39 tok/s**（TTFT P95 59.97s）；C128/256 约 146.9/146.7 tok/s（主要排队）。 | `docs/evidence/ascend910c/colocated-concurrency/run-20261201/sweep-A/RESULT.md`<br>`.../sweep-A/TABLE.md`<br>`.../deployment-A/RESULT.md` |
| **全机双副本 B**（8 卡 / 16 die，两套独立 TP8/EP8 请求级分流，SPEC0） | **止步于 C16**（C1/2/4/8 完成，C16 预热故障，C32–256 未跑） | C1/2/4/8 整机吞吐 29.94 / 60.11 / 20.50 / 34.71 tok/s。C16 首轮预热在 `7×1024 + 1×1 = 7169` tokens 步触发 B 全 8 die `_pool_kernel` 设备故障（`0x800000` / `507035` / `pc_delta=0x72c` / `va=0x12d3b3e00000`）。 | `docs/evidence/ascend910c/colocated-concurrency/run-20261201/sweep-B/RESULT.md`<br>`.../sweep-B/C16-INCIDENT.md` |
| **单实例 DSpark K5 三点对照**（4 卡 / 8 die，1024/256 固定语料，C1/C32/C64） | **K5 三档完成**；同轮两次新 SPEC0 部署均在 C32 预热遇故障 | 单槽 target 图 + 显式 draft eager 的 K5 全部 1,765 请求 0 失败：<br>• C1：**79.09 tok/s**（配对 SPEC0 30.17 tok/s，**+162.17%**，接受率 53.04%，接受长度 3.652）<br>• C32：**324.97 tok/s**（TTFT P95 2.24s，接受率 54.86%，接受长度 3.743；相对历史 A +126.31%）<br>• C64：**321.34 tok/s**（TTFT P95 28.77s，接受率 54.76%，接受长度 3.738；相对历史 A +118.02%）<br>另外发现两项边界：① 双图 K5 在 C32 发生接受率塌陷（1.72%）及 C64 校准空文本；② 两次新 SPEC0 C32 预热故障已证实与 C16 `_pool_kernel` 故障同源（见下）。 | `docs/evidence/ascend910c/colocated-concurrency/run-20261202-dspark/RESULT.md`<br>`.../GRAPH-ON-INCIDENT.md`<br>`.../EXPANDED-SPEC0-INCIDENT.md` |
| **C16 `_pool_kernel` 与 SPEC0 C32 根因定位及补丁实机验证** | **已完成（阶段一+二双闭环通过）** | **已证实根因**：`compressor_triton.py` 的 `_pooled_blocked` 在 `batch=0`（`seg_row_base=0`）且 `start_pos` 为奇数（`residual=1`）时，向 `tl.load` 传入了 `-1` 行（`-2048 B = -0x800`）的带下界 mask 2D 指针；固定镜像的 Triton-Ascend `ttadapter` 丢弃了下界 mask，生成了**无 mask 全量 `2×512` `memref.copy` + 后置 `arith.select`**。当 `scores` 或 `kv` 在 `expandable_segments:True` 下落在新 2 MiB 段首且前 2 MiB 虚拟页未 `halMemMap` 时，直接触发 SMMU 页错误：<br>• `scores` 前读 → `pc_delta=0x72c`（即双副本 B 的 C16 故障）<br>• `kv` 前读 → `pc_delta=0xc84`（即单实例 `spec0`/`spec0-narrow` 两次 C32 故障，异步流显示紧随其后的 `_cache_update_kernel`）。<br>**已验证修复**：`compressor_triton.fix.patch` 已在 910C die 0 上完成红灯复现（精确复现 `0x72c` 与 `0xc84`）+ 补丁后绿灯与精度验证（`scores/odd`、`kv/odd`、`even`、`RATIO=4` 全通过，新 IR 已完全消除负偏移与无 mask 2D load）。 | `docs/evidence/ascend910c/colocated-concurrency/c16-pool-kernel-diag/ANALYSIS.md`<br>`.../compressor_triton.fix.patch`<br>`.../repro_pool_underread.py`<br>`.../phase2/` |

---

## 2. 交接给 BOTS 的下一步任务清单

请按以下四个工作流顺序推进（全部在**独立新 run 目录**下产出，严禁覆盖旧目录或将新配置结果拼接到旧曲线）：

### 任务 A：接入 `_pool_kernel` 补丁，补齐混部高并发基线与双副本曲线
1. **以只读 overlay 挂载修复后的 `compressor_triton.py`**（基于 `c16-pool-kernel-diag/compressor_triton.fix.patch`，记录补丁 SHA-256，并在启动日志/cache 中核对已加载补丁版）。
2. **补齐单实例 SPEC0 vs K5 严格同口径对照（4 卡 / 8 die）**：
   - 在带补丁的新配置下跑单实例 SPEC0 的 C1 / C32 / C64（解决 `run-20261202-dspark` 缺 C32/C64 配对分母的问题），并与同口径 K5（单槽 target 图 + draft eager）对比。
3. **补齐全机双副本 B 完整曲线（8 卡 / 16 die）**：
   - 使用带补丁的 `compressor_triton.py`，在双副本 B 上跑通 C1–C256（至少补齐 C16、C32、C64、C128、C256 及关键低档复核，复用 `run-20261201/sweep-A/driver-config.json` 时限和 `corpus/manifest.json` 固定 1024/256 语料）。
   - 分别评估 **双副本 SPEC0** 与 **双副本 DSpark K5（单槽 target 图 + draft eager）** 的整机吞吐、每物理卡吞吐、B/A 扩展效率与 TTFT / 端到端 P95。
4. **（按优先级可选）定位双图 K5 的 C32 接受率塌陷**：
   - 参考 `run-20261202-dspark/GRAPH-ON-INCIDENT.md`，确认大桶 target+draft 双图在 C16→C32 接受率骤降的原因。

### 任务 B：910C 硬件互联微基准（卡内 Intra-card vs 卡间 Inter-card，不同尺寸/步长与并发）
在进入真实 PD 分离之前，先摸清 910C 单机 8 卡 / 16 die 的物理互联瓶颈：
1. **采集真实拓扑**：运行 `npu-smi info -t topo`、记录每张物理卡的 2 个 die 映射（物理卡 `k` 对应 die `2k` 与 `2k+1`）及卡间 HCCS/PCIe 拓扑和 NUMA 亲和。
2. **卡内（Intra-card）vs 卡间（Inter-card）实测矩阵**：
   - **链路维度**：
     - **卡内（Intra-card）**：同一物理卡内双 die（如 die 0 ↔ die 1）；
     - **同半机卡间（Inter-card, 同 4 卡组内）**：如 die 0 ↔ die 2/4/6；
     - **跨半机卡间（Inter-card, 0–3 ↔ 4–7 跨 4 卡组）**：如 die 0 ↔ die 8（对应真实 4 卡 P → 4 卡 D 的跨半机 KV 传输路径）；
     - **并发多链路同时传输**：例如 8 对 die 同时点对点搬运（模拟 TP8 P → TP8 D 全 rank 并行 KV 传输）。
   - **消息尺寸 / 步长（Step / Chunk Granularity）维度**：
     - 覆盖不同单次传输粒度（单块 / 逐层 / 按步长分块 / 整请求合并传输，例如 64 KiB、256 KiB、1 MiB、4 MiB、16 MiB、64 MiB、256 MiB）以及单向/双向传输；
     - 同步记录 **HBM 本地读写带宽参考**（可参考 `ref/deepseek-v4.1-flash-ascend910B/tools/hbm_bw_bench.py` 与 `hbm_bw_bench2.py`）。
   - **输出指标**：实测有效带宽（GB/s）、单次传输延迟（P50/P95 ms）、多流并发衰减系数、以及按 DeepSeek-V4.1-Flash 每请求实际 KV 字节数折算的理论传输下界时间。

### 任务 C：真实 PD 分离（Prefill/Decode Disaggregation）多场景测评
在摸清互联基线并确保 `compressor_triton.fix.patch` 生效的基础上，系统评估 DeepSeek-V4.1-Flash 在 910C 上的真实 PD 分离表现：
1. **能力与路径预检（动手压测前必做）**：
   - 核实固定镜像及参考仓库中已有的 PD / CED / KV Connector 实现（参考 `ref/deepseek-v4.1-flash-ascend910B/experimental/ced/`、`tools/ced_pd_bench.py`、`tools/ced_pd_acceptance.py`、`tools/pd_mixed_bench.py`、`tools/fixtures/serve_a3_ced_pd_before_spec_mode.sh`），明确 DeepSeek-V4.1-Flash 四类 cache（SWA cache、C2/C1 compressed long KV、Indexer K cache、Compressor state ring）在 P→D 之间的传输协议、完整性校验与文本正确性（先过短请求与固定 1024/256 正确性验收，严禁带静默精度损坏跑吞吐）。
2. **必须覆盖的 PD 分离测试维度**：
   - **维度 1：放置拓扑（卡内 vs 卡间）**
     - 对比 P 与 D 落在**同物理卡不同 die（卡内，若切分允许的小规格/单卡/跨卡混合映射）**与**不同物理卡（卡间，如物理卡 0–3 做 P、物理卡 4–7 做 D，即 1P1D 各 TP8/EP8）**下的真实 KV 传输带宽与端到端延迟差异；
     - 如卡数或模型权重占用限制单卡无法单独放完整 P/D（单 rank 权重 ~37.4 GB，4 卡 / 8 die 为当前最小可跑 TP8 单元），则明确区分：**硬件微基准测卡内 vs 卡间**，并在**模型级 PD 分离**中对比不同 die 交错放置策略（例如：方案 1「半机分组」P=卡 0–3 / D=卡 4–7，P→D 走跨半机卡间链路；方案 2「每卡一 P 一 D 交错放置」P=每卡 die 0 `{0,2,4,6,8,10,12,14}` / D=每卡 die 1 `{1,3,5,7,9,11,13,15}`，使每个 rank 的 P→D KV 传输走**卡内双 die 链路**！同时观察其对 TP/EP 集合通信的影响）。
   - **维度 2：不同步长 / 传输与调度策略（不同步伐 / 粒度）**
     - 逐层流水线传输（layerwise KV transfer）vs 整请求/整块批量传输（per-request / chunked KV transfer）；
     - 不同 chunked prefill 预算（如 `max_num_batched_tokens`）与不同并发档位（C1 / C4 / C16 / C32 / C64 / C128 / C256）；
     - 不同输入/输出长度配比（保持 `1024/256` 主对照口径，并可扩展长 prefill 场景如 `4096/256` 或 `8192/256` 放大 P/D 失衡与 KV 传输占比）。
   - **维度 3：SPEC0 与 DSpark K5 组合**
     - 重点测 **P=SPEC0 + D=SPEC0** 与 **P=SPEC0 + D=DSpark K5**（PD 分离天然适合 P 关闭投机专注高算力 prefill、D 开启 K5 加速 decode），与同 8 卡混部双副本 B（SPEC0 / K5）做同口径端到端对比。
3. **统一汇报口径**：
   - 主指标统一为**整机 target 输出 tok/s**（绝不把 draft token 算作输出）；
   - 同步拆分端到端时延：**P 排队 + P 计算（Prefill） + KV 传输（含实际有效 GB/s） + D 排队 + D 解码（TPOT/请求 P95）**，并记录每档 TTFT P50/P95、请求 P50/P95、成功/失败数、HBM/KV 峰值、Host RAM 与实际接受率（若开 K5）。

---

## 3. 910C 当前现场状态与操作红线

### 3.1 最近一次实机复核快照（2026-12-02 02:53 UTC / 10:53 CST，非实时）
- **正在运行**：仅原单实例 A 容器 `yuhao-colocated-a-20261201`（CID `ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3`，端口 `127.0.0.1:18561`，模型 `colocated-a`）运行在物理卡 4–7 / die 8–15，健康且空闲。
- **完全空闲**：物理卡 0–3 / die 0–7 无任何运行进程；8 张物理卡均报告 `OK`。
- **存储与内存**：XFS 数据卷（UUID `3200034b-d91e-41a7-955c-a8382e4dd1b8`）挂载在 `/root/syf/data_yf`（RW，余 996G）；Host `MemAvailable ≈ 707 GiB`。
- **注意**：原数据卷此前掉挂载后手动恢复、**未改 `/etc/fstab`**；每次新实验动手前必须重新核对 `findmnt -T /root/syf/data_yf`、UUID、磁盘余量、`npu-smi info` 与 Host RAM，严禁向落在根分区的空挂载目录写入。

### 3.2 不可违背的操作边界
1. **不覆盖旧证据**：`run-20261201/`、`run-20261202-dspark/`、`c16-pool-kernel-diag/` 均为只读归档，新实验必须建独立目录并输出 `SHA256SUMS`。
2. **不拼接不同配置曲线**：挂载 `compressor_triton.fix.patch`、切换图模式、调整调度预算或引入 PD 分离均属于新配置，必须独立标注。
3. **资源隔离与安全**：容器坚持非 privileged、`--security-opt no-new-privileges`、`--ipc private`、显式设备白名单、独立编译/Numba/Triton cache 目录；不清空全局 cache、不重置共享设备；切换或停服实例 A 前先核对实时身份、空闲状态及恢复方案。
4. **复用现有工具与语料**：闭环压测脚本见 `scripts/vllm_ascend_repro/colocated_load.py`（说明见 `colocated_load.md`），固定 1024/256 语料见 `docs/evidence/ascend910c/colocated-concurrency/corpus/manifest.json`（统计 draft 增量可参考 `run-20261202-dspark/client-counters.patch`）。
