# 910C P/D 混部并发测试：启动前资产门未通过

远端核查时间：2026-12-01 01:40 UTC 起。状态：**BLOCKED_BEFORE_LAUNCH**。仅远端只读核查与本地语料准备；没有启停容器、发送压测请求、重挂共享卷或写入远端空挂载目录。

| 核查项 | 观察 |
|---|---|
| 设备 | 8 张物理 NPU / 16 个 die，`npu-smi` 报告 8 张卡均无运行进程。开跑前须再查，不视作持久资源锁。 |
| 镜像 | `arm64`，已找到计划要求的 `sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef`。 |
| 旧服务 | 已知历史 full CID 存在但为 `exited`；本轮没有停止或恢复它。 |
| 数据盘 | `findmnt -T /root/syf/data_yf` 返回 `/`，为系统盘而非历史 3.5T 数据卷；根分区仅余 5.4G。历史 UUID 匹配的 XFS multipath 设备在 `lsblk` 中可见但没有挂载点；不能据此断言卷内容完好或权重丢失。 |
| 资产 | 已知 `yuhao_vllm_ascend_repro_yh/model` 与 `deployment_dspark_fix_yh` 路径均不存在。在 `/data`、`/data2`、`/home`、`/root/yuhao` 的有界搜索（各文件系统内、最多5层）未找到发布版索引。未对其他账户私有目录或裸块设备做全面扫描。 |

原始现场记录：[host.txt](host.txt)。不以其他镜像、官方原始权重或历史短 prompt 数字替代。

## 离线准备

[固定语料及指纹](../corpus/manifest.json)：发布 tokenizer，固定 seed，从 CPython 3.13.3 自带文档生成 1024 条不同的请求（24 个主题；片段可重叠）。归档 [`prompts.jsonl.gz`](../corpus/prompts.jsonl.gz)，内含 `/v1/completions` 的输入 token ID，不再套 chat template。解压后逐条确认长度=1024、全部序列不同，未压缩 JSONL 的 SHA256 与 manifest 一致。输出 256 是待执行的请求预算，不是已生成；正式测试仍需 API `usage` 复核。

## 结果与恢复条件

A、B 各9档（C=1/2/4/8/16/32/64/128/256）均 **NOT_RUN**。请求数=0；吞吐、TTFT、排队指标均无测量值（不是 0 tok/s）。

需由主机/数据卷负责人恢复预期挂载并确认模型和冻结部署重新可读，或提供等价只读模型及部署目录和有空间的独立可写 run/cache 路径。不要对空挂载点执行 `mkdir -p` 后启动 Docker bind mount，也不要自行修复、格式化或重挂共享卷。恢复后先 fresh `findmnt/df/npu-smi`、镜像和资产身份核查，再以 dies8–15 上 SPEC0/TP8/EP8/`max_num_seqs=32` 做容量预检，核对 1024/256 usage 后执行正式矩阵。
