# 910C 单实例 DSpark K5 三点对照

**单槽 target 图、显式 draft eager 的 K5 完成 C1、C32、C64 各三轮。C1 取得本次完整配对，吞吐从 30.17 升到 79.09 target tok/s（+162.17%）。C32 和 C64 的 K5 分别为 324.97 与 321.34 target tok/s。两次新 SPEC0 部署均在 C32 预热报设备故障，C32/C64 缺本次有效 SPEC0 分母。** 原双图 K5 在 smoke 发生接受率塌陷与空文本，正式 K5 结果来自单槽、draft eager 配置。

单实例使用物理卡 4–7 / die 8–15、TP8/EP8/DP1。两侧固定镜像、混合 W4A8 发布权重、1024/256 语料、PREFIX=0、max_num_seqs=32、max_model_len=8192 和 max_num_batched_tokens=8192。逻辑图覆盖同为一个请求槽，SPEC0 用 1 个 token 位置，K5 用 6 个。K5 挂载历史三份 speculative 文件及诊断修复。 [协议与部署](PROTOCOL.md) · [逐项配置与载荷差异](paired-config-diff.json) · [SPEC0 capture](spec0-narrow/capture-lines.txt) · [K5 capture](k5-eager-quiet-narrow/capture-lines.txt)

## 本次正式测量

| C | 配置 | Target tok/s | TTFT P95 (s) | 请求 P95 (s) | Running / waiting 峰 | KV 峰 | Draft 接受率 | 平均接受长度 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | SPEC0，单槽图 | 30.17 | 0.35 | 8.51 | 1 / 0 | 0.20% | — | — |
| 1 | K5，单槽 target 图、draft eager | 79.09 | 0.41 | 4.26 | 1 / 0 | 0.92% | 53.04% | 3.652 |
| 32 | SPEC0，单槽图 | 预热设备故障 | — | — | — | — | — | — |
| 32 | K5，单槽 target 图、draft eager | 324.97 | 2.24 | 30.89 | 32 / 0 | 12.80% | 54.86% | 3.743 |
| 64 | SPEC0，单槽图 | 未运行 | — | — | — | — | — | — |
| 64 | K5，单槽 target 图、draft eager | 321.34 | 28.77 | 57.86 | 32 / 32 | 13.60% | 54.76% | 3.738 |

吞吐及 P95 为各轮中位数，队列和 KV 为各轮稳态采样最大值。K5 九个有效内窗为 60.009–108.088 s，各轮同时满足内窗 ≥60 s、成功数 ≥2C。K5 九轮及正式校准 1,239/1,239 成功，七档 smoke 和对应校准 526/526 成功。合计 1,765 条请求全通过文本、DONE、finish=length 和 1024/256 usage 校验。服务端输出计数增量 451,840、输入计数增量 1,807,360，与 usage 相符。SPEC0 单槽 C1 三轮含校准 29/29 成功，三轮各有 7 个内窗成功。 [逐轮数据](rounds.csv) · [K5 正式原件](k5-eager-quiet-narrow/measure/) · [SPEC0 正式原件](spec0-narrow/measure/) · [K5 smoke](k5-eager-quiet-narrow/pilot/)

| K5 C | 稳态 target token Δ | Draft proposed Δ | Draft accepted Δ | Draft rounds Δ | 每轮接受草稿 | 计一个 target token 的接受长度 |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 14,356 | 19,735 | 10,467 | 3,947 | 2.652 | 3.652 |
| 32 | 58,475 | 78,365 | 42,993 | 15,673 | 2.743 | 3.743 |
| 64 | 100,138 | 134,405 | 73,604 | 26,881 | 2.738 | 3.738 |

每档按同一稳态边界的三轮增量相加。每轮实际提议 **5.000** 个草稿 token。吞吐只使用 target 输出计数，草稿计数用于 accepted/proposed 及 1+accepted/rounds。接收输出因剪裁和窗口边界与接受长度推算量略有差异。 [固定镜像计数源码](runtime-metrics-source.txt) · [测量客户端差异](client-counters.patch)

## 各档收益

- **C1 本次配对有正收益。** 吞吐 +162.17%，请求 P95 从 8.51 降到 4.26 s，TTFT P95 从 0.35 升到 0.41 s。两侧都实际回放单槽 target 图。K5 每次验证平均接受 2.65 个草稿 token，减少完成同样输出长度所需的验证轮数。
- **C32 相对历史 A 为正。** 旧 A 三轮中位 143.65 tok/s、TTFT P95 5.89 s、请求 P95 57.72 s。K5 为 324.97 tok/s（跨运行参考 +126.31%），两项延迟为 2.24 和 30.89 s。两次新 SPEC0 都未通过预热，本次配对增益未知。
- **C64 相对历史 A 为正。** 旧 A 三轮中位 147.39 tok/s、TTFT P95 59.97 s、请求 P95 112.85 s。K5 为 321.34 tok/s（跨运行参考 +118.02%），两项延迟为 28.77 和 57.86 s。新 SPEC0 C64 无结果。K5 在 C32 到 C64 吞吐基本持平，额外在途量进入等待队列，TTFT P95 从 2.24 上升到 28.77 s。
- C32/C64 的 K5 接受长度稳定在约 3.74，且稳态子段未观察到 target FULL replay。持续接受草稿解释了同一验证轮提交多个输出 token 的机制，收益未分解到各算子时延。 [历史 A 正式表与口径](../run-20261201/sweep-A/RESULT.md) · [历史 A 逐轮数据](../run-20261201/sweep-A/rounds.csv)

## 图执行与资源

| C | 配置 | Target FULL replay / NONE | Draft 图 | HBM 采样峰 (MB/die) | Host MemAvailable 采样最低 (GiB) |
|---:|---|---:|---|---:|---:|
| 1 | SPEC0 | 5,131 / 19 | — | 54,562 | 705.10 |
| 1 | K5 | 3,669 / 52 | 显式 eager | 59,774 | 702.45 |
| 32 | K5 | 0 / 480 | 显式 eager | 59,775 | 701.67 |
| 64 | K5 | 0 / 824 | 显式 eager | 59,775 | 701.41 |

Replay/NONE 来自每轮窗内 rank 0 首末日志之间的子段，逐轮边界保存在 paired-observations.json。高并发 target NONE 符合单槽 FULL_DECODE_ONLY 覆盖。K5 因显式 draft eager 只捕获 target 图。K5 报告可用 KV 5.97 GiB / 124,350 tokens，单槽 SPEC0 为 8.01 GiB / 182,103 tokens。KV 百分比各用本臂容量。有效正式窗的抢占增量均为零。HBM 和 Host RAM 数据覆盖预热、正式及排空。 [K5 完整运行日志](k5-eager-quiet-narrow/engine.log.gz) · [单槽 SPEC0 完整运行日志](spec0-narrow/engine.log.gz)

## 故障与边界

1. **双图 K5。** C16 smoke 接受率 52.73%，C32 全稳态平均 1.72%，最低日志段接近 0%。期间 target/draft 仍回放 192-token FULL 桶且实际提议 5 个草稿/轮。排空后，C64 首条串行校准没有可见文本，尽管 HTTP 200、usage=1024/256、target 计数 +256。接受计数 +0，本档未发 64 路。双图正式阶段未开始。附加 token ID 探针因语料字段名错误在发请求前退出，空文本的底层 token ID 未取得。现象与旧 910B 一次记载的 P0-C 相符，具体算子和最小触发并发仍未知。 [故障时间线与原始证据](GRAPH-ON-INCIDENT.md)
2. **SPEC0 C32。** 扩图与单槽两次独立部署都通过 C1、通过 C32 的 2 条校准，在 C32 首轮预热报 507035/MTE 0x800000。均由 TP4/EP4 指向 _cache_update_kernel，内核两次都记录设备 4 上同一未映射 VA 0x12d3b3e00000，对应物理卡 6 / die 12。两种图覆盖和 DSA 文件配置均观察到同一故障。报错处为设备同步点，根因未定位。两次均无稳态，监控终止客户端，未落盘的预热请求缺完成记录。两容器无 OOM，清场后 NPU 健康。 [扩图 SPEC0](EXPANDED-SPEC0-INCIDENT.md) · [单槽 SPEC0 引擎日志](spec0-narrow/measure/C32-engine.log.gz) · [设备内核日志](spec0-narrow/fault-kernel-journal.txt) · [CANN 日志](spec0-narrow/fault-cann-logs.tar.gz)

## 结束状态

2026-12-02 10:44:54 CST，原 A 容器以同一完整 CID ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3 恢复。新 PID 703937，回环端口 18561，模型 colocated-a。/health 通过，两条 1024/256 流式校准通过，generation 增量 +512。随后两次空闲读数均为 running/waiting=0/0。仅 A 运行，实验容器全部退出，18563、28563、28564 无监听。物理卡 0–3 无进程，8 张物理卡均报告 OK。Host MemAvailable 706 GiB，原 XFS RW 数据卷余 996 GiB。未清全局 cache，未重置共享设备，旧 run-20261201 原有未提交证据保留。 [现场预检](preflight.json) · [A 流式恢复校验](a-restore-check/summary.json) · [最终现场快照](a-final.json) · [证据文件校验清单](SHA256SUMS)
