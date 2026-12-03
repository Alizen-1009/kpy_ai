# 扩展图 SPEC0 在 C32 首轮预热遇设备执行故障

与最初双图 K5 同一组卡、相同补丁载荷和逻辑图桶 1/2/4/8/16/32。SPEC0 只有 target 路径，图 token 桶为 1/2/4/8/16/32。C1 完成三轮，稳态 target 吞吐 30.11、30.10、30.05 tok/s，观测到 target FULL replay。 [实际捕获](spec0/capture-lines.txt) · [C1 原始轮次](spec0/measure/C1/)

2026-12-02 01:32:24 UTC 开始 C32。两条串行校准都完成，输出计数加 512。首轮预热时 worker TP4/EP4 同步报 507035，打印当前工作算子 _cache_update_kernel 和设备 MTE 0x800000。内核日志同一时刻报告未映射的虚拟地址和设备 fault。保存了容器 CANN run 日志。C32 原始请求日志只有两条校准，驱动随后终止实验客户端，预热中的请求没有可用于统计的完成记录。C64 未运行。 [引擎日志](spec0/measure/C32-engine.log.gz) · [客户端退出](spec0/measure/C32-exit.json) · [内核日志](spec0/fault-kernel-journal.txt) · [CANN 日志](spec0/fault-cann-logs.tar.gz)

Docker 未报告 OOM。停止该实验 CID 后，8 张物理卡都报告健康、无 NPU 进程。该故障发生在带扩展 target 图桶、且挂载 draft 时代 DSA 实现的 SPEC0 配置。故障日志定位到设备执行和地址访问，尚不足以证明扩桶或 DSA 改动中的某一项是单独触发因素。后续采用历史 A 的 SPEC0 补丁与单槽图覆盖，配对 K5 保留必需的 draft 补丁并显式关闭 draft 图。 [停机设备快照](spec0/post-stop-npu.txt) · [旧 A 部署](../run-20261201/deployment-A/RESULT.md)
