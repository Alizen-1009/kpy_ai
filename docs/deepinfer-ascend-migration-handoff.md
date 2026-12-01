# 交接：将 Ascend 高效量化计算路径接入 DeepInfer

## 任务与第一步

用户希望另一session接续迁移，解释并缩小DeepInfer慢路径与当前vLLM-Ascend部署的性能差距。先读 [工作总结](910c-work-summary.md)，本文件负责执行顺序。当前尚未开始新的迁移代码修改。

**首个可执行实验：在独立单层prototype中，把原来保留的shared expert参考计算替换成已验证的原生量化路径，优先评估W8A8，保留原FP4/W4 prototype作为对照。** 完成独立oracle、真实捕获输入、完整FFN误差及对称计时；不能凭速度自动推广全模型。

不要直接搬整个DSpark，也不要把当前97 tok/s作为新后端必须马上达到的门。该速度包含投机解码且权重不同。

## 1. 接手前必须确认

仓库根 `/Users/alizen/Dev/kpy_ai`，服务器 `ssh 910c`。

1. 检查主仓库和各子仓库status，读取它们适用的AGENTS.md，保留新发现的他人改动。当前已发布基线：主仓库9b4b2f9、DeepInfer d4420f9、参考cc77187。
2. DeepInfer在 `ref/DeepInfer`，分支 `feat/ascend910c-official-fp4`；迁移建议新建独立分支，不reset/stash已有工作。
3. 参考repo `ref/deepseek-v4.1-flash-ascend910B` 的origin是我们的私有仓库，原chiro为upstream；无需改它来试验新DeepInfer后端。
4. 先做本地代码/CPU检查，再安排NPU。当前DSpark服务占用全部获准dies8–15。当前用户请求是交接，不是本轮停服授权；下一session明确取得切换窗口后再停服务。不可因为缺空闲设备改用dies0–7。

## 2. 资源、环境与恢复边界

- 只允许dies8–15，映射物理NPU4–7；每次使用前fresh npu-smi、进程占用和映射检查。
- 保留shared checkpoint、原环境和镜像；不sudo、不清全局cache、不docker prune、不使用privileged容器；API仅回环。
- 当前fullCID `7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db`，model `dspark-fix-20261122T012300Z`，910c端口18550。时间快照见总结，操作前重新核实。
- 停服时先保存inspect/logs/metrics，核对owner/run_id和实际模型身份、请求running/waiting均为0，然后仅按完整CID停止。不按通配name或枚举全机停止。
- 为恢复保留原容器及payload；若原容器仍存在且配置未变，可经fresh资源门核验后按fullCID启动；若需重建，采用成功run的execute.py/launcher-argv及冻结部署，使用新run目录，不能无脑重跑create脚本撞旧run。
- 所有派生权重/量化参数、脚本、venv、日志写入任务独立目录，不覆盖原模型。先df核实容量，不因历史153GB余量而假设现在仍足够；优先单层切片，避免重复整套权重。

远端路径：

| 对象 | 路径 |
|---|---|
| 当前vLLM任务 | `/root/syf/data_yf/yuhao_vllm_ascend_repro_yh` |
| 当前部署 | 上述目录下 `deployment_dspark_fix_yh` |
| 已发布混合W4A8权重 | 上述目录下 `model`，只读复用 |
| 旧DeepInfer任务 | `/root/syf/data_yf/yuhao_deepinfer_910c_yh` |
| 旧DeepInfer源码 | 旧任务下 `src_yh/DeepInfer_yh`，先对比本地commit/dirty，不能覆盖同步 |
| 旧Python环境 | 旧任务下 `envs_yh/deepinfer-py312_yh` |
| 原始1017资产 | `/root/syf/data_yf/DeepSeek-V4.1-Flash-1017-original_yf` |

两环境库ABI不同：旧prototype记录torch2.13/torch_npu2.13rc1；当前镜像torch2.10/torch_npu2.10.post4+CANN9.1。这些是记录，现场核实；不能把一个镜像的.so直接复制到另一环境假设兼容。

## 3. 必读证据与代码（按需进入，不全量读trace）

### 先理解瓶颈和已有probe

- `ref/DeepInfer/doc/ascend910c-fp4-performance.md`
- `ref/DeepInfer/doc/ascend910c-w4a8-prototype.md`：最关键，含oracle/打包/scale契约及质量限制。
- `ref/DeepInfer/doc/ascend910c-environment.md`：旧环境激活与资源背景。
- `docs/evidence/ascend910c/performance/w4_real_20261121/20261121T142239534584983/`：原生W4局部结果。
- `docs/evidence/ascend910c/performance/grouped_probe_20261121/`：grouped能力与scale诊断。

### DeepInfer实现与第一步入口

- `ref/DeepInfer/scripts/ascend910c/benchmark_w4a8_real_ffn.py`
- `ref/DeepInfer/scripts/ascend910c/w4a8_prototype.py`
- `ref/DeepInfer/scripts/ascend910c/quantization_error_metrics.py`
- `ref/DeepInfer/scripts/ascend910c/run_w4a8_real_ffn.sh`：先读设备/环境/容器参数，不直接执行旧脚本。
- `ref/DeepInfer/deepinfer/quantization/{fp4.py,linear.py}`
- `ref/DeepInfer/deepinfer/model_executor/models/v4_modules/official_backend.py`
- `ref/DeepInfer/tests/test_w4a8_prototype.py`、`tests/quantization/`。

### 候选实现参考，不能冒称全部已在当前路径profile验证

- `ref/deepseek-v4.1-flash-ascend910B/experiments/operator_stack/parallel_tiny/gmm_lane/references/runtime_w4a8.py.txt`
- 同参考repo `patches/files/{model.py,token_dispatcher_moemask.py,rope_dsv4.py}`。
- 当前实际映射：`docs/evidence/ascend910c/vllm-reproduction/dspark/dspark-fix-20261122T012300Z/runtime-map.json`；真实环境用inspect而非仅看map。
- 发布量化材料：`docs/evidence/ascend910c/vllm-reproduction/p0-asset-inventory/public/metadata/release/msmodelslim/` 与同级README。

`torch_npu.npu_grouped_matmul` / `npu_quant_matmul` / `npu_dynamic_quant`属于厂商接口；`_C_ascend`融合接口属于自定义扩展。逐项确认所需源码、许可证、版本、ABI、layout和实际设备能力，不将Python包装误认作完整kernel源码。

## 4. 已知陷阱：先保留这些契约

- 官方FP4 E2M1/group32+E8M0不等于Ascend per-channel INT4；先转换或使用配套权重，不能重解释字节后直接算。
- 已有W4 prototype打包顺序：ND packed INT8 → NPU NZ cast → view INT32；颠倒顺序实际算错。
- 旧ordinary GMM bias=None路径观测到weight scale低16位被清零；以有效scale oracle检验，不能放松容差掩盖ABI差异。换版本/融合算子重新probe。
- 原prototype route weight在SwiGLU后、down输入量化前；不要跨量化/非线性移动它。
- M8重复行是shape实验，不是8请求、不是8份标定样本。
- 旧未标定RTN输出relative L2约0.304，不能因12个GEMM精确对上oracle就宣称模型精度通过。
- 若直接加载已发布W4A8资产，必须一起适配量化描述、旋转/QuaRot、scale/offset、命名、布局、shared/draft等；不能仅替换线性权重。其与原1017的精确来源等价尚未证明。

## 5. 分阶段落地与完成条件

### A. shared原生路径的小实验（先做这一项）

1. 固定单层真实输入、原始权重hash与现有FFN窗口；列出shared linear shapes/dtypes/scales和候选API契约。
2. 新增CPU独立量化/解包oracle、零值/极值/非有限/shape负控。新实现通过正控且拒绝非法输入；保留旧路径。
3. 获得资源窗口后，以任务隔离NPU probe验证实际API与ABI。将kernel误差和重新量化误差分开记录。
4. 同输入对称warmup、至少3组交替A/B完整FFN计时，排除加载/转换，明确是否包含动态量化和同步。报告shared、routed、combine与完整窗口；分段单次观察不冒充统计分布。
5. 交付代码、单测、raw结果、版本指纹、误差和性能结论。未取得代表性质量证据时只能写“prototype”，不能把reference默认后端换掉。

### B. 独立发布W4A8后端（A后再决定）

定义与旧官方FP4并列的loader/backend接口，不改原checkpoint。首先单层/多种真实输入对齐发布配方，再逐层、整模型smoke，最后同数据同prompt同输出预算质量评测。正确率和误差门在看结果前确定，不能用测得误差倒推一个宽松PASS门。

### C. 框架级对齐、Graph与DSpark（后续）

先在同一发布权重下比较DeepInfer和vLLM的SPEC0，固定prompt token数量、输出长度、TP/EP、并发、缓存与计时口径。权重不同只报分开结果。

图执行需要稳定地址、元数据更新与capture/replay验证。DSpark需要draft模型、接受/拒绝、KV cache状态管理和调度接口；不当作可直接复制的一两个算子。成功后必须同时报告文本质量、真实接受统计和吞吐；独立step时延未测就明说。

## 6. 第一条给新session的提示词

> 请先读 docs/910c-work-summary.md 和 docs/deepinfer-ascend-migration-handoff.md，再读取 DeepInfer 适用的 AGENTS.md。接续阶段A：在独立prototype中迁移shared expert到原生量化计算路径，保留旧FP4实现与资产，先完成CPU/oracle和设备接口方案，明确取得设备切换窗口后再做NPU实验。以现有真实layer30捕获输入复用FFN A/B口径，分别验证kernel契约、量化误差、完整FFN速度。当前DSpark服务正在占用授权dies8–15，不自动停止它，也不用其他设备。不要从零重复下载权重，不直接改默认后端，不将原型速度视作模型质量通过。每一步产出可核查证据；本轮不要先迁移整套DSpark。
