# 910C 单机 1P1D 测量口径

本目录对应仓库提交 `15a3cfb` 的[正式计划](../../../../vllm-ascend-910c-pd-disaggregation-plan.md)。远端运行目录为 `/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/runs_yh/run-20261203-pd-bench`。模型、tokenizer、权重元数据和固定 arm64 镜像的核验在各次部署的 `assets.json`、`image.json`、`ready.json`、`launcher-argv.json` 和 `runtime-report.json` 中。

每个 P/D 配对使用物理 8 卡、16 die。每引擎 TP8/EP8/DP1，`PREFIX=0`，最多 32 序列，上下文 8192。P 为 SPEC0。D 的 target 使用单槽 decode 图，K5 显式 draft eager。跨半机按 rank 对应 die i → i+8，卡内交错对应 2i → 2i+1。每对的 PCI/NUMA、实际进程、设备传输注册及端口映射保存在配置目录下。配置基于历史 t7 / ly7，复用四项修复。原始来源及复制时的指纹见 [source-provenance.json](source-provenance.json)，每次运行的宿主代码指纹随配置保存。隔离容器使用显式设备白名单、private IPC、no-new-privileges 和各自的缓存目录。

## 准入与计时

每次新配对先读取同一组冻结 token IDs，以短例、两条 1024/256，以及长输入配置的额外 4096/256，验证同 rank 的 SWA、压缩 KV、Indexer K/scale 和 FP32 state。两端独立导出每页内容的 SHA-256，由客户端核对页归属、字节、组别、8 rank 完整性和 N−1/1 的模型执行回执。D 尾 prompt 的 eager 和单槽 decode 回放由引擎日志核验。K5 用同一部署的串行校准 D 原生计数验证提议及接受，整组 accepted/proposed 至少 35%。

每条都检查 finish=length、返回 token ID 数、精确 usage 及可见文本。相同固定输入、全文与已经逐条读过的输出一致时，复用该文本的语义判断。出现新文本时读取该次响应，再把判读与该次 CID、全文指纹绑定。冻结单体的逐 token 差异继续归档。两条 1024 固定题的主题分别是 Python 异常处理及对象格式化和富比较，短例为异常处理正文续写。4096 输入按归档顺序每四条拼接。[短语料](manifest.json) · [长语料](long-corpus/manifest.json) · [语义判读来源](semantic-reference.json)

性能阶段在两侧移除 verify-on；整块 P 的校验线程另由 verify-closed 退出。每点比较压测前后的逐页 SHA 文件、创建时间与大小，保留 hash-off.json。生产传输仍记录实际页表、同步返回的字节和必要的时间戳。其余源码和运行保护与验收相同。

闭环客户端沿用同并发预热、每轮共同稳态内窗至少 60 秒且至少完成 2C 条，停补发后排空。每档 3 轮，request/drain 各 1200 秒，round 3600 秒。PD 的 HTTP 前端只转发 D 的流式输出与 D 的 Prometheus，吞吐使用 D 的 `generation_tokens_total` 增量。每轮保存服务计数器实际采样边界、输入序列、成功/错误、SSE usage 和完成时间。仓库的闭环协议测试以实际使用的 pd_load.py 运行。[11 项测试](client-protocol-tests.txt) · [时限](driver-config.json)

## 汇总

1024/256 使用[同八卡双副本逐点基线](../run-20261202T031025Z-a-patched/points.csv)，逐点按相同模式、相同全局并发匹配。C1 的单流分给一个混部副本。PD-11 复用经验证的双副本部署和固定 worker 分配，在相同 4096/256 语料上实测三轮；它同时校准两个副本。选拓扑时先比较两侧共同有效的 C≥32 的实测峰值，若两侧都缺这些点才看其他共同点。选择及参与决策的原始数字记录在 PD-7 和 PD-10 配置中。

主表的吞吐、TTFT、请求延迟及平均输出间隔代理使用各轮统计的中位数。P prefill 与 D 解码采用引擎调度和 token 事件的墙钟间隔。wire bytes 统计同步设备调用成功传递的应用层载荷，链路包头与编码开销在计数范围以外。阶段耗时使用共同窗口中成功结束的请求，按请求 ID 关联引擎及 8 rank 回执。有效传输 GB/s 分子为已同步完成、实际跨 P/D 的字节，分母分别提供每请求首尾跨度、同步调用时间并集，以及共同稳态窗的墙钟。D 净排队从原始队列时长中扣除与 P 入队至首 token 和物理传输重叠的时间并集。P/D 队列和 KV 为采样峰值，主机资源采样覆盖该档预热、测量与排空。K5 接受长度为 1 + accepted/rounds。

主机证据保留配置、容器 CID、启动 argv、真实请求/指标、引擎时间线、逐 rank 传输、故障及恢复校准。私有编译缓存保留在数据卷，归档包含修复内核的编译指纹。汇总只纳入通过三轮、计数与数据路径核验的测点。

上一轮 256 MiB 整块、8 对 die 同向并发的设备微基准测得跨半机 811.11 GB/s、卡内交错 904.60 GB/s。本轮每个请求的有效 GB/s 取该请求真实回执的字节与同步墙钟。C1 的 P 排队或运行采样可为零，实算位置和时长另由请求级模型与引擎事件给出。[八对互联基准与实际页表字节](../run-20261202T031025Z-b-interconnect/RESULT.md)

## 整块连接器的两个版本

原 t7 源码的 SHA-256 是 `4779e2fa5f80d304ee5ade6e4c538b8a0fd9fd267e51c68c42a9c787bce99bc9`。原栈单独保存了跨半机 SPEC0 七档、K5 两档的三轮实测，以及 K5 C16、C32、C64 逐请求超时证据。C128 对应的一对原栈容器在新版本获准时停在准入阶段。[原栈结果](ORIGINAL-STACK.md) · [故障复现](incidents/PD-2-C16/RESULT.md)

依据本次实机故障增加第五项修复，D 先登记本次元数据中的请求，再向异步接收线程提交整块读取。修复版 D 源码 SHA-256 为 `7750444721b646f38d7b8c846f11c1b92ef3f07cab206241df102ce2a1b4f909`。P 继续挂载原 t7。每对新 P/D 启动后核对容器只读挂载和每侧八个 worker 命名空间实际可见的文件，在配对目录的 `connector-registration-attestation.json` 留存。修复和审批记录位于本次 run。[补丁](incidents/PD-2-C16/register-before-enqueue.patch) · [修复源码](repairs/t7-registration-order/mooncake_seeded.py) · [现场换版记录](repairs/t7-registration-order/transition.json)

先对修复后的跨半机 K5 在 C16、C32 各复验三轮，检查逐请求 P/D 边界、八个 rank 的传输和 D 的登记错误。正式矩阵另行启动经过完整准入的配对，整块 SPEC0、K5 均用同一修复版 D。逐层保持 ly7，长输入混部对照保持原双副本 K5。主表逐点对照相同语料、模式及并发，原栈与修复版的同配置复测另列。
