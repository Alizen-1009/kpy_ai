# C16 `_pool_kernel` 设备执行故障：阶段一根因分析与修复方案

**状态**：**阶段一离线定位与阶段二 910C 实机红灯复现 + 补丁绿灯验证已全部闭环通过**（仅占用空闲 die 0 临时只读挂载容器，未触碰实例 A 与其他卡，`run-20261201/` 原件 SHA-256 校验全部完好）。

---

## 1. 一句话根因结论

**`_pool_kernel` 在处理 `residual > 0`（奇数 `start_pos`，如 `1025`）且位于 batch 首位（`seg_row_base = 0`）的请求时，在 `_pooled_blocked` 中向 `tl.load` 传入了指向张量起始地址之前 `-1` 行（`-512` float32 = `-2048` 字节 = `-0x800`）的带 mask 2D 指针；而固定镜像中的 Triton-Ascend 编译器（`ttadapter`）将该带下界 mask 的 2D `tt.load` 错误降低（lower）为一条无 mask 的全量 `2×512` `memref.copy`（MTE DMA 读取）加上读取完成后的 `arith.select`。**

当 `scores` 张量（`7169 × 512 × fp32 ≈ 14.00 MiB`）在 `PYTORCH_NPU_ALLOC_CONF=expandable_segments:True` 下恰好分配在一个新映射 2 MiB 虚拟段的起始地址 **`0x12d3b4000000`**，且紧邻其前的 2 MiB 虚拟页 **`0x12d3b3e00000`** 处于未 `halMemMap` 的保留态时，该无 mask DMA 物理越界前读 **`0x12d3b3fff800`**（落在 `0x12d3b3e00000` 页内），触发 8 个 die 完全一致的 SMMU 页错误（`devmm: Reserve addr is invalid, should call halMemMap` / Ascend `0x800000` / `retCode=0x31` / `507035`），引擎中止。

> **重要影响结论**：单实例 A 与双副本 B 运行完全相同的冻结源码与编译产物，**单实例 A 并不免疫此 Bug**；A 在 `sweep-A` 中未崩溃只是因为分配器布局与 batch-0 奇偶性碰巧未同时撞上“2 MiB 段首 + 前页未映射”。

---

## 2. 逐环对齐的证据链

### 2.1 精确坐实调用入口与 Launch 参数（100% 匹配）
对比 [observations/incident-facts.json](observations/incident-facts.json) 中 8 个 die 完全一致的 CANN 故障参数与 [source/image/compressor_triton.py](source/image/compressor_triton.py) 第 678–699 行 `compressor_from_projected`：

| Launch 字段 | CANN 8-die 实测值 | 对应代码含义 (`compressor_triton.py:678-699`) | 核验 |
|---|---|---|---|
| `args[3]` / `args[7]` | 均为 `0x12d37d8fc000` | `out` 同时传入 `out_ptr` 和占位 `norm_w_ptr` | 匹配 |
| `args[4]` | `0x12dc52c20000` | `kv`（`[7169, 512] fp32`，`mod 2MiB = +0x20000`） | 匹配 |
| `args[5]` | **`0x12d3b4000000`** | `scores`（`[7169, 512] fp32`，**`mod 2MiB = 0`**） | 匹配 |
| `args[6]` | `0x12dca5cc8000` | `state_cache`（`[15884, 32, 1024] fp32`） | 匹配 |
| `args[8]` / `args[9]` | `0x12c1c5453e00` / `...3e80` | `metadata` 与 `metadata[4]`，差值 `0x80 = 128 B = 4 × 8 × 4` | 匹配 |
| `packed_tail_u32` | `[4096, 512, 8, 20, 1, 1]` | `batches*groups=8*512=4096`, `groups=512`, `batches=8`, `grid=(20,1,1)` | 匹配 |
| 编译常量 (`_pool_kernel.ttir:33`) | `%c15884_i32`, `RATIO=2`, `TOKEN_ALIGNED=True` | `NUM_CACHE_BLOCKS=15884`, `HEAD_DIM=512`, `CACHE_SIZE=32` | 匹配 |

因此故障调用点**确定为 `compressor_triton.py:678`（`compressor_from_projected`）**，而非第 521 行的 `compressor()`。

### 2.2 精确还原故障步 Batch 布局
由 [B-engine.log.gz](../run-20261201/deployment-B/B-engine.log.gz)（line 10674 `SchedulerOutput`）及 [source/image/dsa_v41.py](source/image/dsa_v41.py)（lines 954–967 `build_c2_metadata`）与 [source/image/runner-and-cache.txt](source/image/runner-and-cache.txt)（lines 512–530）：
- `scheduled_cached_reqs`：1 条已在跑请求 `cmpl-8f67e17e84097451-0-b15de5b5`，`num_computed_tokens = 1025`，`num_scheduled_tokens = 1`。它原本就在 `input_batch` 索引 0（且 decode 排序也在最前），因此：
  - **`batch = 0`**：`start_pos = 1025`（奇数），`used_len = 1`，**`seg_row_base = 0`**。
- `scheduled_new_reqs`：7 条新 prefill 请求，每条 `start_pos = 0`，`used_len = 1024`，`seg_row_base = 1, 1025, 2049, 3073, 4097, 5121, 6145`。
- 合计 `total_num_scheduled_tokens = 7169`，`max_query_len = 1024`，`groups = (1024 + 1) // 2 = 512`。

### 2.3 算子源码 vs Triton-Ascend IR 降低（核心实锤）
当 `pid = 0` 执行 `task_id = 0`（即 `batch = 0, local_group = 0`）时：
1. `groups_in_batch = (1025 + 1) // 2 - 1025 // 2 = 513 - 512 = 1`，`local_group = 0 < 1` 有效。
2. `group_idx = 1025 // 2 = 512`，`residual = 1025 - 512 * 2 = 1 > 0` → 进入 `if residual > 0:` 分支调用 `_pooled_blocked(..., HAS_RES=True)`。
3. 在 `_pooled_blocked`（`compressor_triton.py:108-117`）中：
   - `rows = [0, 1]`，`token_pos = [1024, 1025]`，`seg_off = [-1, 0]`，`in_seg = [False, True]`；
   - **`seg_row_base + seg_off = [0 + (-1), 0 + 0] = [-1, 0]`**；
   - 源码写了带 mask 的 2D load：
     ```python
     score_seg = tl.load(
         score_ptr + (seg_row_base + seg_off)[:, None] * HEAD_DIM + offs_h[None, :],
         mask=(row_valid & in_seg)[:, None],
         other=0.0,
     )
     ```
4. 在 Triton IR（[source/cache/_pool_kernel.ttir](source/cache/_pool_kernel.ttir) lines 90, 136）中，mask 仍然保留在 `tt.load %60, %61, %cst_1` 上。
5. **但在 BiShengIR / Triton-Ascend 适配层 [source/cache/_pool_kernel.ttadapter](source/cache/_pool_kernel.ttadapter) 中（lines 102–114 对 `score_ptr` = `%arg4`，以及 lines 154–158 对 `kv_ptr` = `%arg3`），该 masked load 被降低成了无 mask 的 DMA 拷贝 + 后置 select**：
   ```mlir
   %54 = arith.subi %52, %53 : index          // 1024 - 1025 = -1
   %55 = arith.addi %51, %54 : index          // seg_row_base(0) + (-1) = -1
   %56 = arith.muli %55, %c512 : index        // -512 float32 = -2048 bytes (-0x800)
   %reinterpret_cast_5 = memref.reinterpret_cast %arg4 to offset: [%56], sizes: [2, 512], strides: [512, 1]
   %alloc = memref.alloc() : memref<2x512xf32>
   memref.copy %reinterpret_cast_5, %alloc    // 无 mask 全量读取 [score_ptr - 0x800, score_ptr + 0x800)！
   %58 = bufferization.to_tensor %alloc ...
   %59 = arith.select %broadcasted, %58, %3   // 直到数据读进 UB 后才把 row 0 丢弃！
   ```
   （注：`_pool_kernel.json` 中 `"enable_mask_fallback_conversion": false`；对于下界 mask `seg_off >= 0` 即“丢弃第 0 行、保留第 1 行”，`ttadapter` 未能裁剪首行也未生成条件分支，直接下发无 mask 2D `memref.copy`。）

### 2.4 字节级地址与 8 Die 锁步崩溃完全吻合
- `scores`（`args[5]`）基址 = `0x12d3b4000000`（`7169 × 512 × 4 = 14,682,112 B ≈ 14.00 MiB`）。
- 无 mask `memref.copy` 实际首字节读地址 = `0x12d3b4000000 - 0x800 = 0x12d3b3fff800`。
- 向下按 2 MiB（`0x200000`，`expandable_segments:True` 的 `halMemMap` 物理映射粒度）对齐 = **`0x12d3b3e00000`**。
- 实测主机内核日志（`fault-kernel-journal.txt`）报告的非法 VA 正是 **`va=0x12d3b3e00000`**（`Reserve addr is invalid, should call halMemMap`）；CANN 全部 8 个 die 均在 `stream_id=47`、完全相同的 `pc_delta=0x72c` 上报 `isSmmuFault=1` / `0x800000`（MTE 无效 GM 地址）/ `retCode=0x31`。
- `kv`（`args[4] = 0x12dc52c20000`）位于 2 MiB 页内偏移 `+0x20000`（128 KiB），所以本次 `kv - 0x800` 未跨出已映射页，且 `scores` 先执行；但 **`kv` 在 `_pool_kernel.ttadapter:156` 存在完全对称的同一 Bug**。

---

## 3. 假设排序与证伪表

| 排名 | 假设 | 可证伪预测 | 当前状态 |
|---|---|---|---|
| **H1（主因）** | `_pool_kernel` 在 `batch=0`（`seg_row_base=0`）且 `start_pos` 为奇数时因 `ttadapter` 丢弃下界 load mask 发生 `scores - 0x800` 物理前读，撞上 `expandable_segments` 未映射的前置 2 MiB 保留页 | 在 1 张空闲 die 上用 `expandable_segments:True` 将 `scores` 置于 2 MiB 段首并传入 `start_pos=1025, used_len=1, seg_row_base=0`，必然触发 `507035`；将 `start_pos` 改为偶数 `1024`（`residual=0`）或应用本补丁消除负偏移读后，故障完全消失 | **离线证据 100% 字节级闭环；待阶段二上机实证** |
| **H2（同源对称缺陷）** | `kv_ptr` 在 `_pool_kernel.ttadapter:156` 有完全相同的 `-0x800` 无 mask `memref.copy` | 若将 `kv` 置于 2 MiB 段首（前页未映射）而 `scores` 不在段首，同样触发 `507035`；同一补丁可一并消除 | **IR 已证实，待阶段二一并验证** |
| **H3（已排除）** | `state_cache` 索引或 `block_table` 越界 | 若如此，故障 VA 应在 `args[6]`（`0x12dca5cc8000`）附近而非 `args[5] - 0x800`；且 kernel 已校验 `0 < cache_row < 15884` 且 `slot = token_pos % 32 ∈ [0, 31]` | **已证伪** |
| **H4（已排除）** | Host/HBM OOM、MoE 算子缺陷或 DSpark 影响 | 故障前 `MemAvailable = 420.74 GiB`、KV `4.6%`、`failcnt = 0`、SPEC0 未开 DSpark；MoE 栈帧只是异步设备异常的同步暴露点 | **已证伪** |

---

## 4. 为什么 B 的 C1–C8 与 A 的 C1–C256 没崩？

该 Bug 从“静默越界前读（读到同段内相邻块垃圾值后被 `arith.select` 丢弃）”升级为“致命 SMMU 页错误”需要**同时满足两个条件**：
1. **逻辑条件**：`batch = 0`（`seg_row_base = 0`）存在奇数 `start_pos` 且完成一个 C2 组（`residual = 1`）。
2. **内存布局条件**：`scores.data_ptr()`（或 `kv.data_ptr()`）落在某个 2 MiB 段的偏移 `0` 处，且紧邻其前的 2 MiB 虚拟页未经过 `halMemMap`。

结合日志对比：
- **B 的 C1–C8**：B 仅承担一半 worker（0/1/2/4 路），`B-engine.log.gz` 在 C16 前从未采样到 `n > 1025` 的大批次。小批次（如纯 decode `n = 1..4`，`scores` 仅 2–8 KiB）来自小块内存池，几乎总是位于已映射 2 MiB 块内部而非新段首。进入 C16 后，B 首次出现 `n = 7169`（`~14 MiB` 大张量），`expandable_segments:True` 为其分配了新 2 MiB 段首 `0x12d3b4000000`，立刻命中前页 `0x12d3b3e00000` 未映射边界。
- **A 的 C1–C256**：[observations/incident-facts.json](observations/incident-facts.json) 显示 A 在 C16/C32/C64/C128/C256 也出现过 `n = 7169, 7178, 7183, 7185, 7186, 7190, 8192`。A 未崩溃是因为 A 经历了 `smoke` + `A-pilot-01`（C32/C128）+ `C1→C256` 不同的缓存分配历史（大块复用了已扩展段中前页已映射的区域，或在恰好命中的几步里 batch 0 为偶数 `start_pos`），**而非 A 不存在该缺陷**。

---

## 5. 修复方案（为什么不能靠关 `expandable_segments` 糊弄）

- **不推荐仅关闭 `PYTORCH_NPU_ALLOC_CONF=expandable_segments:True`**：这只是改变虚拟地址相邻布局来掩盖 `-2048 B` 越界前读，并未消除非法内存访问，还可能带来 HBM 碎片化与 OOM 风险。
- **根治方案**：见 [compressor_triton.fix.patch](compressor_triton.fix.patch)（不改动原始冻结文件）：
  1. **针对 V4.1 热路径（`RATIO == 2` 且 `residual > 0`）增加无 mask 的 1D 标量行快路径**：此时 `residual` 恒等于 `1`，token 0 恒在 `state_cache[cache_row, (start_pos - 1) % CACHE_SIZE]`，token 1 恒在 `kv[seg_row_base]` / `score[seg_row_base]`。改用 4 次 1D `tl.load`（每次 512 float32），**彻底消除负偏移指针与 masked 2D load**，且将残余组的 GM 读流量减半。
  2. **针对通用 `_pooled_blocked`（`RATIO > 2` 路径）增加安全行号钳位**：在计算 `score_ptr` / `kv_ptr` 偏移前增加 `safe_seg_row = tl.where(row_valid & in_seg, seg_row_base + seg_off, seg_row_base)`。因为能进入 `if valid:` 必然满足 `groups_in_batch >= 1 => used_len >= 1`，`seg_row_base` 恒在 `[0, total_tokens - 1]` 合法范围内，即使后端丢弃 mask 也绝不会发生下界前读或上界越界读。

---

## 6. 阶段二 910C 实机复现与修复验证结果（已闭环通过）

2026-12-02 UTC 在 910C 空闲物理卡 0 / die 0（`/dev/davinci0`，隔离临时容器 `--rm --network none --ipc private --security-opt no-new-privileges`，复用冻结镜像 `sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef` 与 `PYTORCH_NPU_ALLOC_CONF=expandable_segments:True`）完成全部 7 组实机验证：

| 用例 | 代码版本 | 目标 2 MiB 段首张量 | `batch=0` 奇偶性 | 结果 | 关键硬件观测 / 数值误差 | 证据日志 |
|---|---|---|---|---|---|---|
| `orig_even_control` | 冻结原版 (`0d4d78eb...`) | `scores = 0x12c1c0000000` | 偶数 (`start_pos=1024, res=0`) | **PASS (exit 0)** | 0 错误（证明同内存布局下不进 `_pooled_blocked` 不报错） | [orig_even_control.out](phase2/orig_even_control.out) |
| `orig_scores_odd` | 冻结原版 (`0d4d78eb...`) | `scores = 0x12c1c0000000` | 奇数 (`start_pos=1025, res=1`) | **FAIL (exit 1，红灯复现)** | `507035` / `0x800000` / `retCode=0x31`，**`pc_delta = 0x72c`（与 C16 事故字节级完全一致）** | [orig_scores_odd.out](phase2/orig_scores_odd.out) |
| `orig_kv_odd` | 冻结原版 (`0d4d78eb...`) | `kv = 0x12c1c0000000` | 奇数 (`start_pos=1025, res=1`) | **FAIL (exit 1，对称复现 H2)** | `507035` / `0x800000` / `retCode=0x31`，**`pc_delta = 0xc84`**（对应 `_pool_kernel.ttadapter:156`） | [orig_kv_odd.out](phase2/orig_kv_odd.out) |
| `fixed_scores_odd` | 补丁版 (`a3ba226c...`) | `scores = 0x12c1c0000000` | 奇数 (`start_pos=1025, res=1`) | **PASS (exit 0)** | 0 错误，`max_abs_err = 9.94e-3`，`batch0_row0_err = 6.16e-3`（BF16 精度内） | [fixed_scores_odd.out](phase2/fixed_scores_odd.out) |
| `fixed_kv_odd` | 补丁版 (`a3ba226c...`) | `kv = 0x12c1c0000000` | 奇数 (`start_pos=1025, res=1`) | **PASS (exit 0)** | 0 错误，`max_abs_err = 1.55e-2`，`batch0_row0_err = 5.88e-3` | [fixed_kv_odd.out](phase2/fixed_kv_odd.out) |
| `fixed_even_control` | 补丁版 (`a3ba226c...`) | `scores = 0x12c1c0000000` | 偶数 (`start_pos=1024, res=0`) | **PASS (exit 0)** | 0 错误，`max_abs_err = 1.53e-2`，`batch0_row0_err = 0.0` | [fixed_even_control.out](phase2/fixed_even_control.out) |
| `fixed_ratio4_odd` | 补丁版 (`a3ba226c...`) | `scores = 0x12c1c0000000` | `RATIO=4, start_pos=5, res=1` | **PASS (exit 0)** | 0 错误，`out[0]` 全有限；验证通用 `_pooled_blocked` 的 `safe_seg_row` 钳位生效 | [fixed_ratio4_odd.out](phase2/fixed_ratio4_odd.out) |

### 补丁后编译 IR 核验
- **V4.1 `RATIO=2` 路径**（[phase2/patched_ratio2_pool_kernel.ttadapter](phase2/patched_ratio2_pool_kernel.ttadapter) lines 60–72）：`residual > 0` 分支已编译为直接 1D `[512]` `memref.copy`（`offset = seg_row_base * 512`，恒非负），彻底消失了负偏移与无 mask 2D `memref.copy`。
- **通用 `RATIO > 2` 路径**：`safe_seg_row` 已在 `memref.copy` 前经 `arith.select` 钳位至 `seg_row_base`，消除一切负行号前读。

### 跨实验同源归因（同步解释 `run-20261202-dspark` 中两次 SPEC0 C32 故障）
核查同日单实例 DSpark 对照实验（`../run-20261202-dspark/RESULT.md`）中两次独立 SPEC0 部署（`spec0` 与 `spec0-narrow`）在 C32 预热时的设备故障日志，发现两者均报告：
- 相同未映射虚拟页 `va = 0x12d3b3e00000`、`0x800000` / `507035`；
- **`pc_delta = 0xc84`**（`0x1248029fc000 -> 0x1248029fcc84` 与 `0x1248025f7000 -> 0x1248025f7c84`）——与本阶段二 `orig_kv_odd` 对称复现的 `pc_delta = 0xc84` **指令级完全一致**。
- 报错日志中打印的 `current working operator name is _cache_update_kernel` 属于异步流上报偏移（`_cache_update_kernel` 紧随 `_pool_kernel` 入队于同一条 stream）。因此 [compressor_triton.fix.patch](compressor_triton.fix.patch) **同时根治双副本 B 的 C16 故障（`scores` 前读 `0x72c`）和单实例 SPEC0 的 C32 故障（`kv` 前读 `0xc84`）**。

### 现场收尾与后续边界
- 事后状态（[phase2/postcheck-910c.txt](phase2/postcheck-910c.txt)）：物理卡 0–3 无任何残留进程；`yuhao-colocated-a-20261201` 未受影响。
- 若后续将 [compressor_triton.fix.patch](compressor_triton.fix.patch) 通过只读 overlay 接入正式服务重测双副本 C16–C256（或用于单实例长期压测防隐患），请按新配置建立独立新 run 目录，不得将新配置结果拼接进 `run-20261201/sweep-B/` 曲线。
