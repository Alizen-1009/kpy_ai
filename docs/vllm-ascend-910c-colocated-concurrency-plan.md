# 910C：DeepSeek V4.1 Flash 高并发压测计划（Prefill/Decode 混部）

**决策：先建立一个 TP8/EP8 实例的连续批处理基线，再以两套独立 TP8/EP8 副本作为全机主候选。暂不启用 vLLM 内建 DP=2，也不做 P/D 分离。** 这是待验证方案，不是新测的性能结果。

**执行记录（2026-12-01 UTC）：** [首次预检与阻塞原因](evidence/ascend910c/colocated-concurrency/preflight-20261201/RESULT.md)。初检时历史权重盘未挂载；经用户确认后于 02:03 UTC [恢复原数据卷的宿主机读写挂载](evidence/ascend910c/colocated-concurrency/preflight-20261201/restore-volume.txt)，复核模型索引和冻结部署目录可读，余量 996G，未改 fstab。[配置 A](evidence/ascend910c/colocated-concurrency/run-20261201/deployment-A/RESULT.md) 已就绪并验证真实 1024/256 usage，`max_num_seqs=32`，FULL decode graph 仅 capture batch 1。闭环客户端已在 910C 通过 11 项 mock 测试。[A 的九档正式扫描](evidence/ascend910c/colocated-concurrency/run-20261201/sweep-A/RESULT.md)已完成：每档 3 轮、全轮 6,147/6,147 请求成功（含预热、排空，不含校准）。C32/64/256 吞吐分别为 143.65/147.39/146.65 tok/s。C128 pilot 的排空截止错误另有保留，不计入正式曲线。[B 双副本已实际部署](evidence/ascend910c/colocated-concurrency/run-20261201/deployment-B/RESULT.md)，并通过真实 1024/256 与双端分流校验。[正式扫描](evidence/ascend910c/colocated-concurrency/run-20261201/sweep-B/RESULT.md)完成全局 C1、2、4、8 各三轮；C16 首轮预热时，B 八个 die 均报告 `_pool_kernel` 执行故障，引擎退出。[故障证据与停止依据](evidence/ascend910c/colocated-concurrency/run-20261201/sweep-B/C16-INCIDENT.md)。C32–256 未运行；B 已释放，A 原 PID 未变且已排空。

## 部署与比较对象

按现有拓扑记录，单机共 8 张物理 NPU、16 个 die；已有成功配置用 4 张物理 NPU、8 个 die。用户已授权使用全部卡，启动前仍以现场映射、实际空闲设备和内存为准。每个请求的 prefill、decode 和 KV cache 始终在同一实例；不跨实例搬 KV。

| 配置 | 放置方案 | 回答的问题 |
|---|---|---|
| A：单实例基线 | 物理卡 4–7 / die 8–15，TP8、EP8、DP1 | 一个实例能通过连续批处理达到多少吞吐，何时开始排队？ |
| B：全机双副本（首选候选） | 保留 A 的组，再在物理卡 0–3 / die 0–7 上放置相同实例；两个端口，每个实例 TP8、EP8、DP1 | 用相同单实例配置服务独立请求时，第二组卡能带来多少**全机**增益？ |
| C：可选，框架内建 DP2 | 同样 16 个 die；仅在 B 完成后且需要统一服务入口/验证框架调度收益时另测 | 同卡数下，内建 DP2 相对双独立实例有无收益？先核实该版本的 rank 分组、MoE/Engram ownership、通信与图支持，不假定它等于复制两个 EP8 组。 |

B 是**请求级数据并行**，不是在启动命令里设 `--data-parallel-size 2`。压测客户端以全局并发 C 启动 C 个串行 worker；B 按 worker 编号交替固定到两个端口，每端有 floor/ceil(C/2) 个在途请求。C=1 时只用一个实例。首轮不引入代理；对外单入口的代理开销可另测。不首选 TP16：当前先测独立请求扩展，TP16 会改变单请求通信、切片和 EP 布局，又缺同模型验证基线。

## 配置与容量预检

1. 固定已验证的 arm64 镜像 digest、补丁 hash、发布混合 W4A8 权重 revision 和 tokenizer；记录实际启动 argv、软件版本、物理卡/die/rank 映射。复用只读模型文件，不复制整套权重。本轮不同时保留占用同组设备的旧单流服务；切换前确认身份、在途/排队为零并保存恢复配置。
2. 主曲线：`SPEC=0`（关闭 DSpark），前缀缓存关闭，保留相同的 chunked prefill、图模式、KV 布局和 token 调度预算；最大模型长度拟沿用 8192。记录每个配置**实际** capture 的 batch size 以及是否有 eager 回退。不要把参考仓库的 KV32 重排或 `BAT_TOKENS=2048` 当作当前镜像无条件可用的默认值。
3. 旧服务的 `MAX_SEQS=1` 不能做连续批处理基线。先以单实例 `max_num_seqs=32` 起步，用 C=32、128 短测；视 KV/HBM、图捕获、抢占和排队再试 64、128，必要且有余量时试 256。**预检后选一个稳定的每实例上限及 token 预算，冻结后再跑 A/B 全部档位**；不按并发档偷偷换参数。即使有排队，仍可测 C=256 的服务表现；不能称为 256 条序列同时在算。
4. 双实例分离 HTTP/分布式控制端口、运行目录、编译缓存和共享内存命名空间。检查两组各自可启动、模型与短生成正确，特别核实两份运行时的 **Engram host 内存、锁页内存、NUMA、共享内存及图编译峰值**；共用只读权重文件不意味着 host/HBM 占用只算一份。若双实例放不下，记录具体资源瓶颈，先交付 A 曲线，不以静默换精度/权重绕过。

## 正式压测协议

- 全局并发依次为 **1、2、4、8、16、32、64、128、256**。闭环持续负载：每个 worker 完成一个请求立即补一个；客户端并发是整机总量，不是每副本的并发。
- 建立固定 seed 的多样纯文本请求集（默认从获准使用的公开文本抽样），提前归档样本来源、ID、tokenizer/hash 和序列。服务端 `usage` 验证每条 **1024 输入 / 256 输出**；使用相同 API、temperature=0、固定输出长度及 EOS 策略。不得用同一条中文 prompt 循环代替。固定长度用于性能对照，不把强制长度输出当成质量评测。
- 每实例先完成模型加载、图捕获与短生成。每档先跑满在途并发并预热；进入稳定状态后测至少 60 秒且至少完成 2×C 个请求，独立重复 3 次。记录预热、测量、排空时间和超时限制；若无法稳态或达到时限，标记不完整，不删失败请求。
- **主指标：整机聚合输出 tok/s**。以共同稳态窗口对两端点的实际 target 输出 token 增量求和除以窗口墙钟时间；不是把单请求 tok/s 相加，也不把 draft token 算作输出。首次先用一轮可排空的请求核对服务计数器与逐请求 `usage`。另报完整批次端到端值（成功请求输出 token 总数 / 从首发到末次结束墙钟时间），注明包含排空，不与稳态值混算。
- 同报 req/s、成功率/超时、TTFT 和请求总延迟 P50/P95、每请求平均输出间隔、每实例 running/waiting、KV 占用、抢占/重算、HBM/host RAM。流式 chunk 间隔不冒充逐 token ITL。各档保留每次原始测量和中位数。客户端监控 CPU、连接数及事件循环延迟，避免把发生器瓶颈当作 NPU 饱和。
- 成功请求须核验 usage 和固定输出长度；错误、OOM、异常文本或请求长期积压单独标注。无业务 SLA 时，不宣称“最佳生产并发”；分别给出**最高成功吞吐**及其延迟、吞吐开始趋平而排队延迟明显增长的档位。

## 交付与后续

输出 A/B 两组同口径曲线，按并发给出 `整机 tok/s、每物理卡 tok/s、B/A 增益、TTFT P95、端到端 P95、成功/失败数、running/waiting`，附双实例负载分布、有效配置与原始记录。A 与 B 卡数不同，因此 B/A 衡量增加一副本的扩展效率，不证明框架内建 DP 的效果。

先在 SPEC0 下测清批处理与副本扩展；若要选最终服务配置，再在相同负载下对低并发、饱和拐点、C=256 补测 DSpark K5，记录实际接受率，必要时补齐全曲线。旧 97 tok/s 是单 prompt、21/256、SPEC 开启的单流结果，不是此表 C=1。

P/D 真分离、卡内/卡间链路及 KV 传输带宽属于下一轮，本轮不混入。历史依据：[vLLM-Ascend 实测总结](vllm-ascend-experiment-results.md)、[单流 DSpark 报告](evidence/ascend910c/vllm-reproduction/dspark/dspark-fix-20261122T012300Z/RESULT.md)。
