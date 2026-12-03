# A 容量预检与冻结决策（非正式曲线）

2026-12-01 UTC；父会启动的 `A-pilot-01` 为唯一一次 pilot。没有因 C128 超时而重启、修改模型、提高 scheduler 上限，或用 0 tok/s 代替不完整成绩。

| 档 | 判定 | 观测 |
|---|---|---|
| C32 | 完整 pilot | 三十二 worker 全部预热，稳态内窗 120.95 s、64 成功。服务端生成 135.58 tok/s，TTFT P95 6.01 s、请求 P95 61.63 s；完整尝试 128/128 成功。running/waiting 峰 32/0。|
| C128 | **排空失败，非有效成绩** | 稳态共同内窗 443.22 s、256 成功，服务端计数增量 65,536；可诊断的稳态观察 147.86 tok/s，P95 TTFT 174.72 s / 请求 227.69 s。全轮 512 次尝试中 480 成功、32 超时，客户端峰 128 在途而非 128 同时运算；采样峰 running 32、waiting 96；稳态无抢占。|

两档均先串行校准两条，usage 是 2×(1024/256)，生成计数增量均为 512。无 usage fallback。C128 的 514 个 POST（含校准 2 条）在 A 访问日志中均 HTTP 200；32 条失败都曾收到首个非空文本，但无完整 usage / finish。时间轴：停止补发 `701.1008 s`，失败在 `881.1412–881.1433 s`，距停发约 **180.04 s**，而非逐请求 300 s；32 条的客户端错误均为 `TimeoutError: wall-clock deadline exceeded`，同一排空截止。没有将部分生成 token 记为通过。成功请求实际最长 234.74 s，排空预算比排队中的请求生命周期短。阶段结束 A 为原 CID、restart_count=0、OOMKilled=false，/health=200，running/waiting=0/0；采样日志未见引擎错误/Traceback。故不把失败归为图崩溃或 OOM。

已归档 [C128 逐请求记录](A-pilot-01/C128/requests.jsonl)、[校准/截止与计数](A-pilot-01/C128/summary.json)、[HTTP 与引擎日志](A-pilot-01/C128-engine.log.gz)、[结束状态](A-pilot-01/observed-after.json)、[C32 原始汇总](A-pilot-01/C32/summary.json)。请求可按 `prompt_id` 对应固定语料；同一 HTTP 200 并不保证流式响应完整。没有在 A 正式测量期间额外发 replay 请求。事后按 `prompt_id` 核对：失败的 32 条正是 ID 480–511；相同配置、同样 C128 的三次正式重复均自然重放这 32 条，96/96 响应为 HTTP 200、finish=length、usage=1024/256，三次实际排空分别需 215.15、220.89、217.08 s，均超过原 180 s。见[正式 C128 原始记录](A-measure-01/C128/requests.jsonl)及[三次汇总](A-measure-01/C128/summary.json)。

## 正式配置

- 固定原 TP8/EP8、SPEC0/PREFIX0、`max_num_seqs=32`、bat8192、原权重、原 CID。C128 已直接观察到 96 等待；在同一配置测 C256 的目的是量出排队代价，不是声称 256 并行 decode。无需改变引擎容量以修复客户端截止。
- 原 FULL_DECODE_ONLY 只捕获 size=1，部署验收已记录实机 `Replaying aclgraph`。同一镜像内[实际 Ascend runner 与 dispatcher](graph-dispatch-source.txt)按传入的 padded token 数选择图：超过最大捕获尺寸返回 `CUDAGraphMode.NONE`。因此多 token 批次不走该整图，不能宣称 C32/C128 的每个请求均使用 graph 或均使用 eager；排空降为单条时可能再次用图。日志没有每次调度的 graph 占比。
- 正式 `bash run_colocated_stage.sh A measure A-measure-01` 用[一次性派生驱动](run_measure.py)，固定 `--seconds 60 --round-timeout 3600 --request-timeout 1200 --drain-timeout 1200`，九档使用同一参数。相较原脚本只延长客户端有界时间，不改变窗口、每档三次、2C、校准、语料/usage/文本/finish oracle、流量策略或服务算子。已有 32-slot 实测，256 在途可形成八波，原 180 s 排空不适合本机。B 若做同协议比较亦须使用这组预算。两步 stage 为不同输出目录，原 pilot 未重跑覆盖。
