# 混部闭环压测客户端

`colocated_load.py` 只在运行它的机器上直连 loopback HTTP；不 SSH、起服、重启或修改引擎。需要 Python 3.9+（Linux/macOS 标准库）。先确认服务是本次实验专用、无其他流量、模型已就绪，前缀缓存及 SPEC 配置符合[实验计划](../../docs/vllm-ascend-910c-colocated-concurrency-plan.md)。`/metrics` 来自每个独立实例，不是共享代理。

### 调用（从仓库根目录）

```bash
client=scripts/vllm_ascend_repro/colocated_load.py
# 替换示例端口和 served-model 名；--out 必须是尚不存在的目录。
python3 "$client" --mode check --endpoint http://127.0.0.1:8000 model-a \
  --endpoint http://127.0.0.1:8001 model-b --out artifacts/B/check-01

# A，短容量预检，仅一次；不得混入正式曲线。
python3 "$client" --mode pilot --endpoint http://127.0.0.1:8000 model-a \
  -c 32 --seconds 10 --out artifacts/A/pilot-C32-01

# B，单档正式运行，默认三次重复；A 则只传第一个 --endpoint。
python3 "$client" --endpoint http://127.0.0.1:8000 model-a \
  --endpoint http://127.0.0.1:8001 model-b -c 32 --out artifacts/B/C32-01
```

全曲线按 `1 2 4 8 16 32 64 128 256` 逐档换 `-c` 和目录；失败时先查原始记录，不自动重试。B 的 worker `w` 在整个重复内只用端点 `w % 2`，每次请求结束才补下一个。**正式 C=1 只压第一个端点**。每次调用都先校准：全局 C=1，按顺序给每个端点发两条请求，校验逐端点 generation 增量等于实际 usage 之和。

默认读取 `docs/evidence/ascend910c/colocated-concurrency/corpus/prompts.jsonl.gz`，不重新分词；可用 `--corpus` 指定已拷贝的同一语料。若同目录有 `manifest.json`，会比对解压后 SHA-256 和样本数。每次重复从头顺序循环取样。请求为 `/v1/completions`，1024 个 token ID，`add_special_tokens=false`，流式并请求最终 usage，`temperature=0`、`ignore_eos=true`、`min_tokens=max_tokens=256`。要求非空文本、`finish_reason=length`、`[DONE]` 以及精确 1024/256 usage；并非质量评测。

### 时窗与停止

- 开始/排空后要求连续两次 running、waiting 为零且输出计数不变。排空校准及无请求错误的完整轮次还要等计数追平 usage（默认最多 `--settle-timeout 30` 秒，末次抓取可能另耗一次 metrics 超时）。缺少 running/waiting 或无法抓取 metrics 不能证明空闲，停止。请勿在共享生产端口上使用。
- 每次重复都先拉起 C 个串行 worker；达到 C 在途、每个 worker 至少成功一次且 `--warmup 10` 秒后，**不排空**，保持负载抓取起点。到达 `--seconds 60` 且在共同内窗中成功结束至少 2C 条请求后抓终点；直到最后一个终点抓取返回才停补发。`--mode measure` 不接受少于 60 秒。指标发布可能有服务器侧延迟，边界不是逐 token 时间戳。
- 两端点的边界抓取并行，各保留单调时钟起止。共同边界估计取这一批最早开始/最晚结束的中点；`common_inner_s` 从最后一个起点抓取结束到第一个终点抓取开始，保守校验足够时长/完成数。`steady.tok_s` 是两个 generation counter 增量之和除以共同中点间隔，不是两端独立速率之和。`steady.completed` 只按**结束时间**落在共同中点间隔的成功 usage 统计，是不同口径。
- 缺 generation counter 时默认失败；仅在接受替代口径时加 `--allow-usage-fallback`。任一端缺失则整机 `source=completed_usage_fallback`，只用完成落窗的 usage，不混加 counter 和 usage。它受窗口边界影响，不是服务端实际生成增量，不与 `source=generation_counter` 一起排名。计数与 usage 不符、计数回退/时序变更、metrics 超时不允许降级。
- `--round-timeout 900` 限制每次重复从预热开始到停止补发；`--request-timeout 300` 是逐条墙钟限制，`--drain-timeout 180` 是停止补发后剩余请求的最长宽限。一个共享 watchdog 中断到期的 socket（约 50 ms 检查一次）；持续心跳不能延长截止时间。首个请求失败/异常也停止补发，等待所有在途请求返回并记录，随后检查服务端空闲；不启动后续重复、不输出正式中位数。
- `drained_all`：该次重复**包括预热和排空**，分子只计通过验证的输出，分母从第一条请求发起到最后一条尝试结束（包括错误、超时）。`drained_admitted_after_start` 单列测量开始中点后发起的所有请求直到其排空；预热跨界请求仍在原始记录及 `drained_all` 中。P50/P95 使用 nearest rank。TTFT 是第一个非空文本 chunk 延迟；`mean_output_interval_proxy_s=(elapsed−TTFT)/255` 是请求平均代理量（含尾部协议开销），不是实测逐 token ITL。

### 返回码与产物

| 返回码 | 意义 |
|---|---|
| 0 | 选定模式完成。看 `mode`、`source`；短 pilot 或 fallback 不等同于正式 counter 结果。 |
| 1 | 校准、容量、请求、时窗或 metrics 检查失败；保留不完整轮次。 |
| 2 | CLI、语料或创建输出目录错误（包括目录已存在）。 |

`--out/` 下：

- `config.json`：端点/模型、C、时限、客户端与语料 hash、UTC 开始时间。
- `requests.jsonl`：每次尝试一行，含校准/重复、请求序号/worker/端点/prompt ID、相对起止秒、TTFT、elapsed、usage、HTTP 状态和错误；失败也写。
- `metrics.jsonl`：边界和定期样本（默认 `--metrics-period 2 --metrics-timeout 5`）；每端点的抓取时段、label series、generation、running/waiting、可用的 KV/preemption/success 指标，抓取错误；客户端累计进程 CPU 秒、同时活跃/峰值连接和 watchdog 最大调度滞后。未导出的可选 gauge 不作零值。
- `summary.json`：完成状态/错误、C=1 核对、每次每端点与整机的 counts、成功率、超时、latency、drained/steady（不混算），每引擎稳态首尾/增量、采样峰值、有效重复的中位数。仅三次正式重复全部成功才有正式中位数；pilot 的 `median` 只有一个样本。

C=256 时有 256 个阻塞式工作线程、至多两个独立 metrics 抓取线程及一个 watchdog；每次请求独立直连，不走代理、不重定向、不重试。每个连接保留两个指向同一 socket 的 fd 用于到期中断；先检查 `ulimit -n`（建议至少 1024），并检查主机线程/临时端口及 CPU 余量。若 CPU 高、调度滞后或抓取跨度大，先排除客户端瓶颈。本客户端不采集设备 HBM、引擎进程的 host RAM、编译图或日志；需由独立观测记录关联到同一运行。

```bash
python3 -m unittest discover -s scripts/vllm_ascend_repro -p test_colocated_load.py -v
```

独立测试使用临时语料、loopback mock chunked SSE 和 Prometheus 文本，缩短时间仅用于验证协议/错误路径。**不是 910C 设备性能或模型可用性证据。**
