# Exporter 只读取证：公开基线源码明确，发布实例尚未闭环

## 来源与证据等级

读取 runtime/README.md、runtime/quantization/methods/w4a8/w4a8.py 相关消费代码及本地 ref/deepseek-v4.1-flash-ascend910B/quant/scripts/mtpq_quantize_draft.py:325–332。
参考 repo HEAD 为 cc7718748d8b694d048b54fe40185fb06b2581e9，脚本无 git 工作区改动；脚本 SHA256=2b85a49251a8a8534bc8fb9e169e580e1ce5f309094f51af98e3f9149934ca0a。
参考 quant/patches/MSMODELSLIM_PATCHES.md 声称基线 92e219fa9565a5bad84d90474a27bb11524d691c，fork e05b47190392bace361a012f115d64f4abcca30d；quant/REPRO_W4A8_QUANT.md 声称包 26.1.0。这些是历史文档声明，不是当前安装或发布生成环境证明。

取得公开源码：
https://raw.githubusercontent.com/Ascend/msmodelslim/92e219fa9565a5bad84d90474a27bb11524d691c/msmodelslim/core/quant_service/modelslim_v1/save/utils/pack.py

完整小文件保存在 public-base-pack.py.txt，SHA256=133e4c3140ff3393da1ca8c0b31e9cc68e2b95d8857fde6922e8627cbab64fc1。另取得 GitHub master 同路径，SHA256=453aca630a589ba7c458571a6106694ed7e7de2bb12f083eee4a36b5d7bb9366；diff 仅版权年份 2025→2026。没有把 master 视为发布版本。
**公开基线与历史文档 commit 名称一致，但尚未与实际发布 payload 的生成环境关联，不能称发布实现已证实。**

## 公开基线可直接推导的公式

输入 q[N,K]，要求 N 为偶数。w4a8_pack_int4 先转置为 [K,N]，_pack_int4 沿末轴相邻配对，再转置回 [N/2,K]。字节的 unsigned 位模式为

`p[j,k] = (q[2j,k] & 15) | ((q[2j+1,k] & 15) << 4)`。

即输出 N 轴打包，偶数输出在低 nibble，奇数输出在高 nibble；对合法 signed INT4 q∈[-8,7]，负数保留低四位二补码。逆公式 `sign4(u)=u-16*[u>=8]`。函数没有检查 q 的 INT4 范围，所以范围成立还需要量化器或 payload 验证；不能把任意 int8 输入都视为可逆。

历史调用令 D[n,k]=float32(q[n,k])*float32(scale[n])，传入 process_scale(name,D,16)。公开实现采用名称 substring 分支（up 分支优先），不是按 shape 自动判断：

- 含 up_proj/gate_proj/q_proj/k_proj/v_proj/w1/w3：B[n,0]=8*sum(k=0..K-1) D[n,k]，输出 [N,1]。
- 含 down_proj/o_proj/w2，且 K 可被16整除：L=K/16，B[n,c]=8*sum(k=cL..(c+1)L-1) D[n,k]，c=0..15，输出 [N,16]。
- 不匹配名称：原样返回 D。

源码实际用 K//tp_num 后 reshape；上述整齐16分区公式仅适用于 K%16==0。不可将其称为一般非整除情况的保证。浮点 reduction 的逐位舍入取决于执行设备/torch，公式仅表示数学求和。

runtime 分配 w2 [E,N,16/T] 并将本地列求和，与此候选连续 K 分区契约相容；相容不等于发布来源认证。

## scale_bias 与 unsigned：能证明什么

可证明 exporter 输出 +8*sum(D)，runtime compressed-tensors 分支也独立生成同系数。此 pack 不执行 q+8，它保留 signed 二补码；不能把 nibble u 直接当 q+8：负 q 时 u=q+16，非负时 u=q。

单独将权重转成 q+8 所需的点积修正是 -8*sum(activation)，而不是本文件 +8*sum(dequant_weight)。因此不能仅凭“unsigned INT4”标签把本 bias 解释为权重 unsigned 校正。若某个内核把激活改成 a-8，则恒等式 sum(a*D)=sum((a-8)*D)+8*sum(D) 成立；这只是解释系数的条件代数，不是已证实内核采用该变换。必须继续核查消费算子的激活内部编码、bias 加入阶段和 per-token scale，才能给出实际 unsigned 校正关系。当前不批准依据此推断实现后端。

## 远端只读探测与缺口

ssh 910c 核对 CID 7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db 存在；只用 inspect/docker cp，不使用 exec，不依赖 Running，不改变生命周期。已知任务根下仅遍历非 model/.git/logs/quality-run/runs_yh/quality_sandbox_yh 目录的文件名寻找 pack.py/msmodelslim，无匹配；未读取权重 payload。

docker cp 精确尝试以下前缀下的 msmodelslim/core/quant_service/modelslim_v1/save/utils/pack.py，均报告不存在：
- /usr/local/lib/python3.11/site-packages/
- /usr/local/lib/python3.12/site-packages/
- /home/user/projects/dsv41/src/msmodelslim/
- /vllm-workspace/msmodelslim/

这是有限候选路径排除，不是证明容器所有安装路径都不存在。未取得安装源码、dist-info 或发布生成时的源码哈希；未验证 fork 对 pack.py 的实际工作树。下一步应由准确的量化环境路径/生成 manifest 关联安装源码，再核查消费内核。没有启停服务、运行 NPU、下载模型或修改后端。
