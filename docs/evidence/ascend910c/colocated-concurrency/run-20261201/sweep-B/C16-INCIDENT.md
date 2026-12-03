# C16：B 副本在首轮预热发生设备故障，终止扫描

**决定：不重启 B，不跳过 C16 测更高档。** 这不是请求/排空超时，也不是已证实的 Host 或 HBM OOM。B 的 8 个 die 在同一步报告 AI Core 内核 `_pool_kernel` 执行失败；引擎退出。没有在保留相同配置的前提下证明该步可安全执行的依据。此次不改 A、不清 cache、不重置设备、不调低批处理预算。C1–C8 原结果保留；C16 没有合法稳态窗，C32–256 未运行，不能宣称全机扩展成功或判断饱和吞吐。

## 观察与时间线（2026-12-01 UTC）

- **07:26:59**：开始全局 C16。每端两条串行校准均通过（1024/256，generation counter 各 +512），进入 repeat-1，每端 8 个 worker。B 的故障步 scheduler dump 为 **7 条新 prefill × 1024 + 1 条已有请求的 decode × 1 = 7169 scheduled tokens**，8 running、0 waiting、KV 使用率 **4.596%**。这是出错时的观测形状，不证明所有等长批次都会失败。[完整 B 引擎日志](../deployment-B/B-engine.log.gz)
- **07:27:40**：内核记录 B 的 worker host PID 358614、358533、359138（对应 die 1、0、5）访问同一未正确映射的虚拟地址，返回 `Reserve addr is invalid, should call halMemMap`。[kernel journal](../deployment-B/fault-kernel-journal.txt) · [PID/CID/TP/EP 映射](../deployment-B/ready-devices.json)
- **07:27:41**：B 所有 8 个 rank 的 CANN 日志都指向 `fault kernel_name=_pool_kernel`、stream 47、同一 kernel hash `7457795904229383108`。[八份故障行](../deployment-B/fault-kernel-lines.txt) · [B 容器原生 CANN 日志包](../deployment-B/B-cann-logs.tar.gz)。Ascend runtime 报 `0x800000`（MTE 无效 GM 地址或跨设备访问超时），torch_npu 的同步返回 `507035`；随后出现 HCCL watchdog 异常和 API `EngineDeadError`。API 表面堆栈在 MoE token dispatcher 的标量同步处；异步运算在此**被观测到**不表示 MoE 就是坏 kernel。冻结镜像中同名实现位于 `ops/triton/compressor/compressor_triton.py:198`，检出两处调用（521、678）；尚未证明具体调用、索引错误、设备故障或其触发条件。[源码身份/调用位置](../deployment-B/postmortem.json)
- 客户端原始记录：4 条校准成功；**正式首轮 B 端 8 条 SSE 应用错误**（HTTP 首部 200，流内 500），0 条已核验正式成功。A 端该波另有 8 个已受理请求，客户端被守护进程终止时无最终 usage，不能当作成功，也不是 8 条已证实的超时。随后 A `length` 计数仍为 6923，与该轮前相同。客户端在再次落盘 summary 前退出，`repeats=[]` **不代表没有失败请求**。保留 [requests](B-measure-01/C16/requests.jsonl.gz)、[metrics](B-measure-01/C16/metrics.jsonl.gz)、[原始 summary](B-measure-01/C16/summary.json) 和 [A 引擎日志](../deployment-B/A-engine.log.gz)。
- **07:27:45**：B API 随引擎自行关闭，Docker 报 `die exitCode=0`，OOMKilled=false，不是正式档成功，也不是守护进程先发 stop。[Docker 事件](../deployment-B/fault-docker-events.txt) · [exit](../deployment-B/exit.json)。守护进程发现 B 已退出后中止自有 driver，按完整 CID/owner 复核，无需二次 stop，未动 A。

## 容量、清场与交接

- 故障前最后一条 watchdog 样本（07:27:41）Host MemAvailable **420.74 GiB**，A/B `memory.failcnt=0`，本次全程采样最低 **417.27 GiB**，明显高于 96 GiB 停止线。故障前最近 NPU 样本（07:27:39）B 每 die **55,628–57,200 / 65,536 MB**，不等于毫秒级故障瞬间值；没有设备分配 OOM 证据。[host 与 cgroup](../deployment-B/watch.jsonl.gz) · [设备采样](B-measure-01/host-samples.log.gz)
- 守护进程第一次退出检查仍看到 A running=8、waiting=0，**未据此宣告排空**。07:33:22 UTC 的只读复核连续两次观测：同一 A CID/PID 253522，health 200、模型 `colocated-a`、running/waiting=0/0、KV=0、restart_count=0、OOMKilled=false；B 已退出、18562/28562 无监听，物理 0–3 无 NPU 进程。此时 Host MemAvailable **699.21 GiB**。[最终交接证据](../deployment-B/postmortem.json)
- 后续若另开诊断，应围绕上述混合 prefill/decode 形状及 compressor 调用核对输入元数据和地址映射。先在隔离条件下验证修复，保留本次失败原件；不要以重新启动一次通过代替根因或把新配置的吞吐填进旧曲线。
