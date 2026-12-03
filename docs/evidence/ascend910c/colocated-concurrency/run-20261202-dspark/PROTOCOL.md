# 单实例 DSpark K5 对照的配置与口径

用物理卡 4–7、die 8–15 顺序映射 TP8/EP8、DP1。沿用 A 的混合 W4A8 发布权重 chiro2001/DeepSeek-V4.1-Flash-w4a8-Ascend，revision 50029772e7757c3d9cec50481661091b369af901，和固定 arm64 镜像 sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef。每侧保留 max_num_seqs=32、max_model_len=8192、max_num_batched_tokens=8192、PREFIX=0、BF16 KV、block 128、GPU util 0.85，以及 Engram host-resident。API 监听回环 18563，内部分布式端口以引擎日志为准。通过原完整 CID 停放 A，并用相同 CID 恢复。

| 配置 | 历史 A | 扩展图 SPEC0 | 双图 K5 | 单槽 SPEC0 | 单槽 K5 |
|---|---|---|---|---|---|
| FULL_DECODE_ONLY 请求槽位 | 1 | 1, 2, 4, 8, 16, 32 | 1, 2, 4, 8, 16, 32 | 1 | 1 |
| CAPTURE_SIZES（每步 token 位置） | 1 | 1, 2, 4, 8, 16, 32 | 6, 12, 24, 48, 96, 192 | 1 | 6 |
| SPEC / SPEC_EAGER / DRAFT_GRAPH | 0 / 1 / 0 | 0 / 1 / 0 | 1 / 0 / 1 | 0 / 1 / 0 | 1 / 0 / 0 |
| DSPARK_DRAFT_USE_CUDAGRAPH | — | 未启用 SPEC | 1 | 未启用 SPEC | 0 |

K5 的验证形状每请求占 1+5 个 token 位置，按逻辑请求数对齐图桶。表中的桶是请求配置，实际完成由 ACL wrapper 捕获记录确认。第一对候选挂载相同的 dsa_v1.py、dspark_proposer.py、llm_base_proposer.py 和相同 rank 0 图观测补丁。历史[诊断修复](dsa-diagnostic.patch)已体现在 K5 只读挂载的 dsa_v1.py 字节中，保留原 shape guard 和张量计算。其余 10 个共用载荷与历史 A 指纹相同。镜像中的 vLLM、vLLM-Ascend、CANN 和上游算子与发布权重沿用既有来源。本次派生部署、历史诊断修复的复用、观测与测量属于项目实验工作。

[双图 K5](GRAPH-ON-INCIDENT.md)和[扩展图 SPEC0](EXPANDED-SPEC0-INCIDENT.md)各出现一条不同故障。第二对候选回到历史 A 的单槽 FULL_DECODE_ONLY 覆盖。K5 保留历史三文件和诊断修复，显式配置 draft eager，同时设置 SPEC_EAGER=0 供 target 图使用。单槽 SPEC0 恢复 A 的 11 个源文件，两侧使用相同图观测补丁。两侧 batch>1 时有预期的 target NONE 直通。draft eager 路径的逐步诊断警告通过 DSPARK_TOKEN_DUMP_STEPS=0 关闭，第一次单槽 K5 装载在发压前停止。 [配对差异](paired-config-diff.json) · [装载记录](k5-eager-narrow/operator-note.txt)

固定语料取自[原 manifest](../corpus/manifest.json)，解压后 SHA-256 为 fc9c2e990af07c4dc64f2a35805a8af8db82a3e032df4b2c70f4512e65354643。保持流式 /v1/completions、整数 token ID、temperature=0、ignore_eos、输出定长与 usage 校验。每档先两条串行校准，排空后 generation 增量须等于 SSE usage，共 512。正式重复预热 10 秒且每 worker 至少完成一条，稳态保守内窗至少 60 秒且成功数至少 2C。逐请求、排空和单轮时限采用旧 A 的 1200、1200 和 3600 秒。

吞吐分子来自相同边界的 generation_tokens_total 增量。固定镜像的 vLLM 统计在迭代输出侧累加 len(output.new_token_ids)。Draft 的轮数、提议量和接受量来自相同的两次 Prometheus 抓取，使用 accepted/proposed 和 1+accepted/rounds。接受率和长度按档 pooled counters 计算，逐轮值另外保留。P95 是各轮 P95 的中位数，running/waiting/KV 取稳态采样最大值。 [vLLM speculative decoding metrics](https://docs.vllm.ai/en/stable/api/vllm/v1/spec_decode/metrics/)

[客户端改动](client-counters.patch)仅增加抓取族和时间锚点，保留原窗口及 usage 核对。原件与扩展客户端各通过 11 项本地 mock 测试。图观测使用 --cudagraph-metrics 及[只读挂载补丁](acl-graph-observation.patch)，后者在 rank 0 每 5 秒输出 target/draft 的累计计数，记录成功完成的 capture、实际调用 replay 后返回、以及 wrapper 直通执行。稳态图数据取窗内首末日志之间的差，覆盖窗内一个子段。FULL_DECODE_ONLY 的混合或非 uniform 步可能走直接执行，图统计将显示此路径。此观测属于两侧共有的少量 CPU 记账开销。

历史 21/256 单流参考只用于核对补丁、启动及指标口径。历史 A 的 SPEC0 数值用于定位 C32/C64，配对增益使用同一新配置族的重测值。
