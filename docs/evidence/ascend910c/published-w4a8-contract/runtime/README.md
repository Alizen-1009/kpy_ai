# P2 runtime 源码契约（只读取证，部分闭环）

## 来源与边界

从原 CID `7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db` docker cp 获取容器文件，不执行容器代码、不启动/停止容器、不调用 NPU、不读取权重 payload。远端暂存 `/root/tmp/dsv41-p2-runtime-contract/`。本目录 SHA256.json 为复制字节哈希。未验证容器可写层与原镜像一致，故准确口径为“指定 CID 当前文件”，不是镜像 digest 认证，也不是运行进程已加载字节证明。

源路径：quantization/、model.py、routed_experts.py 分别来自 `/vllm-workspace/vllm-ascend/vllm_ascend/{quantization,models/deepseek_v41/model.py,ops/fused_moe/routed_experts.py}`；parent_* 来自 `/vllm-workspace/vllm/vllm/model_executor/layers/fused_moe/{layer.py,routed_experts.py}`。

已读发布参考 AGENTS.md 与历史 runtime_w4a8.py.txt。后者复制为 historical_runtime_w4a8.py.txt；逐字节比较与当前 quantization/methods/w4a8/w4a8.py 相同。这仅将该文件历史参考提升为当前 CID 的交叉验证，其他历史量化/发布脚本不能据此提升为当前实现。

## 已闭环源码事实

### routed INT4 / scale_bias

`quantization/methods/w4a8/w4a8.py` 的类文档明确 msModelSlim packed 轴为输出 N，存储 [N/2,K]；postprocess 做 transpose(1,2).contiguous()，再（非 list/mega 路径）view(int32)，四个相邻 byte 组成一个 int32，逻辑 N 方向八个 nibble。NZ 转换在 view 前发生，独立 loader 不可把 NZ 物理布局误当普通逻辑布局。

`_pack_int4_to_int8` 明确 compressed-tensors 分支的配对顺序为 p=(q0&15)|(q1<<4)，即先低 nibble 后高 nibble。**msModelSlim 分支只转置已有 bytes，不解包；此代码不能单独证明发布文件 nibble 顺序及有符号编码。** 独立解码的候选公式 q[2j,k]=sign4(p[j,k]&15)、q[2j+1,k]=sign4((p[j,k]>>4)&15)，sign4(u)=u-16*[u>=8]；在 exporter 取证前不能作为已认证发布格式。

`get_dynamic_quant_param_modelslim` 分配 w2_scale_bias [E,N,16/T]；__init__ 在 EP 时强制该方法 T=1，非 EP 取 tensor parallel world size，拒绝 T>16。postprocess 对已加载 bias 做 transpose(1,2).sum(axis=1)：**b[e,n]=sum_c B_local[e,n,c]**。不能对全 16 列先求和再对 TP 重复使用。

`_process_scale` 对 F32 scale 转置后将 numpy dtype 重解释为 uint32，再数值提升到 int64；不是将 scale 浮点数直接转换整数。公式为 S64=uint32_bits(F32(scale))，以 int64 容器携带；w13 squeeze 中间单例轴，w2 保留 [E,1,N]。

消费点：apply_gmm1_act_quant 将 b13 作为 `_C_ascend.grouped_matmul_swiglu_quant_v2(weight_assist_matrix=...)`；apply_gmm2 将 b2 作为 `torch_npu.npu_grouped_matmul(bias=..., per_token_scale=[act_out_scale], scale=w2_scale, output_dtype=bfloat16)`。不可把 scale_bias 删除或当普通输出常数直接加；内核精确偏置/activation scale 组合还须算子实现证明。

compressed-tensors 分支自行生成 b=8*sum_k(q*s)。这是该分支事实，不能冒充已发布 msModelSlim 16 列生成公式。历史 quant/scripts/mtpq_quantize_draft.py:325–332 引入 exporter 的 process_scale 并传 16；尚未拿到该函数实现。

### TP/EP

`method_adapters.py:263–278` 将 scale_bias 标记 GROUP，其余 per-channel scale/offset 标记 CHANNEL。
`parent_routed_experts.py:617–650` 先 global expert id 映射 local physical id；非本地 (-1) 跳过。`:480–565` w1/w3 沿输出维切分，再按 gate 前/up 后拼 w13；w2 沿输入维切分。切片 start=(loaded_dim//T)*rank，length=loaded_dim//T（含 padding 防护）。因此普通无 padding 路径 w2 bias 的 GROUP 分片沿 16 列切，每 rank 得 16/T 列再求和；w2 CHANNEL scale 不按 K 切。具体专家 owner/EPLB 映射由 parallel config 决定，不能固定 expert_id%EP。

### shared W8A8

`quantization/methods/w8a8/w8a8_dynamic.py:79–125` 分配 I8[N,K]、scale/offset [N,1]；weight 转置成 [K,N] 并可能 NZ，scale 与 offset flatten。apply 调 npu_dynamic_quant(x)，然后 npu_quant_matmul(qx,weight,weight_scale,pertoken_scale=sx,bias=bias)。**weight_offset 保存/flatten，但该 apply 不消费它，也无用它修正 weight 的步骤。** 不能由此推断文件 offset 全零。

该调用表达的独立数学目标为 y[t,n]≈sx[t]*sw[n]*sum_k qx[t,k]*qw[n,k]（另有可选 bias，具体 dtype/舍入以算子为准）。需要先验证 shared 层确实选择这一 scheme，排除其他特化调用路径；不得实现未经证实的 `(q-offset)*s` 并声称对齐当前路径。

### QuaRot

当前 model.py:998–1015 从 optional/quarot.safetensors 读 global_rotation，检查它严格等于重复的 32×32 block 对角矩阵，复制首块到 engram_rotation；:1502 传入 engram gate。这证明 **Engram gate 在线消费位置及运行时结构要求**，不是证明权重文件值满足要求。未读取大 rotation payload。历史 engram_dr_build.py 声明并执行 V_folded=Q.T@V；此为历史转换脚本，不证明当前主干 shared/routed FFN 在线旋转，也不能据此再额外旋转所有 FFN 输入。

## 独立 loader 尚不能放行的契约

1. msModelSlim exporter 的 w4a8_pack_int4 与 process_scale 源码及其发布版本：确认 signed nibble、低高顺序、16 列对应 K 分区及系数。
2. 两个消费内核如何将 scale_bias 与 sx、INT4 计算关联；不能只从参数名推导完整公式。
3. shared 当前模型类到 W8A8 scheme 的完整 dispatch、TP row/column 与 allreduce；目前仅已确认通用 scheme。
4. 当前主干 QuaRot 离线融合与在线位置，Engram gate 内部乘法方向。
5. scale/offset 数值 finite/zero 未采样；没有对任何 payload 做 hash。SHA256 仅源码文件。
6. 未核对冻结发布 payload 整套 manifest；未进行算子执行、数值验证或端到端加载。以上明确事实可用于 loader 分层设计，但不能称为 W4A8 已接入。
