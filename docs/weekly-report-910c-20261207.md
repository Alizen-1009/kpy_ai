# Ascend 910C 单机推理与 PD 分离阶段汇报（2026-12-07）

> **汇报范围**：单机 Ascend 910C（8 物理卡 = 16 die，64 GB HBM/die）上 `DeepSeek-V4.1-Flash`（MoE W4A8 + 其余 W8A8）基于 `vLLM-Ascend` 的量化落地、多卡并发、PD 分离及 8K–128K 长上下文全量测试总结与下周规划。

---

## 一、总体进展一览（TL;DR）

本周围绕单机 910C 完成了从**混合量化落地 → 底层故障闭环 → 互联带宽摸底 → 4卡/8卡混部并发 → 8卡 1P1D 分离 → 8K–128K 长上下文对标**的完整验证链路（累计正式压测 **100+ 档位、上千条长短请求零崩溃、零抢占**），核心结论如下：

1. **硬件与传输底盘已彻底打通**：实测卡内 **SIO 8 对并发带宽 905–919 GB/s**（高于跨卡 HCCS 的 800–811 GB/s）；卡内 SIO 1P1D 已实测支撑到 **128K 上下文**，单请求同步搬运 **4.38 GB** KV（95,896 页 100% SHA-256 校验通过）仅需 **12.47 ms（351.4 GB/s）**，占整条请求耗时不到 0.01%。
2. **PD 分离在中并发与长上下文已显现明显优势**：1024/256 C32 领先 8 卡混部 **+15%~21%**；4096/256 C16 领先 **+37.5%**（P95 请求延迟降 34%）；128K C4 领先 **+10.1%**（首 token 后 TPOT 快 **5.35×**、P99 延迟降 **34%**）。
3. **精准定位出当前性能受限的三大根因（对应下周直接可兑现的大幅提速空间）**：
   - **① 多并发图回退（影响 4×–6×）**：当前冻结配置仅捕获单槽 decode 图 `FULL_DECODE_ONLY([1])`，在并发 `C >= 2` 时 **99.1% 退化回 Eager 执行**，导致 TPOT 从 16 ms 暴涨 8.35× 至 134 ms（直接解释了多并发相对 `vllm-ascend:v0.34.0rc1` 的 6 倍差距）；
   - **② D 侧 MLA + TP8/DP1 结构性浪费**：模型是 Sparse MLA（`num_key_value_heads=1`），D 侧跑 `DP1×TP8×EP8` 导致 KV 复制 8 份且 `max_num_seqs=32` 封顶，1024 高并发下 **49%–75% 耗时堵在 D 排队**；
   - **③ PD 路径 K5 投机接受率低 9–10 个百分点**（1024：44–45% vs 混部 53–55%），损失约 15%–20% D 侧吞吐。

---

## 二、本周已完成工作详述

### 2.1 混合量化权重落地与并行显存账核实
- 完成 `DeepSeek-V4.1-Flash` 发布混合量化权重在 910C 的验证落地：
  - **MoE 路由专家（40 层 × 384 专家）采用 W4A8**：全量 282.7 GB，在 `EP=8` 下每 die 占 **35.33 GB**（占单 die 总权重的 >94%）；
  - **Attention（Sparse MLA）与 Shared Experts 采用 W8A8**（含 BF16 Embed/`lm_head` 全模型仅 **~9–11 GB**）。
- 明确当前全部实验均运行在 **`DP=1 × TP=8 × EP=8`**；同时由权重结构推导证实：**保持 `EP=8` 不变，将 D 侧改为 `DP2×TP4` / `DP4×TP2` / `DP8×TP1`，单 die 权重仅增 `+1.2 / +3.7 / +8~9.5 GB`**，在 64 GB HBM 上具备明确可行性。

### 2.2 底层稳定性缺陷与 PD 边界问题闭环
- **修复高并发核心崩溃**：定位并修复 `_pool_kernel` 负偏移前读触发的 SMMU `0x800000 / 507035` 硬件异常（`compressor_triton.fix.patch`），单 die 复现与 4/4 验证通过，后续 100+ 正式压测点零复发。
- **修复 PD 分离 4 项关键边界缺陷**：D 侧单 token prompt 尾部误进单槽 decode 图、Engram 跨前缀历史还原、逐层传输 4-slot/SWA 页枚举、以及高并发整块 `t7` 连接器通知竞态（`register-before-enqueue.patch`）。
- **明确正确性验收标准**：证实 TP8 下普通 HCCL `all_reduce` 存在浮点非定序抖动，建立“8-rank 四类缓存逐页 SHA-256 100% 匹配 + `N-1/1` 执行边界核验 + K5 接受率健康”的工程准入门禁。

### 2.3 单机 910C 互联与 HBM 真实带宽摸底
完成 1,827 组链路 + 144 组 HBM 微基准实测：

| 链路 / 存储维度 | 单对单向（256 MiB） | 单对双向 | 8 对并发单向 | 8 对并发双向 | 结论 |
|---|---:|---:|---:|---:|---|
| **卡内 SIO**（同卡偶/奇 die，8 条） | **122.7–124.6 GB/s** | 214.6 GB/s | **904.6–919.2 GB/s** | **1,444.2 GB/s** | 扩展效率 91–93%，显著优于跨卡 |
| **跨卡 HCCS_SW**（112 条） | 107.9–108.8 GB/s | 172–181 GB/s | 799.7–811.1 GB/s | 1,157.0 GB/s | 同半机与跨半机几乎无差异 |
| **单 die HBM 拷贝**（1 GiB） | — | — | — | **1,229.3 GB/s** | 614.7 读 + 614.7 写 |

### 2.4 单机 4 卡 / 8 卡混部 & 8 卡 1P1D 并发压测（1024/256 & 4096/256）

完成修复栈混部基线（24/24 点）与 1P1D 全量压测（56/56 点，168 稳态轮次，含 HCCS vs SIO、整块 vs 逐层、1024 vs 4096 消融）：

| 场景 / 指标 | 单机 4 卡混部（8 die） | 单机 8 卡双副本混部（16 die） | 单机 8 卡 1P1D（SIO 整块） | 1P1D vs 同 8 卡混部结论 |
|---|---:|---:|---:|---|
| **1024/256 · SPEC0 峰值** | 146.83 tok/s (C64) | **228.12 tok/s** (C128) | 162.80 tok/s (C64–C128) | C32 略胜；C64+ 单 D 饱和（0.71×） |
| **1024/256 · K5 · C32** | 378.25 tok/s | 357.87 tok/s | **416.72 – 433.45 tok/s** | **1P1D 领先 +16% ~ +21%** |
| **1024/256 · K5 · C64–C256** | 379.16 tok/s (C64) | **658.87 – 676.73 tok/s** | 465.58 – 469.25 tok/s | 单 D 锁死（D 排队占 49%–75%，P 闲置） |
| **4096/256 · K5 · C16** | — | 138.43 tok/s（P95 40.0s） | **189.37 – 190.38 tok/s**（P95 26.4s） | **1P1D 领先 +36.8% ~ +37.5%** |
| **4096/256 · K5 · C32** | — | 225.92 tok/s（P95 48.4s） | **248.91 tok/s**（P95 38.1s） | **1P1D 领先 +10.2%** |
| **4096/256 · K5 · C64** | — | **320.21 tok/s**（P95 69.7s） | 252.44 tok/s（P95 71.9s） | 反转成 **P 排队瓶颈（占 62%）** |

- **SIO vs HCCS 实测差异**：单流 C1 TTFT P95 降低 **18%（1024）~ 26%（4096）**；整块 KV 传输耗时仅 **1.1–2.0 ms**（< 0.05%）。
- **算子与通信拆解**：1K 短 Prefill 下 MoE 整体（计算 15.2% + EP AllToAll 9.2%）占 **24.4%**、Attention/MLA **20.9%**、总暴露通信 **22.6%**；8K–32K 长 Prefill 下设备 **98.5%–99.7% 满载**，Attention+Indexer 升至 **~42%**、mHC **~22%**、真实通信暴露仅 **~11%**（AIV 向量/标量受限）。

### 2.5 多上下文长度（8K – 128K / 输出 1024）三轨对标压测

按 `vllm-ascend:v0.34.0rc1` 参考口径完成 7 档 × 3 轨 = **21/21 档、990/990 请求、0 抢占**，交付 1,013,760 target tokens：

| 档位（C · 输入/输出） | 参考图 `v0.34.0rc1`（tok/s · TPOT） | **4 卡单实例**（tok/s · TPOT） | **8 卡 SIO 1P1D**（tok/s · TPOT） | **8 卡双副本**（tok/s · TPOT） | 1P1D / 双副本 |
|---|---|---|---|---|---|
| **C1 · 8.4K / 1K** | 60.98 · 15.05ms | 54.12 · **16.07ms** | 49.30 · 17.81ms | 52.15 · 16.48ms | 0.95× |
| **C4 · 8.4K / 1K** | 186.63 · 19.07ms | **28.29 · 134.27ms** | 35.45 · 105.56ms | 37.98 · 100.93ms | 0.93× |
| **C8 · 8.4K / 1K** | 276.91 · 25.99ms | 55.88 · 134.14ms | 81.65 · 89.68ms | 83.09 · 91.57ms | 0.98× |
| **C8 · 16.7K / 1K** | 213.52 · 32.67ms | 52.50 · 138.57ms | **81.78 · 84.37ms** | 75.26 · 96.36ms | **1.09×** |
| **C4 · 31.8K / 1K** | 126.34 · 26.43ms | 27.28 · 133.91ms | 38.54 · 90.51ms | 39.18 · 91.71ms | 0.98× |
| **C4 · 63.5K / 1K** | 82.83 · 37.45ms | 21.19 · 163.33ms | **32.83 · 94.23ms** | 32.32 · 98.20ms | **1.02×** |
| **C4 · 127K / 1K** | 44.20 · 64.32ms | 15.53 · 207.78ms | **28.28 · 20.04ms** | 25.69 · 107.21ms | **1.10×** |

- **128K 卡内 SIO 传输实测**：单请求 8-rank 载荷 **4.38 GB**，**95,896/95,896 页**逐页 SHA-256 100% 匹配，中位传输跨度 **12.47 ms**（有效带宽 **351.39 GB/s**）。
- **定位多并发差距根因**：C1 时 99.5% 走单槽 ACLGraph（TPOT 16.07 ms，接近参考图 15.05 ms）；C4 时 **99.1% 退回 Eager**（44 次图回放 vs 4,718 次直接执行），导致 TPOT 恶化 **8.35×**、C4 吞吐反而只有 C1 的一半。
- **数据透明说明**：本轮英文书摘 + `temperature=0.0` + 强制 1024 输出下，三轨均存在贪心复读现象（479/990 条），属解码策略与长续写语料特性，非 PD 传输异常。

---

## 三、下周工作计划（目标：卡内 SIO × 非对称 DP-Decode 全面反超混部）

### 目标部署架构

```mermaid
flowchart LR
    subgraph P_Side["Prefill：偶 die 0,2,4,6,8,10,12,14 (TP8 x EP8)"]
        P0["Card 0: die 0"]
        P1["Card 1: die 2"]
        P2["Card 2..7: die 4..14"]
    end
    subgraph D_Side["Decode：奇 die 1,3,5,7,9,11,13,15 (DPk x TPm x EP8)"]
        D0["Card 0: die 1 (DP Group 0)"]
        D1["Card 1: die 3 (DP Group 0/1)"]
        D2["Card 2..7: die 5..15 (DP Groups)"]
    end
    P0 -->|"卡内 SIO 124 GB/s (仅按目标 DP 组定向传输)"| D0
    P1 -->|"卡内 SIO 124 GB/s"| D1
    P2 -->|"卡内 SIO (单请求总流量降为 1/DP)"| D2
```

### 分阶段排期与预期产出

| 优先级 | 时间 | 核心任务 | 验收指标 / 预期收益 |
|---|---|---|---|
| **P0（快赢）** | **周一 – 周二** | 1. **开启纯 target 多档 decode ACLGraph**（`capture_sizes = [1,2,4,8,16,32,64]`，保持 `draft eager` 避开双图故障）+ 放开纯 D `max_num_seqs`（32→64/128）<br>2. **排查修复 PD D 侧 K5 接受率掉 9–10 pp**（重点检查 `N-1/1` 交接草稿模型前缀 KV/隐状态）<br>3. 本周全部新证据归档推仓 | • 消除 C≥2 的 Eager 回退，8K–64K C4/C8 TPOT 从 ~134 ms 降至 ~20–30 ms，**多并发吞吐预计提升 4×–6×**<br>• PD K5 接受率拉回混部水平（1024 ≥ 52%、4096 ≥ 48%），**再增 +15%~20% D 吞吐** |
| **P1（主线）** | **周三 – 周四** | **独立 8-Die D 侧原生 `DP × TP × EP8` 摸底**：<br>保持 `EP=8` 不变，按 **`DP2×TP4×EP8` → `DP4×TP2×EP8` → `DP8×TP1×EP8`** 依次跑通（显式 NUMA interleave 防 Host OOM，纯 D 收紧 `BAT_TOKENS` + 调优 `GPU_UTIL` 测清 64 GB HBM 上限） | • 跑通 ≥ `DP4×TP2×EP8`（冲击 `DP8×TP1×EP8`）<br>• 等效非冗余 KV 扩大 **1.7×–3.5×**，独立解码并发槽位扩大 **2×–8×** |
| **P1（落地）** | **周五起** | **卡内 SIO 非对称连接器改造 + 16-Die 正式压测**：<br>扩展整块 `t7` 连接器支持 `P(TP8×EP8) → D(DPk×TPm×EP8)` 的同卡子集 SIO 定向传输（利用 MLA `num_kv_heads=1` 将单请求 KV 流量压至 **1/2、1/4、1/8**），过全 DP 组逐页 SHA-256 验收后跑全量压测 | • 1024/256、4096/256、8K–128K 全并发段正面对比 8 卡双副本混部<br>• 目标 1024/256 突破 **677 tok/s**、全场景 TTFT/TPOT 占优 |
| **P2（跟踪）** | **并行** | 1. 评估升级/对接 `vllm-ascend:v0.34.0rc1`（核查其 128K Prefill 快 ~1.6× 的内核差异与多档图能力）<br>2. 优化长上下文评测语料与采样配置（规避贪心续写复读） | • 形成是否升级基础镜像的明确决策与 Prefill 提速路径 |

---

## 四、关联归档文档索引
- 全量技术总结：[docs/vllm-ascend-910c-benchmark-summary.md](file:///Users/alizen/Dev/kpy_ai/docs/vllm-ascend-910c-benchmark-summary.md)
- 下一阶段 SIO + DP-Decode 详细方案：[docs/vllm-ascend-910c-pd-sio-dp-plan.md](file:///Users/alizen/Dev/kpy_ai/docs/vllm-ascend-910c-pd-sio-dp-plan.md)
- 8K–128K 长上下文原始结果：[docs/evidence/ascend910c/colocated-concurrency/run-20261206-longctx-8k-128k/RESULT.md](file:///Users/alizen/Dev/kpy_ai/docs/evidence/ascend910c/colocated-concurrency/run-20261206-longctx-8k-128k/RESULT.md)
- 1024 & 4096 1P1D 正式压测原始结果：[docs/evidence/ascend910c/colocated-concurrency/run-20261203-pd-bench/RESULT.md](file:///Users/alizen/Dev/kpy_ai/docs/evidence/ascend910c/colocated-concurrency/run-20261203-pd-bench/RESULT.md)
- 互联与 HBM 微基准：[docs/evidence/ascend910c/colocated-concurrency/run-20261202T031025Z-b-interconnect/RESULT.md](file:///Users/alizen/Dev/kpy_ai/docs/evidence/ascend910c/colocated-concurrency/run-20261202T031025Z-b-interconnect/RESULT.md)
- `_pool_kernel` 故障根因闭环：[docs/evidence/ascend910c/colocated-concurrency/c16-pool-kernel-diag/ANALYSIS.md](file:///Users/alizen/Dev/kpy_ai/docs/evidence/ascend910c/colocated-concurrency/c16-pool-kernel-diag/ANALYSIS.md)
