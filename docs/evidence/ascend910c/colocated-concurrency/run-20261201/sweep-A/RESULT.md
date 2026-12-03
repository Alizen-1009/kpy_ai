# 910C 单实例 A：九档正式基线完成，服务留就绪

**本配置的整机输出吞吐从 C32 起趋平。** C32 为 **143.65 tok/s**，C64 的 **147.39 tok/s** 是九档中最高的三次中位数，仅高 2.6%，但 TTFT P95 从 **5.89 s** 升至 **59.97 s**、请求 P95 从 **57.72 s** 升至 **112.85 s**。C256 不再增加吞吐，TTFT P95 达 **396.80 s**。没有业务 SLA，不据此指定生产并发。

2026-12-01 **02:55:07–06:33:11 UTC**，单实例 TP8/EP8/DP1，物理卡 4–7 / die 8–15，端口 18561。保持原 A 配置和 PID，未启动 B。[开始](ready.json) / [结束](end.json)：同一完整 CID `ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3`、restart_count=0、OOMKilled=false、`/health` 200、`colocated-a`、running/waiting=0/0。[九档退出码](A-measure-01/status.txt) 与[驱动结束码](exit.json)全为 0。A 可交接，不要重跑此目录。

| 全局在途 C | 稳态 target tok/s | TTFT P95 (s) | 请求 P95 (s) | running / waiting 采样峰 |
|---:|---:|---:|---:|---:|
| 1 | 30.12 | 0.35 | 8.52 | 1 / 0 |
| 2 | 11.80 | 0.72 | 44.11 | 2 / 0 |
| 4 | 17.52 | 1.30 | 58.59 | 4 / 0 |
| 8 | 38.82 | 2.19 | 52.85 | 8 / 0 |
| 16 | 77.24 | 3.78 | 53.34 | 16 / 0 |
| 32 | 143.65 | 5.89 | 57.72 | 32 / 0 |
| 64 | 147.39 | 59.97 | 112.85 | 32 / 32 |
| 128 | 146.92 | 171.83 | 224.08 | 32 / 96 |
| 256 | 146.65 | 396.80 | 449.61 | 32 / 224 |

- 每档独立重复 3 次；每次先达到 C 在途且各 worker 完成预热，随后共同稳态内窗 ≥60 s、成功数 ≥2C，最后排空。27 次实际内窗 **60.002–898.187 s**。稳态成功 **3,081**，全轮（含预热、排空，不含校准）**6,147/6,147** 成功，零失败、零超时；另有九档共 18 条串行校准。每条使用相同固定语料，HTTP 200，客户端检验非空文本、finish=length、DONE、usage=1024 输入 / 256 输出。开始至结束的服务端生成计数从 158,450 到 1,736,690，增量 **1,578,240 = (6,147 + 18) × 256**。稳态主指标采用计数器，没有 completed-usage fallback；稳态内窗完成数与跨界的生成 token 不是同一口径。
- [完整表](TABLE.md)：每物理卡 tok/s、req/s、全轮含排空 tok/s、TTFT / 端到端 P50/P95、每档成功数。[逐次指标](rounds.csv)保留 27 轮，以及预热/排空、平均输出间隔代理、KV、抢占、生成器 CPU/连接/调度延迟。P95 数值为各轮 P95 的中位数，不是跨轮混合 P95。C256 三轮稳态各 512 成功，吞吐 146.65、147.09、145.93 tok/s。
- 固定 `max_num_seqs=32`、bat8192、SPEC0、PREFIX0、发布混合 W4A8；未中途调度换参或重启。引擎只捕获 batch1 的 FULL decode 图，实机日志有 replay；[镜像源码](graph-dispatch-source.txt)表明超捕获尺寸的执行步返回 NONE，不走整图，不能说 32 条序列同时 graph replay。C2 低于 C1 是实测结果，恰好跨过该图尺寸，但未做独立图消融，不把降幅全部归因于图。32 以上的**客户端在途**增加主要变成排队，不是运算中的序列数。[部署、权重/补丁指纹和有效配置](../deployment-A/RESULT.md)。
- [预检诊断](PILOT.md)：C32 pilot 完整；**C128 pilot 不完整**，32 条因原客户端 180 s 排空截止失败，原始证据保留。正式 C128 仍使用同一引擎；相同失败 prompt ID 在三次正式轮均成功，排空分别需 215–221 s。正式九档仅放宽有界时间（请求/排空 1200 s、每轮 3600 s），保持 60 s/2C 与内容/usage oracle，无失败重试拼接。B 应复用相同[脚本参数](driver-config.json)。
- 资源：正式 779 个 host 快照，A die 观测峰值 **59,670/65,536 MB**（npu-smi 单位），host MemAvailable 采样最低 **698.76 GiB**；容器截至结束 memory cgroup 累计峰值 586.20 GiB（含启动，非正式阶段独占），failcnt=0。各轮稳态 KV gauge 最高 12.54%，抢占增量全为 0。发生器稳态累计 CPU/墙钟每轮不超过 0.011 核，socket 峰 257（含一次 metrics），watchdog 最大采样延迟 24.5 ms；未见客户端 CPU 饱和证据。[逐档资源](resources.csv)、[正式原始 host 采样](A-measure-01/host-samples.log.gz)。

## 复核与原始数据

- [正式原件](A-measure-01/) 与 [pilot（包括失败）](A-pilot-01/) 均保留各档 `config.json`、`summary.json`、`requests.jsonl`、`metrics.jsonl.gz`、客户端状态、HTTP/引擎日志与 host 采样；metrics 和大日志用 gzip 无损压缩。不另存每条完整生成文本；成功 oracle 来自流式客户端。正式各档 engine 日志中的 HTTP 200 POST 数均与客户端含校准的尝试数吻合。
- [一次性远端驱动](run_measure.py) 派生并执行 [`run_colocated_stage.sh A measure A-measure-01`](run_colocated_stage.sh)；远端原件为 `910c:/root/syf/data_yf/colocated-load-20261201-0xYLK5/formal-driver-01/A-measure-01/`。原件与本地已回收，无需再次向模型发请求。
- 本地复核：`python3 collect_rounds.py && python3 resource_summary.py`；`shasum -a 256 -c SHA256SUMS`。此处只有 A 实测，不能据此填 B 或 B/A。
