# Ascend 910C 下周及后续阶段工作计划（2026-12-07 起）

> **核心主线**：
> 1. **近期快赢（P0）**：重开纯 target 多档 decode ACLGraph（预计多并发立即提速 4×–6×）、修复 PD 路径 K5 接受率 9–10 pp 落差、完成长文本复读 A/B 复核；
> 2. **核心架构升级（P1）**：落地 **卡内 SIO × 非对称 DP-Decode**（`P: TP8×EP8` → `D: DPk×TPm×EP8`），全面反超 8 卡双副本混部；
> 3. **长上下文深度并行（P2）**：攻克 **PCP（Prefill Context Parallel）与 DCP（Decode Context Parallel）** 依赖，打通超长序列计算与 KV 分片扩展；
> 4. **工程化自动优化闭环（P3）**：参考开源推理优化引擎 **[InferMatrixLab/InferRSI](https://github.com/InferMatrixLab/InferRSI)**，构建面向 Ascend 910C 的证据驱动 RSI 优化工作台与知识库。
>
> **关联架构详案**：[docs/vllm-ascend-910c-pd-sio-dp-plan.md](file:///Users/alizen/Dev/kpy_ai/docs/vllm-ascend-910c-pd-sio-dp-plan.md)

---

## 一、目标演进路线图

```mermaid
flowchart LR
    P0["P0 近期快赢\n多档 target 图 + K5 接受率修复 + 复读 A/B"]
    P1["P1 卡内 SIO 非对称 PD\nP: TP8xEP8 -> D: DPk x TPm x EP8"]
    P2["P2 长上下文并行 PCP & DCP\nV2 Runner / v0.34.0rc1 + SMLA 算子破障"]
    P3["P3 参考 InferRSI 建闭环\nKnowledge + Harness 门禁 + Benchmark + Dashboard"]
    P0 --> P1 --> P2
    P1 --> P3
    P2 --> P3
```

---

## 二、P0（下周前半：周一 – 周二）—— 立即兑现多并发收益与质量复核

### 1. 重开纯 target 多档 decode ACLGraph + 放开纯 D `max_num_seqs`（最高 ROI）
- **背景**：12-02 扩展图 SPEC0 的 SMMU `507035` 根因（`_pool_kernel`）已彻底修复，而接受率塌方关联的是 draft 图。
- **执行动作**：
  - 在已带 `compressor_triton.fix.patch` 的栈上，**保持 `draft eager`（禁用 draft 图）**，将 target decode 图桶从单槽 `[1]`（K5 为 `[6]`）放开至多档：**SPEC0 为 `[1, 2, 4, 8, 16, 32]`，K5 为 `[6, 12, 24, 48, 96, 192]`**（显存允许时进一步试探 64 并发桶）；
  - 将纯 D 的 `max_num_seqs` 从 32 放宽至 `64 / 128`；
  - 复测 1024/256（C1/C4/C16/C32/C64）与 8K–128K（LC-1/LC-2/LC-3/LC-7）。
- **验收标准**：
  - 连续通过 C32 / C64 稳态压测，0 设备异常、K5 接受率无塌陷；
  - 8K C4/C8 的 target 图命中率从 `<1%` 恢复至 `>95%`，**TPOT 从 ~134 ms 降至 ~20–30 ms**，4 卡单实例 C4/C8 吞吐回到 **180–280 tok/s** 级别（追齐 `v0.34.0rc1`）。

### 2. 排查并修复 PD 路径 K5 接受率低 9–10 pp 的根因
- **背景**：同口径下 PD 稳态 K5 接受率仅 44–45%（1024）/ 39–41%（4096），比混部（53–55% / 49–50%）低约 10 个百分点。
- **首要排查项**：
  1. `P=SPEC0` 不运行草稿模型，核查 DSpark 草稿模型自身前缀 KV（`draft SWA`）或状态是否在 `N-1 / 1` 交接中缺失；
  2. 核查 `N-1 / 1` 交接首步 `target hidden_states` 与 `reference-prompt-tail.patch` 对齐情况；
  3. 核查 D 侧接管外部 KV 后 draft slot/block table 初始化。
- **验收标准**：PD 稳态 K5 接受率拉回与混部基本持平（1024 ≥ 52%、4096 ≥ 48%），预期再提升 D 侧吞吐 **+15% ~ +20%**。

### 3. 长上下文文本复读 A/B 验证
- 从 `LC-1` 与 `LC-7` 各抽 10 条已知复读输入，对照测试：① 改用 `/v1/chat/completions`（带标准模板与问答/摘要指令）；② 合理采样（`temperature=0.6, top_p=0.95`，关闭 `ignore_eos`）；③ `SPEC0` vs `K5`。
- 明确量化本身与测试接口/贪心策略的各自贡献，固化后续长上下文评测语料模板。

---

## 三、P1（下周后半：周三 – 周五）—— 卡内 SIO × 非对称 DP-Decode 落地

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
    P0 -->|"卡内 SIO 124 GB/s (按目标 DP 组定向传输)"| D0
    P1 -->|"卡内 SIO 124 GB/s"| D1
    P2 -->|"卡内 SIO (单请求总流量降为 1/DP)"| D2
```

### 4. 独立 8-Die D 侧原生 `DP × TP × EP8` 阶梯摸底
- 保持 **`EP=8` 不变**（路由 MoE 占 35.33 GB/die），显式配 `numactl --interleave=0-3` + 限制加载线程防 Host NUMA OOM，依次摸底：
  - **`DP2 × TP4 × EP8`**（单 die 权重 +~1.2 GB，预计轻松装下，等效 KV 1.7×）；
  - **`DP4 × TP2 × EP8`**（单 die 权重 +~3.7 GB，收紧纯 D `BAT_TOKENS=512–1024`，等效 KV 2.15×）；
  - **`DP8 × TP1 × EP8`**（单 die 权重 +~8–9.5 GB，纯 D `BAT_TOKENS=256–512` + `GPU_UTIL=0.90–0.92`，实测消除 Attention TP `all_reduce` 的收益与 64 GB HBM 边界）。

### 5. 卡内 SIO 非对称连接器改造与 16-Die 正式压测
- 基于已验证的**整块 `t7` + `register-before-enqueue.patch`**，扩展 `MooncakeHybridConnector` 支持 `P(TP=8) → D(DP=k, TP=m)` 的同卡子集 SIO 定向传输（利用 MLA `num_key_value_heads=1`，单请求总 KV 流量降为 **1/2、1/4、1/8**）；
- 准入门禁：覆盖全部 `g ∈ {0..DP-1}` DP 组，短例 + 1024 + 4096 + 128K 四类缓存 100% 逐页 SHA-256 匹配且 wire bytes 严格按 `1/DP` 下降；
- 关哈希后跑全量 1024/256、4096/256、8K–128K 压测，目标 **1024/256 突破双副本 677 tok/s**，全场景吞吐与 TPOT/P99 反超 8 卡双副本混部。

---

## 四、P2（后续核心并行攻坚）—— PCP & DCP 上下文并行与新版内核评估

针对 32K–128K+ 超长上下文下出现的 **Prefill 单条耗时高（128K 40.5 s）** 与 **高并发长上下文 KV 容量受限** 问题，规划专门的 **PCP + DCP** 落地轨道：

### 1. Prefill 侧引入 **PCP（Prefill Context Parallelism）**
- **目标**：将单条超长序列按序列维切分到多个 die 并行计算 Prefill Attention/Indexer（如 `PCP8 × EP8` 或 `PCP4 × TP2 × EP8`），直接打穿 128K Prefill TTFT 瓶颈。
- **已知前置障碍与破障路径**（参考 `PREFILL-LEVERS-ALL-BLOCKED-20261007.md`）：
  - `vllm-ascend` 已实现 `AscendDSAPCPMetadataBuilder`，但 `platform.py:_validate_parallel_config` 强制要求开启 **V2 Model Runner**（`VLLM_USE_V2_MODEL_RUNNER=1`），而当前冻结补丁栈（DSpark、Engram、PD 连接器）建在 V1 Runner 上；
  - **行动项**：同步拉取并评估 **`vllm-ascend:v0.34.0rc1`**（或最新 V2 Runner 分支），核查：① 其在 8K/128K Prefill 快 ~1.58×（4.95K vs 3.1K tok/s）的内核差异；② V2 Runner 下开启 `PCP` 与 Engram / W4A8 / Mooncake PD 连接器的兼容性与移植工作量。

### 2. Decode 侧引入 **DCP（Decode Context Parallelism）**
- **目标**：将同一条长序列的 KV Cache 按序列维分片存储在多个 die 上（每 die 只存 `1/dcp`，单实例有效 KV 容量可扩 **5×–8×**，参考仓 `V41-DCP-PROGRESS` 已验证容量级数跃升），支撑 128K 高并发及 512K–1M 超长序列。
- **已知前置障碍与破障路径**：
  - 当前冻结镜像中 `core/deepseek_v41.py:348`（`validate_cache_runtime`）、`dsa_v41.py:1076`（`supports_dcp=False`）与 `engram_hbm.py:92` 硬锁 `DCP=1`，且上游实验性 DCP8 路径在 `npu_sparse_flash_mla` 算子上存在 **`T >= 560` 输出 NaN/乱码** 缺陷；
  - **行动项**：
    1. 核验新版 CANN / `vllm-ascend:v0.34.0rc1` 是否已修复 `npu_sparse_flash_mla` 长序列 DCP NaN 问题；
    2. 在算子正确性过关后，基于参考仓 `SFA-DCP-PORTING-MANUAL` / `V41-DCP-PROGRESS` 打通单实例 `DCP`（验证精度与 KV 扩容倍率）；
    3. 进一步探索 PD 协同下的 **`P(PCP×EP)` → `D(DP×DCP×EP)`** 跨卡/卡内 SIO 分片映射（P 侧各 PCP rank 仅将对应序列分片通过卡内 SIO 直传给 D 侧对应 DCP rank，实现超长上下文零冗余分片直连）。

---

## 五、P3（工程体系升级）—— 参考 `InferMatrixLab/InferRSI` 构建 910C 推理优化闭环

参考开源项目 **[InferMatrixLab/InferRSI](https://github.com/InferMatrixLab/InferRSI)**（支持 `ascend` 后端的通用推理优化 RSI 引擎），将我们目前的“手工策划 → Codex 执行 → 人工复盘”升级为标准化、可复用的证据驱动自动优化工作台：

| InferRSI 模块 | 对应我们 910C 项目的落地内容 | 解决的实际痛点 |
|---|---|---|
| **`knowledge/`（可复用推理知识与避坑卡片）** | 把本周已证实的硬核结论沉淀为带源码/证据链接的知识卡片：`_pool_kernel` 修复、32 位 KV 块数上限（29,076 块 / 14.65 GiB）、910C SIO/HCCS 实测带宽、多档 target 图与 `draft eager` 边界、MLA `DP×TP×EP8` 显存账、Prefill 算子暴露度、PCP/DCP 依赖门 | 防止 Agent 或新同学重复踩坑（如再误开 draft 图或再把 `allreduce` 求和误判为通信瓶颈） |
| **`harness/`（冻结门禁与证据驱动迭代外环）** | 借鉴 InferRSI 的外环机制（`Profile → 提出改动 → 冻结输入与质量门禁校验 → 相对基线测速 → 最终新进程复验`），把逐页 SHA-256、target `/metrics` 核验、K5 接受率下限、复读率筛查固化为自动门禁 | 避免手工拼脚本出错，保证每一轮并行策略/内核/参数改动可自动判定采纳或回滚 |
| **`benchmark/`（标准化负载任务包）** | 封装 `1024/256`、`4096/256` 与 `8K–128K/1024`（补齐标准 chat 采样集）三套固定语料与指标口径（TTFT / TPOT / ITL / P50 / P99 / 阶段拆解 / 硬件峰值） | 让单卡、双副本、SIO 1P1D、DP-Decode、PCP/DCP 与新版 `v0.34.0rc1` 始终在严格同口径下自动对比 |
| **`apps/`（可视化 Dashboard 与追踪）** | 借鉴/接入 `inferrersi dashboard` 生成基线 vs 候选方案的逐轮性能追踪报告，沉淀历史优化轨迹 | 方便团队评审与周报直出 |

---

## 六、总里程碑检查表

| 里程碑 | 目标周期 | 关键交付物 |
|---|---|---|
| **M1（P0）**：纯 target 多档图验证 + 长文本复读 A/B 对照 | 下周一晚 | 复测对比表（C4/C8 TPOT 降回 20–30 ms）+ 复读成因对照结论 |
| **M2（P0）**：PD 路径 K5 接受率落差修复 | 下周二晚 | 根因报告 + 修复补丁（PD K5 接受率恢复至 ≥ 52% @ 1024） |
| **M3（P1）**：8-Die D 侧 `DP2/DP4/DP8 × EP8` 摸底 | 下周四 | 显存/KV/吞吐实测表，定型 D 侧主力并行方案 |
| **M4（P1）**：卡内 SIO 非对称连接器验收 + 16-Die 压测 | 下周五起 | 独立新证据目录 `RESULT.md`，1024/256 冲击反超 677 tok/s |
| **M5（P2）**：`v0.34.0rc1` / V2 Runner 与 PCP/DCP 可行性破障 | 下周后启动 | PCP（V2 Runner）与 DCP（SMLA 算子状态）实测验证报告与移植路线 |
| **M6（P3）**：参考 InferRSI 搭建 910C 优化工作台原型 | 并行推进 | 910C 知识卡片库 + 自动化冻结门禁 Harness + 标准 Benchmark 任务包 |
