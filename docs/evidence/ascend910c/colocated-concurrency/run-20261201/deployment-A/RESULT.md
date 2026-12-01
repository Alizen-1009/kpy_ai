# A 部署与容量预检：通过，服务留存

**2026-12-01 02:30 UTC，910c。** `/health` 返回 200，`/v1/models` 只列出 `colocated-a`。完成一次最短生成和一次固定长度校验；结束时 running/waiting 都是 0，容器 running、OOMKilled=false。未启动 B、未跑并发矩阵。此处没有吞吐结论。

| 实例交接 | 值 |
|---|---|
| HTTP（主机回环） | `http://127.0.0.1:18561`，模型名 `colocated-a`；[独占监听及 PID](listener.txt) |
| 新容器 / 完整 CID | `yuhao-colocated-a-20261201` / `ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3` |
| 远端新目录 | `/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/runs_yh/colocated-a-20261201/`；`deployment/` 是独立拷贝，`runtime/workspace/` 与 `runtime/cache/` 为本次可写目录 |
| 归属、设备 | `owner=yuhao-vllm-repro`, `run_id=colocated-a-20261201`, `experiment=colocated-concurrency`, `replica=A`。物理 4–7 / die 8–15 顺序对应 TP/EP rank 0–7；用 [NPU PID](ready-npu.txt)、[cgroup 与 PID namespace](host-ready.json)、worker 日志交叉验证。物理 0–3 无 NPU 进程。 |
| 隔离 | 非 privileged、no-new-privileges、private IPC、16 GiB shm、768 GiB RAM/64 CPU/8192 PID 上限；精确暴露 8 die 加 3 个管理设备。历史模型、补丁、driver 全部只读，未清理系统 cache 或启停他人进程。[inspect 白名单字段](inspect-selected.json) |

网络与历史 SPEC0 一样使用 host network。API **只**监听 `127.0.0.1:18561`，不是所有内部 socket 均回环：分布式 `VLLM_HOST_IP=127.0.0.1`、A 专用 `VLLM_PORT=28561`，现场 `ss` 仍显示 rank 0 控制端口 `*:28561`，其他 worker 端口为动态分配。不能把此描述成全网络隔离；[A 所有监听](owned-listeners.txt)。未改主机防火墙或系统设置。旧 DSpark 完整 CID `7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db` 在启动前、验收后皆 `exited`，旧目录和旧容器不变。

## 权重、有效配置与图

- [现场预检](preflight.txt)：原 XFS UUID `3200034b-d91e-41a7-955c-a8382e4dd1b8` 的 RW 挂载通过设备号校验，数据盘余 996G，目标卡空闲。沿用 arm64 image ID `sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef`，repo digest `sha256:16a57b897a2f475f85b0e90df1644c9870c2418b368b2adf447c5173eae211c3`。
- 使用发布 `chiro2001/DeepSeek-V4.1-Flash-w4a8-Ascend`，revision `50029772e7757c3d9cec50481661091b369af901`。原 120 文件全字节验收报告绑定本次 manifest；本次全部重新验存在与大小，索引/配方/tokenizer 等元数据重新验 SHA，两个重组 Engram（98,305,579,120 / 98,308,270,704 字节）分别重新流式 SHA256 全量匹配。**未声称本次重新哈希了所有大分片。** [资产与指纹](assets.json)。
- 复用历史 **GRAPH1/SPEC0** 的 11 个选中只读挂载（含该版 `dsa_v1.py`），逐个验哈希；没有引入 DSpark 的三个 draft 替换件。`TP8/EP8/DP1`、`SPEC0`、`PREFIX0`、`max_num_seqs=32`、`max_model_len=8192`、chunked prefill 开 / `max_num_batched_tokens=8192`、block 128、GPU util 0.85、KV BF16、Engram int8 host-resident、VISION1/MM_LIMIT_IMAGES1、发布混合 W4A8。实际 [启动参数与图日志](startup-lines.txt)、[部署 map](runtime-map.json)、[完整运行日志](container.log)。
- 历史 `FULL_DECODE_ONLY` / `capture_sizes=[1]` 未扩大。现场 FULL decode capture **1/1**，11 s、0.27 GiB；生成期间有 **`Replaying aclgraph`**。镜像有通用 Mamba Triton → PyTorch fallback 警告，不等于全引擎 eager。**32 是 scheduler 上限，不是 32 个已捕获的图，也不是实测能跑 32 路；本次未测试 batch>1。**
- [运行版本](versions.txt)：vLLM `0.27.1+empty` @ `6e448d0ea9bf3d88d898b65449ca6dc2aec170ac`；vLLM-Ascend `0.1.dev5097+ge43cf1e9f` @ `e43cf1e9f5d9bead076853aa6bcacb671465de94`；Python 3.12.13、torch 2.10.0+cpu、torch_npu 2.10.0.post4、CANN 9.1.0、driver 25.5.1。

## 两个真实请求

均为 `POST /v1/completions`，HTTP 200，temperature 0，`min_tokens=max_tokens`、`ignore_eos=true`、`add_special_tokens=false`。

| 请求 | 服务端 usage（输入 / 输出） | 核验 |
|---|---:|---|
| `The capital city of France is` | 6 / 1 | 返回 ` Paris`；[原始请求响应](smoke-short.json) |
| 固定语料行 `id=0` 的整数 token ID 数组 | **1024 / 256** | `total_tokens=1280`、finish=`length`；[原始请求响应](smoke-usage.json) |

解压后语料 SHA 与 [manifest](../../corpus/manifest.json) 相符，单条 ID 序列 SHA `af4f87f76f0d9ca2a850cb1f1074bfc9db4a2f3e5c384399d3ad6e43587e4193`。两次请求的服务指标增量为 prompt **1030** / generation **257**，与 usage 总和相符；无抢占、无遗留排队。[检查结果](checks.json) · [metrics 前](metrics-before.txt) / [后](metrics-after.txt)。

## 容量边界

| 实测 | 结果 |
|---|---|
| 模型权重与 KV | 权重加载日志每 rank `37.4330 GB`（日志原单位）；可用 KV `8.00 GiB`，引擎报告 KV 容量 **181,976 tokens**，对 8,192-token 满长请求估算 **22.21×**，不是压测并发数。 |
| 每 die HBM | 请求排空后，die 8–15 各用 **54,261–54,519 / 65,536 MB**（`npu-smi` 单位），进程皆属于 A。详见[按 die/rank](capacity.json)。 |
| Host RAM | 启动前 MemAvailable 985.9 GiB；ready 后 **698.4 GiB**，采样最低 695.1 GiB。A memory cgroup 峰值 **584.43 GiB**（上限 768）；验收时 580.95 GiB，其中 RSS 275.08、cache 304.52 GiB。failcnt=0。cgroup 内 cache 不等于另一副本必需的独占物理 RAM。[采样原始数据](memory-samples.jsonl) |
| NUMA、锁页与 shm | A 未硬绑 NUMA，允许 node 0–3；ready 时四节点 `MemFree` 约 163.2 / 10.8 / 7.1 / 92.5 GiB（free 非 available）。每进程 memlock 限额 64 MiB；Linux Mlocked 观测为 0，不能据此断言驱动无 pin。私有 shm 16 GiB，ready 快照使用 1,368,064 字节，不是峰值。 |

本次只证明 A 可加载并按目标长度完成串行请求。B 的重复 Engram、NUMA 余量、编译/图捕获与高并发内存峰值尚未实测；不能从 cache / MemAvailable 直接宣告双副本通过。

## 可复查的执行入口

[初启脚本](launch_a.py) 在**一次性新目录**中复制已核对的历史 launcher，仅派生本次配置、身份和缓存/端口；调用原 launcher 的 fresh NPU、模型、挂载及容器安全门。[两份 Engram 新哈希脚本](check_engram.py)、[派生 launcher 指纹](launcher-pins.json)、[实际 launcher argv](launcher-argv.json)、[等待与验收脚本](ready_smoke.py)、[只读状态抓取](inventory.py)、[离线归并](summarize.py)。已运行的目录禁止再次执行初启脚本。后续压测直接使用上述回环地址和模型名，不需要重启。
