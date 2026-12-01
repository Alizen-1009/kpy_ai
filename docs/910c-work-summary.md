# 910C 工作总结：DeepInfer 验证路线与 vLLM-Ascend 可运行基线

本总结用于迁移工作交接。下一 session 的执行入口：[迁移交接](deepinfer-ascend-migration-handoff.md)。服务器状态核查时间：2026-11-22 03:00:04 UTC；不是永久状态保证。

## 1. 我们完成了什么

### DeepInfer：保留官方数值语义的正确性路线

基于官方1017资产，建立FP4/FP8解码、分块计算及模型执行验证；Stage5记录了40层prefill、3次连续decode和末步fresh-prefill replay。这证明有真实模型执行，不代表完成长输出吞吐或全面模型质量认证。

旧慢路径逐专家、逐chunk计算，包含权重解包、scale解码、BF16舍入和FP32累加。NPU上实际执行，但大量小操作；不是简单的“CPU没搬到NPU”。一次profile含1080次aten::mm、90167个kernel；设备跨度与busy之间的差额不能全部算作Python耗时，profile自身也会扰动时序。

已做两类优化实验：
- 保持数值语义的LUT/broadcast优化：完整FFN约10.002584→8.578886秒，bit-exact；仅计算范围，不含router/attention/EP通信。
- 原生W4A8路由专家prototype：相同单层FFN窗口8.950070→2.305252秒，约3.88倍。一次独立分段观察中，未替换shared约2.295422秒，W4 routed含量化约1.089401ms。分段不是重复测量分布。

重要限制：W4 prototype是未标定RTN，完整输出relative L2=0.303866、cosine=0.963654，未获模型质量通过。12个GEMM与有效scale oracle精确匹配，只证明算子契约，不证明重新量化精度。

依据：`ref/DeepInfer/doc/ascend910c-fp4-performance.md`、`ref/DeepInfer/doc/ascend910c-w4a8-prototype.md`。

### vLLM-Ascend：可运行的混合W4A8/DSpark基线

从ModelScope下载 `chiro2001/DeepSeek-V4.1-Flash-w4a8-Ascend`，固定revision `50029772e7757c3d9cec50481661091b369af901`。120个发布文件全hash验证，Engram重组后独立hash验证。我们没有重新量化，也未证明该发布资产与官方1017 checkpoint精确同源。

框架是开源vLLM + vLLM-Ascend + 固定第三方镜像及模型/Engram/DSpark补丁；本轮没有原创NPU kernel。我们新增隔离部署、下载校验、评测工具，以及一处DSpark模块级函数误用self的诊断代码修复，未改变tensor计算或shape guard。

| 实测配置 | 结果 | 边界 |
|---|---|---|
| GRAPH1/SPEC0 | 中位30.959 tok/s，3次实测 | 21输入/256输出，包含TTFT |
| GRAPH1/DSpark5 | 中位97.156 tok/s，8次实测；87.391–101.704 | 同prompt、单流、固定输出，约3.14倍；不同服务进程，非严格同进程A/B |
| DSpark5 | TTFT中位248ms；draft接受率62.57%，含目标token平均接受长度4.129 | 未测独立kernel step时延；不是历史2048/256基准 |
| GRAPH1/SPEC0质量 | GSM198/200，Code128/128，Vision23/23 | GSM仍1次length，完整all-stop门未过 |
| DSpark5质量 | 中文、多轮、完整短代码smoke成功 | 尚无完整DSpark质量回归 |

两条路线不是“同权重仅换框架”的对照。不能用旧单层FFN秒数倒算整模型TPS，也不能将SPEC0质量成绩算到DSpark配置上。

## 2. 当前服务与资产

远端根：`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh`。

- 当前部署：`deployment_dspark_fix_yh/`；权重：`model/`。
- 服务：910c `http://127.0.0.1:18550`，model `dspark-fix-20261122T012300Z`。
- fullCID：`7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db`。
- 本次核查running=true、OOM=false；MAX_LEN8192，TP8/EP8、SPEC1/K5、GRAPH1、PREFIX0、VISION1、MAX_SEQS1。
- 使用授权dies8–15（物理NPU4–7），迁移实验不能与之争抢设备。

准确env、挂载、镜像和库版本以 `docs/evidence/ascend910c/vllm-reproduction/dspark/dspark-fix-20261122T012300Z/{inspect.json,runtime-map.json,runtime-report.json}` 为准。其他历史环境在 `docs/vllm-ascend-910c-handoff.md`，阶段状态以各run终态RESULT优先。

## 3. 仓库状态

本总结撰写前，主仓库 `9b4b2f9` 已推送GitHub；DeepInfer `d4420f9` 已推送 `feat/ascend910c-official-fp4`；参考仓库 `cc77187` 已推送私有 `Alizen-1009/deepseek-v4.1-flash-ascend910B`。主仓库.gitmodules已指向该私有副本；原chiro仓库保留为upstream。

原始证据已归档，超100MiB profiler trace为无损.gz，解压说明见 `docs/workspace-snapshot.md`。本总结和迁移交接是本轮新增文档，不把上述提交号冒称包含这两份新文件。

## 4. 下一步的方向

把经过验证的原生量化计算路径接入DeepInfer，先解决已实测的shared瓶颈，再逐步建设同发布W4A8权重的独立后端。保留官方FP4参考路线作为数值和回归对照。DSpark/图执行属于后续运行时集成，不是第一步的单算子移植。
