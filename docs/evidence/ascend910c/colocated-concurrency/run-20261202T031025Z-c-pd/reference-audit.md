# 固定镜像与参考实现的适用范围

镜像的 MooncakeHybridConnector 源文件 SHA-256 为 94593f29efe54986288205bcab8b93174e25d0a6e24e739c2f80a9a0bc9e4214，dsa_v41.py 为 56d3ce83098babf585289d3e078d1efff0442547f61fb0955a11f0b42bfc6ba3。两者与参考 CED 文档记录的原始文件一致。镜像包含 mooncake-transfer-engine-npu 0.3.11.post1。fixed-image-source-inventory.txt 保留读取结果。此处只记录代码能力，性能和正确性必须由本次实测单独证明。

| 路径 | 接口行为和验证条件 |
|---|---|
| ref/deepseek-v4.1-flash-ascend910B/experimental/ced/ | CED 的 P 提前终止，只执行前 20 层及层 20 全局源。上层 5 个 SWA 组由 D 重建，固定 replay 窗为 128。不能用该结果宣称全模型全部 40 层 SWA 已传输。 |
| tools/fixtures/serve_a3_ced_pd_before_spec_mode.sh | P 固定 SPEC0。D 可显式配置投机、draft 图、诊断 eager、prefix cache 和 replay。脚本默认配置与本次冻结的 K5 单槽图不同。 |
| tools/ced_pd_bench.py、tools/pd_mixed_bench.py | HTTP 端到端计时和混合请求工具。可核对参数，无法单独证明各 rank 成功收齐模型缓存。 |
| tools/ced_pd_acceptance.py | 短针、长文、缓存命中和 HTTP 文本检查；本次另做逐页 SHA-256、单体逐 token 比对、外部 KV 前缀计数与实际同步完成字节验证。 |
| scripts/serve_a3_pd.sh | 提供完整 40 层 1P1D 各 TP8 的 MooncakeHybridConnector 参数。本次复用该协议，保留独立受限容器和固定补丁。 |
| 固定镜像 core/deepseek_v41.py | 四个 backing slot。G0 含层 2/8/14/20 的 long-KV 与 index K/scale，前三个压缩比 2、最后一个压缩比 1。G1 为三个 FP32 state ring，G2–11 为 40 层 SWA。K5 额外拥有 D 侧 G12 draft SWA。独立组中的活跃块号区分同一槽中的资源。 |
| 固定镜像 mooncake_hybrid_connector.py | P 生成转交块表，D 同步批量读取四个 slot 的实际注册区。等 TP 时按 rank 一一映射。原接收线程异常路径仍会执行完成通知；本次只读 overlay 把失败传给 worker，记录请求、各组字节、同步时间以及同 rank 实际页校验。D 每请求需验证外部 KV 为 N−1，实际 prompt 计算为末 token。 |
| 固定镜像 mooncake_layerwise_connector.py | 注册时按物理层合并资源，并断言该物理层的资源均属于一个 KV group。V4.1 的源层同时包含 G0、G1、SWA。传输路径按单 plane 的内容长度算块间距，而 V4.1 多个 plane 带槽步长与页内偏移。直接启用缺少正确的组到块表和地址映射。 |

逐层路径需要按每个物理层枚举多个目标资源及独立 group/block table，按实际 stride 与 plane offset 建描述符，接入真实写入完成事件，并在所有必需资源同步后释放对应 P 页、放行 D 请求。接收端在 P 尚未执行完时就需要给出安全的目的页，整请求路径的结束回包无法提前完成该握手。把全量 P 返回后的拷贝循环拆成 40 个调用，只能测后置分块。

吞吐入口以每个部署的短例和两个固定 1024/256 对照全部通过为前提。长输入另验一条 4096/256 单体结果。跨半机与偶奇 die 交错由实机 worker、PCI 与握手端口联合验证。

本次为固定镜像另外准备了逐层候选实现。D 首先通过原生 layerwise scheduler 分配具体目的页并回传，P 在最后一个 prefill chunk 的 40 个真实 attention 调用收尾分别记录 NPU event。每层按本层负责的 SWA、long KV、index K/scale 和 state ring 的独立组、plane 偏移、实际页跨度及已分配块号传输有效内容。最后一层收尾等待每个发送任务完成，接收端在原生调度就绪前检查各 rank 完成回执。候选必须独立通过短例、1024/256 的逐页与逐 token 校验。每个层级调用的完成时间都与同 rank 末层提交时刻对照，实测提前完成量在各请求的 physical-overlap.json 中。当前吞吐门槛以实机 accept/pass.json 为准。

整块协议的握手还包含四个真实物理 slot 的目标 plane 清单摘要。摘要覆盖逻辑组、资源名、dtype、形状、页内偏移、页跨度和内容长度。P 和 D 独立从已注册的实际 tensor 生成摘要。D 保留调度器分配的逻辑页位置，与 P 核对全量有效页顺序，跳过空占位。两个协议都按实测 stride 和块数检查参考 CED 实现采用的 32 位算子页尾界限。

固定镜像的原生 profiler 实现保存在 profiler-image-source。NPU worker 第一次收到 start_profile 才创建 TorchNPUProfilerWrapper。该版本提供无请求体的本机 HTTP 控制，采集 CPU 和 NPU Level1 事件，并按 TP/EP/global rank 命名。对于主预算的整块协议，两种放置的正式轮次结束后再用同一个 1024/256 请求采集。每个角色完成自身的正式轮次才启动其 profiler，D 分别记录 SPEC0 与 K5，P 在两套 D 的正式轮次均结束后记录。通过门槛的正式场景把原生数据保存在 collective-profile。主口径拒绝时，另在同一角色的固定 1024/256 真实诊断请求上采集，写入 diagnostic-collective-profile；每条保留四类缓存传输、P/D 计算量和完整输出比对。跨放置的算子配对只采用相同角色、模式和采集阶段。

重算核验还检查实际模型批次。调度器在提交时记录各请求本轮覆盖的 prompt 位置，收到同一批模型结果后核对请求所在行和 token 数，随后写入 prompt-work.jsonl。验收与每个正式请求都确认 P 恰好执行位置 [0, N−1)，D 恰好执行 [N−1, N)，各段连续且只执行一次。若连接器返回失效页，立即保存原始块号和请求号，再中止该次运行。
