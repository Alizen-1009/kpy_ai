# DeepSeek V4.1 Flash 接入 DeepInfer：实施计划

## 1. 目标与范围

在已有 vLLM-Ascend 可运行基线的基础上，将 DeepSeek V4.1 Flash 的 Ascend 原生量化计算路径及已发布混合 W4A8 权重接入 DeepInfer，逐步完成正确性、模型质量和性能验证。

本文中的目标框架为 `ref/DeepInfer`。保留现有官方 FP4 参考实现，不覆盖原始 checkpoint，不直接修改默认后端，不以局部算子提速代替整模型质量验收。

**实施顺序：现场核查 → shared expert 原型 → 发布权重独立后端 → 整模型验证 → SPEC0 性能对照 → Graph/DSpark。**

## 2. 已有基础与问题判断

以下数据来自历史证据，不代表当前服务器状态，也不是本轮复测结果。

| 路线 | 已完成 | 未解决的问题 |
|---|---|---|
| DeepInfer 官方 FP4 | 40层 prefill、3次连续 decode、末步 fresh-prefill replay | 逐专家、逐 chunk 解包和计算产生大量小算子；尚非高性能部署路径 |
| DeepInfer 原生 W4A8 单层原型 | 完整 FFN 中位耗时从 8.950070 秒降至 2.305252 秒，约3.88倍 | 未标定 RTN 完整输出 relative L2 约0.304，不具备模型质量通过证据 |
| shared expert | 旧原型保留参考实现 | 独立单次分段观察约2.295422秒，是该窗口中的主要剩余瓶颈 |
| vLLM-Ascend 发布权重路线 | 混合 W4A8 权重可运行，已建立 SPEC0 和 DSpark 基线 | 权重与官方1017资产的精确来源等价尚未证明，不能视为同权重框架对照 |

历史 vLLM 性能：

- GRAPH1/SPEC0：中位 **30.959 tok/s**，3次实测。
- GRAPH1/DSpark5：中位 **97.156 tok/s**，8次实测。
- 以上为21输入/256输出、单流、包含 TTFT 的口径；97 tok/s 包含投机解码，不作为初期后端的直接验收门槛。
- SPEC0 的质量结果不能转算为 DSpark 的质量结果。

**结论：之前并非完全没有接入成功，而是参考路线较慢、重新量化原型尚未通过质量验证。此次需要同时解决计算路径与权重语义适配。**

## 3. 实施清单

### P0：现场核查与固定基线

- [ ] 阅读主仓库及相关子仓库适用的 `AGENTS.md`。
- [x] 检查各仓库 branch、commit、dirty 状态，保留已有修改。
- [ ] 比对远端 DeepInfer 与本地源码，禁止直接覆盖同步。（已确认远端 commit 不同且存在大量 dirty 文件；逐文件比对待完成。）
- [x] 在独立分支推进新后端，不 reset/stash 他人工作。
- [ ] 核实当前容器、模型身份、torch/torch_npu/CANN 版本和自定义扩展。
- [ ] fresh 检查 NPU 映射、占用、进程与磁盘容量。
- [ ] 固定发布权重、量化描述及相关配置的身份，复用已有资产。
- [ ] 整理发布 checkpoint 与 DeepInfer 的模块、命名、布局和量化差异表。

**交付：** 环境指纹、资产清单、源码差异说明、后端兼容性清单。

### P1：shared expert 原生计算原型

第一项可执行实验：在独立单层 prototype 中替换 shared expert 的参考计算，优先验证 W8A8；保留原 FP4/W4 路径作为对照。

- [ ] 复用 layer30 真实捕获输入、原始权重 hash 和完整 FFN 计时边界。
- [ ] 列出 shared linear 的 shapes、dtypes、scales 和候选 API 契约。
- [x] 增加独立 CPU 量化/解包 oracle。
- [x] 覆盖零值、极值、非有限输入、非法 shape 等测试。
- [x] 增加可切换的新旧 shared 路径，不修改默认参考后端。
- [x] 获得设备窗口后，验证 NPU API、ABI、打包、scale 和布局。（当前固定2.10环境、ND INT8/FP32 shared及既有W4路径。）
- [x] 分开记录算子实现误差与重新量化误差。
- [x] 使用同输入、对称 warmup、至少3组交替 A/B 测量完整 FFN。
- [x] 报告 shared、routed、combine、完整窗口及显存；明确动态量化与同步是否计入。（分段为单次观察，不作统计分布。）

**验收：** 独立 oracle 对齐、非法输入被拒绝、收益可重复、误差来源清楚。单层原型通过不代表整模型质量通过。

### P2：发布混合 W4A8 权重独立后端

P1 完成后决定具体实现；P0 阶段可先整理差异，不提前推广整模型。

- [ ] 定义与官方 FP4 并列的 loader/backend。
- [ ] 对齐权重命名、分片及 TP/EP 分配。
- [ ] 逐模块确认量化类型，不假定全模型均为 W4A8。
- [ ] 适配 scale/offset、INT4 打包与设备布局。
- [ ] 对齐 QuaRot/旋转的参数、执行位置与计算顺序。
- [ ] 覆盖 shared/routed experts、attention、Engram 等相关模块。
- [ ] 梳理 draft 资产与接口需求，实际集成留到 P5。
- [ ] 区分厂商 `torch_npu` 接口和 `_C_ascend` 自定义扩展，核查源码、许可证、ABI 和设备能力。
- [ ] 先单层、多种真实输入对齐发布配方，再推进多层和整模型。

**交付：** 权重映射表、后端实现、加载测试、依赖说明和单层数值证据。

### P3：逐级正确性与质量验证

顺序：**单算子 → 单层/多输入 → 多层 → 整模型 prefill/decode → 质量评测。**

- [ ] 在观察结果前定义数值与质量门槛，不根据测得误差反推宽松阈值。
- [ ] 检查中间张量、logits、非有限值和饱和统计。
- [ ] 验证连续 decode、KV cache、fresh-prefill replay 与多轮行为。
- [ ] 使用代表性输入和独立评测集，重复行仅用于 shape 测试。
- [ ] 覆盖中文、代码、数学等任务；若目标包含视觉能力，再验证视觉链路。
- [ ] 分别记录加载成功、执行成功、数值对齐和任务质量，不合并为单一“通过”。

**验收：** 有可复现的整模型执行与质量报告，不能仅凭生成了文字判定接入完成。

### P4：同权重 SPEC0 性能对照

- [ ] DeepInfer 与 vLLM 使用同一发布权重，关闭投机解码。
- [ ] 固定 prompt token 数、输出长度、TP/EP、并发、缓存设置和计时口径。
- [ ] 分别报告 TTFT、decode 性能、端到端吞吐和显存。
- [ ] 记录 warmup、重复次数、分布以及各框架图执行配置。
- [ ] 若权重或配置无法对齐，分别报告结果并明确差异。

**验收：** 给出可解释、可重复的性能差距，而不是用旧单层 FFN 时间推算整模型 TPS。

### P5：Graph 与 DSpark

- [ ] Graph：验证稳定地址、元数据更新、capture/replay 和正确性。
- [ ] DSpark：接入 draft、接受/拒绝逻辑、KV cache 状态管理及调度接口。
- [ ] 同时报告文本质量、真实接受率、接受长度和吞吐。
- [ ] 未测独立 step 时延时明确标注，不能从端到端吞吐倒推。

**前置条件：** 基础后端已通过正确性、质量与 SPEC0 基准验证。不得将 DSpark 当作一两个可直接复制的算子。

## 4. 必须保留的技术契约

1. 官方 FP4 E2M1/group32+E8M0 不等于 Ascend per-channel INT4，禁止重解释字节后直接计算。
2. 旧 W4 prototype 的已验证顺序为：ND packed INT8 → NPU NZ cast → view INT32；换环境仍需验证。
3. 旧 ordinary GMM `bias=None` 路径曾观察到 weight scale 低16位被清零；此结论仅适用于已测路径，换版本或算子必须重新 probe。
4. route weight 位于 SwiGLU 后、down 输入量化前，不跨非线性或量化操作随意移动。
5. GEMM 与有效 scale oracle 对齐，仅证明算子契约，不证明重新量化质量。
6. 发布权重必须与量化描述、旋转、scale/offset、布局等一起适配，不能只替换线性权重。
7. 两套环境的 ABI 不同，不能直接复制 `.so` 并假定兼容。

## 5. 资源与操作边界

- 服务器：`ssh 910c`。
- 仅允许 dies8–15，对应物理 NPU4–7；每次使用前重新核实映射与占用。
- 历史文档记录 DSpark 占用上述设备，当前状态必须现场确认。
- **执行 NPU 实验前需要明确设备切换窗口；本计划不构成停服授权。**
- 不因设备忙改用 dies0–7，不 sudo、不清全局 cache、不 docker prune、不使用 privileged 容器；API 仅回环。
- 停服前保存 inspect/logs/metrics，核实 owner/run_id、实际模型身份及 running/waiting 均为0，仅按完整 CID 操作。
- 保留原容器和部署 payload，准备恢复方案，不盲目重跑旧创建脚本。
- 派生权重、脚本、环境和日志写入独立任务目录；先检查容量，优先单层切片。

## 6. 主要路径

| 对象 | 路径 |
|---|---|
| 本地 DeepInfer | `ref/DeepInfer` |
| 本地参考仓库 | `ref/deepseek-v4.1-flash-ascend910B` |
| shared 原型实验入口 | `ref/DeepInfer/scripts/ascend910c/benchmark_w4a8_real_ffn.py` |
| W4A8 原型实现 | `ref/DeepInfer/scripts/ascend910c/w4a8_prototype.py` |
| 误差指标实现 | `ref/DeepInfer/scripts/ascend910c/quantization_error_metrics.py` |
| 官方参考后端 | `ref/DeepInfer/deepinfer/model_executor/models/v4_modules/official_backend.py` |
| 原型单测 | `ref/DeepInfer/tests/test_w4a8_prototype.py` |
| 远端 vLLM 任务根 | `/root/syf/data_yf/yuhao_vllm_ascend_repro_yh` |
| 已发布权重，只读复用 | `/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model` |
| 远端旧 DeepInfer 源码 | `/root/syf/data_yf/yuhao_deepinfer_910c_yh/src_yh/DeepInfer_yh` |
| 原始1017资产 | `/root/syf/data_yf/DeepSeek-V4.1-Flash-1017-original_yf` |

## 7. 本轮建议范围与状态

优先完成 **P0 + P1 本地代码/CPU 测试 + NPU 实验方案**，同时整理 P2 的权重兼容性清单。取得明确设备窗口后执行单层 NPU 实验，再决定整模型后端迁移。

### 首轮执行记录

- DeepInfer 已创建独立分支 `feat/ascend-native-shared-w8a8`，起点 `d4420f9`。
- 远端只读核查：DeepInfer 为 `a679bb8` 且存在大量已修改/未跟踪文件；未覆盖或同步。磁盘剩余约143GB。
- fresh `npu-smi` 确认 dies8–15 被8个 VLLMWorker 占用；未停止容器、未执行 NPU 实验。
- 已增加 CPU `quantize_weight_w8` 和 `matmul_oracle_w8`，不继承 W4 设备 scale 截断假设。
- 新增 `tests/test_shared_w8a8_prototype.py`：3项通过；旧 W4 原型测试5项通过。该证据只覆盖 CPU 数学契约，不代表 shared 完整链路或 NPU 通过。
- 修正实现认识：现有 shared 实际使用 `OfficialFP8Linear`；FP4/W4 对照针对 routed experts。后续 A/B 应固定 routed=W4，仅切换 shared。
- 原始核查、依赖安装失败/重试和测试日志位于 [integration-preflight](evidence/ascend910c/integration-preflight/)。本地系统 Python 无 torch；复用已有 CPU torch 环境，并在独立临时环境安装 NumPy，未修改远端运行环境。

### 第二轮执行记录

- 新增 `scripts/ascend910c/shared_w8a8_prototype.py`：用符号/指数/尾数独立解码 E4M3FN，按二维 group32 展开 E8M0 scale，拒绝特殊值、非法 geometry 与 BF16 溢出。
- 实现完整 shared CPU W8A8 链路：输入 A8 → up GEMM/BF16 → FP32 SwiGLU/clip → 中间 A8 → down GEMM/BF16。不乘 route weight，不假定 W4 scale 截断适用于 W8。
- 新增5项测试，覆盖全部254个有限 FP8 字节、二维 scale 轴和非整块尾部、非法输入、完整链路与独立反量化参考对照、零输入及 clamp；全部通过。
- 连同上一轮测试，当前 **13项 CPU 测试通过**。原始日志为 `integration-preflight/test_shared_fp8_oracle.txt`、`test_shared_w8a8_prototype.txt`、`test_w4a8_prototype.txt`。
- benchmark 新增 `DEEPINFER_SHARED_ORACLE=off|cpu-w8` 可选验证开关（默认 off）。开启后在计时外解码真实 shared 权重并导出 CPU 结果、权重 hash 和参考误差。**它不是原生 W8 shared 性能 lane，不用于宣称提速。**
- benchmark 和新模块已通过 `py_compile`，补丁通过 `git diff --check`；benchmark 的真实 NPU 执行尚未验证。

### 第三轮执行记录

- 用户已明确授权临时停服与实验资源使用；继续限定 dies8–15，保留原服务及恢复材料。
- 当前固定镜像实际接口已查询：torch `2.10.0+cpu`、torch_npu `2.10.0.post4`，`npu_quant_matmul` 支持 `pertoken_scale`。查询接口不等于设备计算通过。
- 已新增 `probe_shared_w8a8.py`，18组 shape/scale/零输入组合，比较 FP32 与 bits-int64 两种 scale 表达；语法检查通过。隔离执行、停服/恢复任务已启动，结果待回收。
- 扩展回归覆盖既有 OfficialFP8Linear 加载/计算：**22 passed, 10 subtests passed**，日志 `integration-preflight/shared-linear-regression-final.txt`。初次失败为测试路径和缺少 safetensors，修复独立测试环境后通过，原失败日志保留。
- 已整理 [发布权重兼容性调查](deepinfer-published-w4a8-compatibility.md)，覆盖命名、scale、旋转、shared/routed、attention、Engram 和 TP/EP；真实发布 header 与父类 loader 仍待核实。

### 首次 NPU 启动失败与重试

- 首次隔离启动器的嵌套引号造成版本检查 SyntaxError，退出码1；探针未执行，没有 `probe.json`，不算18组验证通过。
- 原服务已恢复，health、模型身份和8-token生成检查通过；证据位于 `shared-w8-probe/restore.json`。
- 保留失败证据，另建 `shared-w8-probe-retry/`：将版本检查改成独立 Python 文件，去掉已知可能影响 aclInit 的 `--cap-drop ALL`，配置比较仅规范 Mounts 顺序（不忽略 Cmd 顺序）。
- 新启动器通过 AST/Python 语法检查与 `bash -n` shell语法检查；已启动授权范围内的重试/恢复任务，结果待回收。

### W8 NPU 契约已验证

- 重试实际完成：FP32 scale 的9组测试全部精确对齐，maxabs=0；bits-int64 scale 的9组被 ABI 拒绝。不是18组全通过。已直接核对 `shared-w8-probe-retry/probe.json`。
- `shared-w8-probe-retry/summary.json` 记录 probe_exit=0、restored=true，原服务生成了8个token；该短生成只证明服务可用，不证明任务质量。
- 新增 `native_shared_w8a8.py`：基于验证过的 FP32 scale 接口实现实验性 shared W8A8，版本不匹配时拒绝使用。权重解码/量化留在初始化，动态激活量化计入 forward，不注册默认后端。
- 新增2项 CPU mock 集成测试（完整链路、版本拒绝）；与既有测试合跑 **24 passed, 10 subtests passed**，证据 `integration-preflight/native-shared-cpu.txt`。mock 不是设备执行证据。
- benchmark 已接入 `DEEPINFER_NATIVE_SHARED=off|w8a8`（默认off），加入shared GEMM/量化/有限值/输入不变检查，保留routed kernel与FP4 replay门。固定routed W4，对shared原路径/原生路径做3组交替A/B；报告完整FFN相对FP4参考的误差。父会已检查实际diff。
- 控制流测试及相关回归合跑 **28 passed, 10 subtests passed**，日志 `integration-preflight/native-benchmark-control.txt`。
- 已启动真实layer30独立执行任务（新源码快照、不覆盖旧目录、当前2.10镜像、双开关开启），包括失败留证与原服务恢复。结果待回收。
- 同时启动只读发布索引/safetensors header采集，不加载整套权重，不启停容器。

### 真实 layer30 原型结果（已核对原始 JSON）

证据：`shared-w8-real/w4_ffn.json`、`summary.json`。

- shared两个GEMM精确匹配CPU oracle；输入/中间动态量化码和scale一致，输入未改变，所有有限值检查通过。
- 当前2.10环境routed W4的12个GEMM全部精确通过旧有效scale oracle；FP4 replay SHA256与真实fixture完全一致。
- 固定routed W4，完整FFN三组交替A/B中位耗时：原shared **2263.965ms** → 原生shared **1.573ms**。含动态量化和同步，不含权重加载/转换、router、attention、EP通信，不是整模型TPS。
- shared自身relative L2=0.05318；固定routed W4后完整FFN变化relative L2=0.02526；相对FP4参考完整输出relative L2=0.30485。算子通过但重新量化质量未通过；不得推广未标定RTN。
- 原服务restored=true，health/models与8-token生成成功；原服务仍使用原发布权重，没有切换生产后端。

### P2 shared loader 首次实际加载

- 新增独立 `published_shared_weights.py`，只按索引读取9个shared tensor，不重新量化、不默认注册后端；检查标签、dtype、几何、预算、正有限scale、零offset和路径边界。toy单测 **20 passed**。
- 父会审查代码后，已在固定镜像的无NPU设备CPU容器实际加载发布layer30。退出0，up INT8 `[4608,5120]`、down INT8 `[5120,2304]`，对应FP32 scale向量；9个源tensor均记录SHA256。
- 六个scale/offset的hash与此前独立stdlib读取完全一致。证据 `published-shared-load/result.json`、执行脚本与stdout；容器已按完整CID清理，未停原服务。复制证据时scp花括号不被展开，改逐文件复制后成功，不影响实际加载结果。
- exporter公开基线的候选INT4打包/16列scale_bias公式已定位，但尚未证明它就是发布资产使用版本，不能冒充发布来源认证。

下一可执行动作：发布shared权重直接进入独立原生lane，与当前发布实现对照；routed exporter/scale_bias和旋转契约仍需闭环。P2–P5尚未完成。

## 8. 依据

- [迁移交接](deepinfer-ascend-migration-handoff.md)
- [910C 工作总结](910c-work-summary.md)
- [W4A8 单层原型报告](../ref/DeepInfer/doc/ascend910c-w4a8-prototype.md)
