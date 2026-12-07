# 910C 单机工作阶段整理与下一阶段规划：卡内 SIO × 非对称 DP-Decode 的 PD 分离方案

> **适用范围**：单机 Ascend 910C（8 张物理卡 = 16 die，`/dev/davinci0..15`，每 die 64 GB HBM，~1 TiB Host RAM）、`vLLM-Ascend`、发布混合 W4A8 权重 `DeepSeek-V4.1-Flash-w4a8-Ascend`（冻结基础镜像 `sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef`）。
> **整理日期**：2026-12-04（承接 `run-20261203-pd-bench` 56/56 全量收官）。

---

## 一、已完成工作全景整理（Phase 1 – Phase 3 封存汇总）

截至 2026-12-04，单机 910C 上围绕 `vLLM-Ascend` 的缺陷闭环、混部基线、互联微基准与首轮同构 1P1D（`TP8/EP8 → TP8/EP8`）正式压测已全部收官，且 910C 现场已恢复至初始干净状态（原容器 A `ee58d19f7c16` 位于 NPU 4–7，NPU 0–3 完全空闲，Host `MemAvailable ≈ 708 GiB`，`/root/syf/data_yf` 余量 `987 GB`）。

### 1.1 资产与证据索引（严禁原地覆盖）

| 阶段 | 目录 / 文档 | 规模与完成度 | 核心产出 |
|---|---|---|---|
| **缺陷诊断闭环** | `docs/evidence/ascend910c/colocated-concurrency/c16-pool-kernel-diag/` | Stage 1+2 完结 | 定位并修复 `_pool_kernel` 负偏移前读导致的 SMMU `0x800000 / 507035` 故障（`compressor_triton.fix.patch`），单 die 复现与 4/4 修复验证通过 |
| **混部修复基线** | `docs/evidence/ascend910c/colocated-concurrency/run-20261202T031025Z-a-patched/RESULT.md` | 24/24 点、0 失败 | 1024/256 单副本（8 die）与双副本（16 die）SPEC0 / K5 稳态吞吐基准 |
| **互联与 HBM 微基准** | `docs/evidence/ascend910c/colocated-concurrency/run-20261202T031025Z-b-interconnect/RESULT.md` | 1,827 链路 + 144 HBM 配置 | 实测 112 条 `HCCS_SW` + 8 条卡内 `SIO` 单对/8 对并发带宽、小包延迟与单 die HBM 带宽 |
| **PD 连通与正确性诊断** | `docs/evidence/ascend910c/colocated-concurrency/run-20261202T031025Z-c-pd/` | 16/16 组合全通 | 打通 8-rank 四类缓存真实传输与逐页 SHA-256 校验；修复 D 尾单 token 误进图、Engram 跨前缀历史、逐层 4-slot/SWA 注册；证伪“贪心逐 token 一致”门槛（TP8 HCCL 非定序浮点抖动） |
| **首轮 1P1D 正式压测** | `docs/evidence/ascend910c/colocated-concurrency/run-20261203-pd-bench/RESULT.md` | **56/56 点、168 稳态轮次** | 完成 PD-1..PD-11（含 4096/256 双副本对照 PD-11）；修复高并发整块 `t7` 通知竞态（`register-before-enqueue.patch`） |
| **首轮压测计划与交接** | `docs/vllm-ascend-910c-pd-disaggregation-plan.md`、`docs/bots-910c-handoff.md` | 已归档 | 首轮测试协议与 BOTS 现场交接文档 |

---

### 1.2 核心实测数据汇总

#### A. 硬件互联与 HBM 实测边界（`run-20261202T031025Z-b-interconnect`）
- **拓扑事实**：每张物理卡内 2 个 die（`2k ↔ 2k+1`）通过 **SIO** 直连（共 8 条）；跨卡通过 **HCCS_SW** 互联（共 112 条），同半机与跨半机带宽几乎无差异。
- **256 MiB 整块实测带宽**：
  - **卡内 SIO**：单对单向 **122.7–124.6 GB/s**（双向 **214.6 GB/s**）；**8 对并发单向 904.6–919.2 GB/s**（双向 **1,444.2 GB/s**，扩展效率 91–93%）。
  - **跨卡 HCCS_SW**：单对单向 **107.9–108.8 GB/s**（双向 172–181 GB/s）；**8 对并发单向 799.7–811.1 GB/s**（双向 **1,157.0 GB/s**）。
  - **小包特征**：`≤ 4 MiB` 受启动延迟主导（单对 ~0.13 ms，8 对 ~0.32 ms），4 MiB 切块传 256 MiB 时 8 对聚合带宽骤降至 138–155 GB/s。
- **单 die HBM 拷贝带宽（1 GiB）**：614.7 GB/s 读 + 614.7 GB/s 写 = **1,229.3 GB/s**。
- **V4.1 单请求真实 KV 传输量（8 rank 合计）**：1023 tokens 约 **81.04 MiB**（逻辑 65.54 / 页 77.29 MiB）；4095 tokens 约 **184.90 MiB**（逻辑 133.16 / 页 176.33 MiB）。

#### B. 1024/256 场景：同构 1P1D（TP8→TP8）vs 8 卡双副本混部

| 场景 / 配置 | C1 (tok/s) | C16 (tok/s) | C32 (tok/s) | C64 (tok/s) | C128 (tok/s) | C256 (tok/s) | 稳态 K5 接受率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| **8 卡混部双副本 SPEC0** | — | — | 148.49 | 221.46 | **228.12** | 225.85 | — |
| PD-1 (HCCS 整块 SPEC0) | 28.91 | 93.74 | 150.70 | 162.80 | 163.01 | 162.38 | — |
| PD-4 (SIO 整块 SPEC0) | 29.89 | — | 150.00 | 162.31 | 162.21 | — | — |
| **8 卡混部双副本 K5** | — | — | 357.87 | **658.87** | 669.80 | **676.73** | **53–55%** |
| PD-2 (HCCS 整块 K5) | 64.96 | 258.50 | 412.49 | 468.82 | 465.17 | 465.58 | 44–45% |
| PD-3 (SIO 整块 K5) | 69.00 | 262.94 | 416.72 | 466.07 | 463.76 | 464.54 | 44–45% |
| PD-5 (HCCS 逐层 K5) | 66.85 | — | **433.45** | 465.71 | 465.09 | — | 44–45% |
| PD-6 (SIO 逐层 K5) | 69.51 | — | 428.59 | 467.83 | 465.24 | — | 44–45% |
| PD-7 (HCCS 整块 P2048 K5) | 65.11 | — | 431.47 | 469.25 | 466.87 | — | 44–45% |

#### C. 4096/256 长输入场景：同构 1P1D vs 8 卡双副本混部（`PD-11` 已补齐）

| 配置（4096/256, K5） | C1 | C8 | C16 | C32 | C64 | C16/C32 请求 P95 | 稳态 K5 接受率 |
|---|---:|---:|---:|---:|---:|---|---:|
| **PD-11（8 卡双副本混部）** | **58.79** | 98.39 | 138.43 | 225.92 | **320.21** | 39.95s / 48.44s | **47.5–50.6%** |
| PD-8（HCCS 整块） | 51.09 | 98.21 | 186.59 (**+34.8%**) | 248.22 (**+9.9%**) | 248.48 (0.776×) | 26.69s / 38.77s | 39.1–40.7% |
| PD-9（SIO 整块） | 54.27 | 99.44 | 189.37 (**+36.8%**) | **248.91 (+10.2%)** | 252.44 (0.788×) | **26.37s / 38.12s** | 37.5–40.9% |
| PD-10（SIO 逐层） | 53.72 | **100.16** | **190.38 (+37.5%)** | 245.45 (+8.6%) | 243.56 (0.761×) | 28.06s / 39.68s | 36.0–41.1% |

---

### 1.3 首轮同构 1P1D 的四条决定性结论（为何必须升级架构）

1. **PD 分离本身已经在中并发和长输入下证明了巨大价值**：
   - 1024/256 在 C32 领先 8 卡混部 **+15% ~ +21%**；
   - 4096/256 在 C16 领先 8 卡混部 **+35% ~ +37.5%**（请求 P95 从 40.0s 降至 **26.4s**），在 C32 仍领先 **+10.2%**（38.1s vs 48.4s）。
2. **高并发（C64+）输给双副本混部的根因完全不在 KV 传输带宽，而在“单 D 采用 MLA+TP8 的结构性浪费”**：
   - 整块 KV 传输实际仅耗时 **1.1–2.0 ms**（4096 达 111–177 GB/s），占整条请求时间不到 0.5%；
   - `DeepSeek-V4.1-Flash` 是 **Sparse MLA（`num_key_value_heads=1`）**，在 D 侧跑纯 `TP8` 会把同一份 KV Cache **在 8 个 die 上完整复制 8 份**，同时每步 decode 承受 ~91 次 TP `all_reduce` 且受限于单实例 `max_num_seqs=32` 与单槽 ACLGraph（`FULL_DECODE_ONLY([1])`，C64 下图回放率 0%）；结果 1024/256 下 P 常态闲置（`running=4–6`、KV 4–5%），单 D 在 469 tok/s 封顶，白白浪费一半算力。
3. **PD D 侧 K5 投机接受率存在 ~9–10 个百分点的异常落差**：
   - 1024/256：PD 稳态 44–45% vs 混部 53–55%；
   - 4096/256：PD 稳态 39–41% vs 混部 `PD-11` 49–50%（平均接受长度 3.0 vs 3.5）。
   - 仅这一项差距就吃掉了 D 侧约 **15–20%** 的实际输出吞吐，且极可能与 `N-1 / 1` 交接路径上草稿模型（MTP/DSpark）前缀 KV 或隐状态未完整衔接有关。
4. **SIO 卡内交错放置已证明净正收益，且在非对称 DP-Decode 下价值将成倍放大**：
   - 即便在同构 TP8→TP8 下，SIO 交错已让 C1 TTFT P95 降低 **18%（1024）~ 26%（4096）**、C1 吞吐提升 **+3.4% ~ +6.2%**，且高并发无负作用；
   - 一旦 D 切换到 `DP×TP×EP8`，结合 MLA `num_kv_heads=1`（每个 P rank 都持有完整 KV 副本），SIO 卡内直连可实现**按目标 D DP 组精准单卡点对点传输**，将全机 KV 传输流量直接削减 **2× / 4× / 8×**，并允许多个 D DP 组并发打满 **905–919 GB/s** 卡内聚合带宽。

---

## 二、下一阶段架构方案：卡内 SIO × 非对称 P(TP8×EP8) / D(DP×TP×EP8)

### 2.1 核心并行策略与物理卡映射

基于已核实的模型权重结构与冻结栈边界：
- **为什么暂不启用 `PCP8 / DCP8`**：当前冻结栈 `core/deepseek_v41.py:348`（`validate_cache_runtime`）、`dsa_v41.py:1076`（`supports_dcp=False`）与 `engram_hbm.py:92` 均硬性要求 `PP=DCP=PCP=1`，且上游实验性 DCP8 分支存在 `npu_sparse_flash_mla` 在 `T >= 560` 产出 NaN/乱码的算子缺陷。因此 **PCP/DCP 列为独立的底层算子跟踪项，不阻塞本阶段 PD 分离落地**。
- **为什么 `D = DP × TP × EP8` 是 MLA + MoE 在 910C 上的最优解**：
  - 精确权重拆分（来自 `quant_model_description.json` + `config.json`）：40 层 × 384 个路由 MoE 专家（W4A8）合计 **~282.7 GB**，在 `EP8` 下每 die 仅占 **35.33 GB**（占 TP8/EP8 实测 37.43 GB/die 的 >94%）；
  - 全部会随 TP 缩小而复制的非 MoE 权重（Attention W8A8 + Shared Experts W8A8 + Embed/`lm_head` BF16）全模型合计仅 **~9–11 GB**！
  - 因此在保持 `EP8` 不变的前提下，逐步减小 D 侧 TP、增大 DP，每 die 显存增量完全可控，同时成倍放大有效非冗余 KV 容量、并发槽位与解码吞吐，并成倍削减 Attention TP `all_reduce` 通信：

| D 侧并行形态 | 单 die 权重增量 | 预计每 die 可用 KV | 全 D 等效非冗余 KV | 独立并发槽位倍率 | 相比 TP8 单请求 KV 传输量 | 64 GB HBM 可行性与关键配置 |
|---|---:|---:|---:|---:|---:|---|
| 基线 `DP1×TP8×EP8` | +0 GB | ~8.0 GB（K5 ~6.0） | ~8.0 GB（1.0×） | 1×（32） | 1×（8 份重复传） | 已验证（`GPU_UTIL=0.85`） |
| **阶梯 1：`DP2×TP4×EP8`** | **+~1.2 GB** | ~6.8–6.9 GB | **~13.8 GB（1.7×）** | **2×（64+）** | **1/2（仅传 4 对 SIO）** | **轻松装下**（参考仓已验证启动） |
| **阶梯 2：`DP4×TP2×EP8`** | **+~3.7 GB** | ~4.3 GB | **~17.2 GB（2.15×）** | **4×（128+）** | **1/4（仅传 2 对 SIO）** | **可装下**（需小幅收紧纯 D 激活缓存） |
| **阶梯 3：`DP8×TP1×EP8`** | **+~8.0–9.5 GB** | ~2.0–3.5 GB | **~16–28 GB（2–3.5×）** | **8×（256+）** | **1/8（仅传 1 对 SIO）** | **可冲击**：纯 D 降 `BAT_TOKENS=256–512` + `GPU_UTIL=0.90–0.92`，彻底消除 D 侧 Attention TP `all_reduce` |

- **物理 die 放置（固定卡内 SIO 交错拓扑）**：
  - **Prefill（P）**：全部 8 张物理卡的**偶数 die** `{0, 2, 4, 6, 8, 10, 12, 14}`，运行 `TP8 × EP8`（每张卡各占 1 die）；
  - **Decode（D）**：全部 8 张物理卡的**奇数 die** `{1, 3, 5, 7, 9, 11, 13, 15}`，按阶梯依次验证 `DP2×TP4×EP8` → `DP4×TP2×EP8` → `DP8×TP1×EP8`；
  - **卡内直连一一配对**：对任意物理卡 `k ∈ {0..7}`，P 的第 `k` 个 rank（`die 2k`）与 D 的第 `k` 个全局 rank（`die 2k+1`）**同处一张物理卡**，直接走卡内 **SIO**（单对 123–125 GB/s，8 对并发 905–919 GB/s）。

### 2.2 卡内 SIO 非对称传输设计（利用 MLA `num_key_value_heads=1`）

```text
物理卡:     Card 0      Card 1      Card 2      Card 3      Card 4      Card 5      Card 6      Card 7
P (TP8):   [die 0]     [die 2]     [die 4]     [die 6]     [die 8]     [die 10]    [die 12]    [die 14]
              │ SIO       │ SIO       │ SIO       │ SIO       │ SIO       │ SIO       │ SIO       │ SIO
              ▼           ▼           ▼           ▼           ▼           ▼           ▼           ▼
D (DP4×TP2):[die 1]     [die 3]     [die 5]     [die 7]     [die 9]     [die 11]    [die 13]    [die 15]
            └── DP Group 0 ──┘      └── DP Group 1 ──┘      └── DP Group 2 ──┘      └── DP Group 3 ──┘
```

- **核心原理**：
  1. 由于 MLA 的 `num_key_value_heads=1`，P 的每个 TP rank `k` 上都存有一份**完整且等价的 KV/Indexer/State 页集**；
  2. 当路由层将一条请求分配给 D 的第 `g` 个 DP 组（覆盖全局 rank 集合 $R_g = \{g \cdot m, \dots, (g+1)m - 1\}$，其中 $m = \text{TP}_D = 8 / \text{DP}_D$）时：
     - **仅由 P 上同卡对应的 $m$ 个 rank（$k \in R_g$，即偶数 die $2k$）通过卡内 SIO 向奇数 die $2k+1$ 推送 KV**；
     - 其余 $8 - m$ 个 P rank 不参与该请求的 KV 传输（零跨卡 HCCS 流量，零冗余拷贝）；
     - 不同 DP 组的请求可同时占用不同物理卡上的独立 SIO 链路并行传输：
       - `DP2×TP4`：单请求传输量减半（4 对 SIO），2 组并发可打满 8 对 SIO；
       - `DP4×TP2`：单请求传输量降为 **1/4**（2 对 SIO），4 组并发打满 8 对 SIO；
       - `DP8×TP1`：单请求传输量降为 **1/8**（仅 1 对 SIO：1024 约 **10.1 MiB**、4096 约 **23.1 MiB**，单卡 SIO 理论传输时间 **< 0.2 ms**），8 组完全并发无争用！
- **连接器改造范围（基于已验证的整块 `t7` + `register-before-enqueue.patch`）**：
  - 优先在**整块 `t7`** 路径实现（实测 1.1–2.0 ms 且稳定性远高于逐层小包；待整块跑赢基线后再评估是否需要逐层）；
  - 扩展 `MooncakeHybridConnector` 的 rank 映射表与元数据通知：支持 `P(TP=8) → D(DP=k, TP=m)` 的子集 rank 路由（P 端仅在 `p_rank in target_d_global_ranks` 时执行 RDMA/SIO 写入，或由 D 侧对应 `d_global_rank` 定向从 `p_rank == d_global_rank` 拉取）；
  - 保持已验证的全部 4 项正确性补丁：`compressor_triton.fix.patch`、`reference-prompt-tail.patch`、Engram 跨边界历史还原、`register-before-enqueue.patch`。

---

## 三、分阶段执行计划与验证门禁

### 阶段 0：零风险高收益前哨（纯软件诊断与参数优化，1–2 天）
在改动并行形态前，先把首轮 1P1D 中暴露的两个明确短板查清并量化收益（均可在现有 16 die SIO `t7` 上直接对照验证）：

1. **攻克 PD D 侧 K5 接受率跌落 9–10 pp 的根因（最高优先级）**：
   - **现象**：同语料、同模型，混部 K5 稳态接受率 53–55%（1024）/ 49–50%（4096），而 PD 仅 44–45%（1024）/ 39–41%（4096），串行 smoke 即存在 ~10 pp 落差。
   - **首要排查假设**：
     1. 草稿模型（DSpark / MTP）自身的 KV Cache 或状态是否未包含在 4 类跨机传输缓冲中，导致 D 侧草稿模型丢失前 `N-1` 个 prompt token 的注意力上下文（这与 4096 掉幅大于 1024 完全吻合）；
     2. `N-1 / 1` 交接的首步 `target hidden_states` 是否在 D 尾 eager 路径或 `reference-prompt-tail.patch` 中与混部路径存在错位/缺失；
     3. D 侧 K5 `draft_decode` 在首次接管外部 KV 后的 slot/block table 对齐问题。
   - **目标**：将 PD D 侧稳态 K5 接受率恢复至与混部同水平（1024 ≥ 52%、4096 ≥ 48%），预期单此一项即可为 PD 带来 **+15% ~ +20%** 吞吐提升。

2. **释放纯 D 侧单实例解码潜力（`max_num_seqs` 与多档 ACLGraph）**：
   - 评估将纯 D 的 `max_num_seqs` 从 32 放宽至 `64 / 128`（此前受限于混部 prefill+decode 共享显存，纯 D 仅在 1024 C64 占用 ~14.5% KV，仍有大量空闲 KV 槽位）；
   - 评估纯 D 启用多档 target decode ACLGraph（如 `capture_sizes = [1, 2, 4, 8, 16, 32, 64]`，保持 `draft eager` 以避开已记录的双图 K5 崩溃故障 `GRAPH-ON-INCIDENT.md`），消除高并发下 0% 图回放带来的 host dispatch 瓶颈。

---

### 阶段 1：独立 8-Die D 侧原生 `DP × TP × EP8` 跑通与单点摸底（2–3 天）
先**不接 P**，只在 8 个空闲 die（或奇数 die `{1,3,5,7,9,11,13,15}`）上把纯 D 的三种 DP 形态逐级跑通并测出真实显存余量与解码上限（复用上游 `dp_matrix v5` 经验：**显式 NUMA interleave `0-3` + 限制加载线程数，避免 Host NUMA OOM**）：

| 实验编号 | D 并行配置 | 关键参数 | 必测内容 | 通过门禁 |
|---|---|---|---|---|
| **D-DP2** | `DP2 × TP4 × EP8` | `GPU_UTIL=0.85`, `BAT_TOKENS=1024`, `max_num_seqs=64/DP` | SPEC0 & K5 下的 HBM 峰值、可用 KV、C1 延迟、C32/C64/C128 稳态吞吐 | 稳定启动 0 OOM，输出通顺，K5 接受率正常，C64/C128 吞吐明显高于单 TP8（> 380 / > 500 tok/s） |
| **D-DP4** | `DP4 × TP2 × EP8` | `GPU_UTIL=0.88`, `BAT_TOKENS=512–1024`, `max_num_seqs=32–64/DP` | 同上 + 检查 `EP8` All-to-All 在 DP4 下的调度与延迟 | 0 OOM，KV 槽位充裕，C64/C128 吞吐继续爬坡 |
| **D-DP8** | `DP8 × TP1 × EP8` | `GPU_UTIL=0.90–0.92`, `BAT_TOKENS=256–512`, 纯 D 裁剪预分配缓冲 | 同上 + 实测是否彻底消除 Attention TP `all_reduce` 的收益与单流延迟变化 | 若 64 GB HBM 装下且无抖动则晋级；若 K5 下 HBM 紧缺则明确记录边界并选定 `DP4×TP2` 或 `DP2×TP4` 为主线 |

> **注意**：务必在此阶段验证 `compressor_triton.fix.patch` 在 `DP>1` 下的 `_ring_pooled` 行为与多档 ACLGraph 兼容性。

---

### 阶段 2：卡内 SIO 非对称连接器改造与逐页 SHA 正确性门禁（2–3 天）
将阶段 1 胜出的 D 侧并行形态（优先 `DP2×TP4×EP8` 验证通路径，随后无缝推广至 `DP4×TP2×EP8` / `DP8×TP1×EP8`）与偶数 die 的 `P(TP8×EP8)` 对接：

1. **连接器实现（`MooncakeHybridConnector` 非对称 SIO 路由）**：
   - 建立 `p_rank k (die 2k) ↔ d_global_rank k (die 2k+1)` 的静态 SIO 建链；
   - Proxy / Scheduler 选定目标 D 的 `dp_rank = g` 后，随请求元信息下发 `target_d_ranks = [g*m .. (g+1)*m - 1]`；
   - P 侧仅让 `tp_rank ∈ target_d_ranks` 执行整块 SIO KV 写入/注册，其余 P rank 跳过该请求的传输与等待；
   - 保持 `register-before-enqueue.patch`、Engram 边界历史同步及 D 尾 eager 补丁。
2. **复用并升级 4 项准入验收门禁**：
   - **逐页 SHA-256 门**：短例 + 2 条 `1024/256` + 1 条 `4096/256`，验证目标 DP 组内全部 `m` 个 D rank 的 4 类缓存页与对应卡内 P rank **100% SHA-256 一致**，并确认路由轮询覆盖所有 `g ∈ {0..DP-1}`；
   - **执行边界门**：确认 P 实算 `[0, N-1)`，目标 D DP 组外部命中 `N-1` 且仅算末 token `[N-1, N)`，非目标 D DP 组零多余传输；
   - **传输量与带宽门**：实测单请求 wire bytes 严格按 `1/DP` 下降（如 DP4 1024 约 ~20.3 MiB、4096 约 ~46.2 MiB），压测前关闭逐页 SHA 调试哈希；
   - **投机与文本门**：输出通顺、`finish_reason=length`、K5 接受率达标（若阶段 0 修复生效，目标 ≥ 50% @ 1024 / ≥ 46% @ 4096）。

---

### 阶段 3：16-Die 卡内 SIO 非对称 PD 正式并发压测（与混部双副本正面决战，2–3 天）

沿用 `run-20261203-pd-bench/PROTOCOL.md` 严格同口径（3 轮独立稳态窗 ≥ 60 s 且 ≥ 2C、固定语料、`generation_tokens_total` target 吞吐、全链路阶段拆解），输出独立新目录（如 `run-202612xx-pd-sio-dp/`）：

| 压测组 | P 配置（偶 die） | D 配置（奇 die） | 传输方式 | 输入/输出 | 并发档位 | 对比目标（胜负线） |
|---|---|---|---|---|---|---|
| **SIO-PD-1** | `TP8×EP8` (`BAT=8192`) | 阶段 0 优化后 `TP8×EP8` + K5 接受率修复 | 整块 SIO (`t7`) | 1024/256 | C1, 32, 64, 128 | 量化阶段 0（K5 修复 + `max_num_seqs`/多档图）对同构 PD（469 tok/s）的净增量 |
| **SIO-PD-2** | `TP8×EP8` (`BAT=8192`) | **`DP2×TP4×EP8`** + K5 | 非对称整块 SIO（4 对/req） | 1024/256 | C1, 16, 32, 64, 128, 256 | 正面冲击 8 卡双副本混部 **676.73 tok/s**，同时看 TTFT/TPOT 全面领先 |
| **SIO-PD-3** | `TP8×EP8` (`BAT=8192`) | **`DP4×TP2×EP8`** + K5 | 非对称整块 SIO（2 对/req） | 1024/256 | C1, 16, 32, 64, 128, 256 | 验证高并发解码扩展上限与 1/4 KV 流量收益 |
| **SIO-PD-4** | `TP8×EP8` (`BAT=8192`) | **`DP8×TP1×EP8`** + K5（若阶段 1 过关） | 非对称整块 SIO（1 对/req） | 1024/256 | C1, 16, 32, 64, 128, 256 | 验证全免 D 侧 Attention TP `all_reduce` + 单卡单对 SIO 终极形态 |
| **SIO-PD-5** | `TP8×EP8` (`BAT=8192/16384`) | 上述胜者 `DPk×TPm×EP8` + K5 | 非对称整块 SIO | **4096/256** | C1, 8, 16, 32, 64, 128 | 巩固 C16/C32 优势，并观察 P 侧吞吐上限与 C64 是否反超 `PD-11`（320.21 tok/s） |
| **SIO-PD-6（SPEC0 消融）** | `TP8×EP8` | 上述胜者 `DPk×TPm×EP8` + `SPEC0` | 非对称整块 SIO | 1024/256 | C1, 32, 64, 128, 256 | 排除投机波动，直接对比 8 卡混部 SPEC0 峰值 **228.12 tok/s** |

---

### 阶段 4（可选扩展）：长输入 C64+ P 侧瓶颈破解
在 `PD-9 C64`（4096/256）中，已经观测到 `P` 成为主瓶颈（`P running=3 / waiting=42`，排队 P95 41s，而 D 仅 running 26）。当阶段 3 释放 D 侧算力后，在 4096+ 长输入高并发场景下可进一步评估：
1. **放宽 P 侧 `max_num_batched_tokens`**（8192 → 16384，利用纯 P 无长解码驻留、KV 仅占 5% 的空闲 HBM）；
2. **P 侧也切换 `DP2 × TP4 × EP8`（半机粘性 SIO 路由）**：偶 die `{0,2,4,6}` 与 `{8,10,12,14}` 各自作为独立 P DP 组，分别只通过卡内 SIO 投喂同半机的奇 die `{1,3,5,7}` 或 `{9,11,13,15}`，在不跨卡走 HCCS 的前提下翻倍 P 侧长输入并发处理能力；
3. **跟踪上游 `npu_sparse_flash_mla` 修复**：待算子在 `T >= 560` 无 NaN 后，再评估 P 侧引入 `PCP/DCP` 支持超长上下文（16k–64k）。

---

## 四、主要工程风险与对策

| 风险项 | 触发场景 | 应对策略 |
|---|---|---|
| **Host NUMA OOM** | D 侧 `DP4 / DP8` 多进程同时加载权重 | 严格沿用 `dp_matrix v5` 经验：显式 `numactl --interleave=0-3`（或等权绑定）+ 限制 safetensors 并发加载线程 + 分批初始化校验，启动前确认 Host `MemAvailable > 400 GiB` |
| **D 侧 `DP8×TP1` HBM 吃紧** | 64 GB HBM 需容纳 35.3 GB MoE + ~9–11 GB 完整非 MoE + K5 草稿 + 激活 | 纯 D 大幅下调 `max_num_batched_tokens`（256–512）释放 prefill 激活与 `_ring_pooled` 缓冲，上调 `GPU_UTIL=0.90–0.92`；若仍不足则以 **`DP4×TP2×EP8`** 为生产主力 |
| **多档 ACLGraph 与 K5 交互异常** | 此前全开双图在 C32 出现 K5 接受率塌方（1.72%） | 严格遵循“**仅 target 开多档 decode 图，draft 保持 eager**”，并在阶段 0/1 单独验证 C1/C32/C64 接受率无衰减后再放行 |
| **D 侧 DP 负载均衡与 KV 通知乱序** | 非对称 `P(TP8) → D(DPk)` 高并发交错请求 | 路由层按各 DP 组实时 `running + waiting` 最少负载调度，并完整保留 `register-before-enqueue.patch` 防止通知早到丢失 |
| **现场与数据安全** | 910C 多轮切换实验 | 每次动工前核验 `/root/syf/data_yf` RW 挂载与 UUID `3200034b-d91e-41a7-955c-a8382e4dd1b8`；只写独立新证据目录；保留原容器 A `ee58d19f7c16` 并在收官后恢复校验 |
