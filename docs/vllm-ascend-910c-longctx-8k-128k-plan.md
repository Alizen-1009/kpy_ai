# 910C 长上下文（8K – 128K / 输出 1024）基准测试计划

> **对标参考**：用户提供的 `vllm-ascend:v0.34.0rc1` 7 档长上下文测试表（输入 ~8.4K / ~16.7K / ~31.8K / ~63.5K / ~127K，输出 1024，并发 C1 / C4 / C8，每档 `10×C` 正式请求 + 2 warmup）。
> **目标设备与软件栈**：单机 Ascend 910C（8 张物理卡 = 16 die，64 GB HBM/die），冻结基础镜像 `sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef` + `DeepSeek-V4.1-Flash-w4a8-Ascend` + 已验证补丁集（`compressor_triton.fix.patch`；PD 形态叠加 `reference-prompt-tail.patch`、Engram 边界历史还原与 `register-before-enqueue.patch`）。
> **证据输出目录（独立新目录，不改旧档）**：`docs/evidence/ascend910c/colocated-concurrency/run-20261206-longctx-8k-128k/`

---

## 一、对标测试矩阵（1:1 复刻参考表全部 7 档）

| 档位 ID | 项目名 | 并发数 C | 正式请求数 (+warmup) | 目标输入长度 (tok) | 输出长度 (tok) | 参考值：输出吞吐 / 总吞吐 | 参考值：TTFT / TPOT / ITL | 参考值：平均延迟 / P50 / P99 |
|---|---|---:|---|---:|---:|---|---|---|
| **LC-1** | 并发1 (短) | 1 | 10 (+2 warmup) | `≈8410` (~8K) | 1024 | 60.98 / 561.83 tok/s | 1399.00 / 15.05 / 48.88 ms | 16.79 / 16.46 / 20.95 s |
| **LC-2** | 并发4 (短) | 4 | 40 (+2 warmup) | `≈8409` (~8K) | 1024 | 186.63 / 1719.25 tok/s | 1791.72 / 19.07 / 62.05 ms | 21.30 / 20.76 / 31.82 s |
| **LC-3** | 并发8 (短) | 8 | 80 (+2 warmup) | `≈8400` (~8K) | 1024 | 276.91 / 2548.33 tok/s | 1950.01 / 25.99 / 82.29 ms | 28.54 / 28.10 / 40.66 s |
| **LC-4** | 并发8 (长) | 8 | 80 (+2 warmup) | `≈16734` (~16K) | 1024 | 213.52 / 3702.64 tok/s | 3847.30 / 32.67 / 106.31 ms | 37.27 / 36.91 / 57.43 s |
| **LC-5** | 并发4 (超长) | 4 | 40 (+2 warmup) | `≈31805` (~32K) | 1024 | 126.34 / 4050.30 tok/s | 4656.77 / 26.43 / 83.16 ms | 31.70 / 30.83 / 45.17 s |
| **LC-6** | 并发4 (极长) | 4 | 40 (+2 warmup) | `≈63517` (~64K) | 1024 | 82.83 / 5220.47 tok/s | 10477.46 / 37.45 / 120.90 ms | 48.79 / 48.61 / 73.37 s |
| **LC-7** | 并发4 (超大) | 4 | 40 (+2 warmup) | `≈126950` (~128K) | 1024 | 44.20 / 5523.24 tok/s | 25653.95 / 64.32 / 216.23 ms | 91.46 / 91.69 / 146.31 s |

> **口径核对说明（已从参考表反算验证精确闭合）**：
> - `测试总时长`：仅统计正式 `N` 条请求（不含 2 条 warmup）的墙钟时长（首条正式请求发出至最后一条正式请求完成）。
> - `输出吞吐` = `sum(completion_tokens) / 测试总时长`（同时核对引擎 `/metrics` 的 `generation_tokens_total` 增量，严禁把草稿 token 计入输出吞吐）。
> - `总吞吐` = `sum(prompt_tokens + completion_tokens) / 测试总时长`。
> - `平均延迟` / `P50` / `P99`：正式 `N` 条请求的端到端延迟均值、50% 与 99% 分位数（秒）。
> - `TTFT`：正式请求首 token 到达时间均值（ms），同时附报 P50/P95。
> - `TPOT`：单请求 `(latency - TTFT) / (completion_tokens - 1)` 的均值（ms），与参考表精确吻合（如 LC-1：`(16790 - 1399) / 1023 = 15.05 ms`）。
> - `ITL`：流式 SSE 相邻非空 chunk 间隔均值（ms）。开启 K5 投机解码时，每步批量吐出多个已接受 token，故 `ITL ≈ avg_accept_len × TPOT`（参考表中比值恒为 `3.15–3.36`）；**必须同时汇报真实 `ITL`、`TPOT` 与 `/metrics` 算出的 K5 接受率/平均接受长度**。

---

## 二、分阶段部署轨道（按优先级顺序推进）

按参考表耗时估算，跑完一套完整 7 档（含每档 2 条 warmup）约需 **50–65 分钟**。建议按以下 3 个轨道依次推进，每完成一个轨道即独立落盘汇总并校验空闲：

### 轨道 A（必跑 · 核心 1:1 对标）：单实例 8 die（4 物理卡）混部 `TP8×EP8 + K5`
- **目的**：与参考表（8 die / 4 卡 `vllm-ascend:v0.34.0rc1`）做最直接的同硬件规模、同 7 档输入长度 1:1 对比；同时摸清当前修复镜像在 **128K 超长上下文** 下的真实 HBM/KV 占用、TTFT、TPOT 与稳定性。
- **配置**：
  - 设备：8 die（优先使用空闲 NPU 0–3 即 die `0–7`，或按现场空闲分配，不破坏原容器 A）；
  - 并行与解码：`TP=8, EP=8, DP=1`，`SPEC=1`（DSpark K5，`draft eager`），target decode 图沿用已验证单槽 `FULL_DECODE_ONLY([1])`（**禁止开启 draft 图**，避开既有 `GRAPH-ON-INCIDENT` 塌方）；
  - 关键长度与预算：`MAX_LEN=131072`，`MAX_SEQS=32`，`BAT_TOKENS=8192`，`PREFIX=0`（显式关闭前缀缓存），`GPU_UTIL=0.85`（如预检显示 128K C4 激活显存紧绷，可在冻结前调整并记录最终固定值；7 档全程冻结同一配置）。
- **预计耗时**：启动 + 128K smoke + 7 档正式测试 ≈ **1.2 小时**。

### 轨道 B（必跑 · 卡内 SIO PD 分离验证）：16 die（8 物理卡）1P1D 卡内 SIO 交错 `t7` + K5
- **目的**：在 8K–128K 超长 Prefill 场景下检验 **1P1D 卡内 SIO 交错（偶 die P `0,2,4,6,8,10,12,14` → 奇 die D `1,3,5,7,9,11,13,15`）** 相比混部的优势：
  - 128K 场景下，混部里任意一条新请求的 25s Prefill 会持续打断同实例其他 3 条请求的 Decode，导致 TPOT 飙升至 64 ms；
  - 1P1D 将 128K Prefill 与 Decode 物理隔离，同时通过卡内 SIO（8 对并发 905–919 GB/s）传输 128K KV（每 rank ~540 MiB，8 rank 约 ~4.3 GiB，理论传输 ~5 ms），重点量化 **TPOT/ITL 降幅、吞吐增益以及 128K 整块 KV 传输真实耗时与带宽**。
- **前置准入门禁（必须先过再跑 7 档）**：
  1. 在 P/D 均设为 `MAX_LEN=131072`、`BAT_TOKENS=8192`、`PREFIX=0`、P=`SPEC0`、D=`K5` 下启动；
  2. 执行 1 条短例 + 1 条 8K + **1 条 128K（~126,950 tok）** 逐页 SHA-256 验收，确认 8-rank 四类缓存 100% 匹配、P/D 实算 `N-1 / 1` 边界无误、128K 传输缓冲无截断/报错；
  3. 验收通过后**关闭逐页 SHA 调试哈希**，跑全 7 档正式测试。
- **预计耗时**：启动 + 验收 + 7 档 ≈ **1.2 小时**。

### 轨道 C（推荐 · 同 8 卡公平对照）：16 die（8 物理卡）双副本混部 `2 × (TP8×EP8 + K5)`
- **目的**：给轨道 B（16 die 1P1D）提供严格的**同 8 卡硬件预算混部对照**（与此前 `PD-11` 同思路），在 8K–128K 全部 7 档上直接对比 `1P1D SIO` vs `双副本混部` 的输出吞吐、TTFT、TPOT/ITL 与延迟 P50/P99。
- **预计耗时**：启动 + 7 档 ≈ **0.8–1.0 小时**。

> **注**：若轨道 A 在 LC-7（128K C4）出现显存或框架限制，必须立即记录原始报错、日志与实际可跑通的最大长度/并发，再决定是否调整 `BAT_TOKENS`（如 `4096`）重试，严禁静默降长或跳过。

---

## 三、关键技术风险预检与防失真要求

### 1. 长语料构造（严禁重复句灌水！）
- **严禁**通过重复同一段文本拼出 8K–128K prompt（高重复文本会让 K5 投机接受率飙升到 85%–95%，导致输出吞吐和 ITL 严重虚高，失去对标意义）。
- **必须**从多样化真实语料 / 现有语料库拼接构造非重复长文档（并在每条请求前加唯一编号前缀保证 `PREFIX=0` 下无隐式缓存复用），使用模型真实 tokenizer 精确裁剪到以下目标 token 区间：
  - `8K` 集：`8405 ± 30` tokens（80 条独立样本 + 2 warmup）
  - `16K` 集：`16734 ± 50` tokens（80 条 + 2 warmup）
  - `32K` 集：`31805 ± 80` tokens（40 条 + 2 warmup）
  - `64K` 集：`63517 ± 100` tokens（40 条 + 2 warmup）
  - `128K` 集：`126950 ± 150` tokens（40 条 + 2 warmup；确保 `prompt_tokens + 1024 <= 130000 < 131072`）
- 语料清单与实际 tokenizer 长度统计归档到 `run-20261206-longctx-8k-128k/corpus/manifest.json`，确保轨道 A / B / C **复用完全同一份长语料**。
- 所有请求显式设置：`max_tokens=1024`, `min_tokens=1024`（或 `ignore_eos=true`）, `stream=true`, `stream_options={"include_usage": true}`, `temperature=0.0`（或明确记录采样参数），逐条校验返回 `completion_tokens == 1024` 且文本通顺无乱码/空串。

### 2. 128K 显存与 32 位 KV 块数上限核查
- `DeepSeek-V4.1-Flash` 每 token 全局 KV 仅约 **4,421 B/token/rank**：
  - 4 × 128K = 512K tokens 仅占约 **2.26 GiB** KV/rank；
  - 8 × 16K = 128K tokens 仅占约 **0.57 GiB** KV/rank；
  - 在 `GPU_UTIL=0.85`（约 6–8 GiB 可用 KV，~1.3M–1.8M tokens）下 KV 容量非常充裕。
- **32 位页偏移上限提醒**：冻结栈 slot3 stride = `147,712 B`，块数上限 `29,076` 块（`KV_CACHE_MEMORY_BYTES <= 15,728,022,528 B ≈ 14.65 GiB`）。若调高 `GPU_UTIL` 导致分配 KV 超过 `14.65 GiB`，必须显式加 `--kv-cache-memory-bytes 15728022528` 限位，并在启动日志中记录实际 `GPU KV cache size`。
- **128K Prefill 激活峰值**：在轨道 A 启动后，先跑 1 条 128K + 4 并发 128K 短生成（`max_tokens=32`）探针，采样 `npu-smi` 每 die HBM 峰值与 Host `MemAvailable`，确认无 OOM / 抢占后再进入 7 档正式压测。

### 3. 压测执行与超时参数
- 严格遵循每档执行顺序：**2 条同长度 warmup（不计入统计）→ 排空确认 `running=0, waiting=0` → 并发 `C` 跑满 `10×C` 条正式请求 → 排空确认空闲**。
- 客户端超时：`--request-timeout 1800`（单条 128K 请求允许最慢 30 分钟，避免慢尾误判超时）；档位总超时 `3600`。
- 全程采集：
  1. 客户端逐请求 JSONL（`prompt_tokens`、`completion_tokens`、`ttft_ms`、`tpot_ms`、`itl_ms`、`latency_s`、`chunk_count`、`finish_reason`、文本首尾校验）；
  2. 服务端 `/metrics` 起止快照（`generation_tokens_total`、`prompt_tokens_total`、`num_preemptions_total`、`draft_accepted / proposed / rounds`）及运行中 1–2s 轮询（`running/waiting`、`kv_cache_usage_perc`）；
  3. 轨道 B 额外记录 P/D 分段耗时（P 排队、P prefill、KV 传输 wire bytes / 耗时 / 有效 GB/s、D 排队、D decode）；
  4. 硬件采样：每 die HBM 峰值（MiB）与 Host `MemAvailable` 最低值（GiB）。

---

## 四、产出物与汇总表格式要求

所有产物写入 `docs/evidence/ascend910c/colocated-concurrency/run-20261206-longctx-8k-128k/`，最终生成 `RESULT.md`、`summary.csv` 与各轨道子目录：
1. **对齐参考表的 7 列横向对比表**（分别列出轨道 A、轨道 B、轨道 C 以及参考图数值，逐项含：并发数、总请求数、输入长度、输出长度、成功/失败、测试总时长、平均延迟、TTFT、TPOT、ITL、输出吞吐、总吞吐、延迟 P50/P99）；
2. **附表：引擎实测校验与资源表**（target `/metrics` 核对吞吐、K5 接受率/平均接受长度、抢占次数、KV 峰值%、单 die HBM 峰值、Host RAM 最低值；轨道 B 附 8K–128K 真实 KV 传输字节与有效带宽）；
3. **910C 现场恢复收据**：全部测试结束后恢复原容器 A `ee58d19f7c16` 到 NPU 4–7，并通过 `/health`、两条 1024/256 校准及空闲核验，写入 `original-restored/complete.json`。

---

## 五、现场安全与执行纪律
1. 动工前预检：`/root/syf/data_yf` RW 挂载与 UUID `3200034b-d91e-41a7-955c-a8382e4dd1b8`、磁盘余量、`npu-smi info`、Host RAM；
2. 轨道 A 可优先在空闲的 NPU 0–3（die 0–7）运行，不动原容器 A；进入轨道 B / C（需要全 16 die）前确认原 A 空闲后停止容器（**保留容器，严禁删除**），全部跑完后原样恢复并校验；
3. 容器沿用非 privileged、`--security-opt no-new-privileges`、`--ipc private`、显式设备白名单、独立编译缓存目录；严禁改动历史归档目录。
