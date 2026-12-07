七档共完成 330 条正式请求，服务端与客户端均记录 337,920 个 target 输出 token。各档两条 warmup 单独归档。全轨抢占数为 0，128K C4 的 40 条正式请求在 2,636.97 秒内完成。两次 128K 短生成探针分别交付 32 和 128 个 target token。C1/C4 的单 die HBM 峰值为 59,721/59,730 MiB，Host MemAvailable 最低为 436.78/434.97 GiB，均为零抢占。[C1 探针](probe/C1/result.json) · [C4 探针](probe/C4/result.json) · [七档收据](complete.json)

在 C4 下，8K、32K、64K、128K 的平均 TTFT 依次为 3.75、11.29、22.65、48.53 秒。对应的输出吞吐为 28.29、27.28、21.19、15.53 tok/s。8K 到 128K 的 KV 峰值从 14.57% 增至 46.09%，目标 die 的 HBM 采样峰值从 59,742 增至 59,757 MiB。原服务此时在另外四张物理卡上保持空闲，A 的 Host RAM 读数包括两套已加载模型。[8K C4 资源](LC-2/formal/result.json) · [128K C4 资源](LC-7/formal/result.json)

8K C1 的正式窗口内，首末两次图日志间录得 3,971 次单槽 FULL 回放和 18 次直接执行。8K C4 对应 44 次回放和 4,718 次直接执行。单请求 TPOT 从 16.07 增至 134.27 ms。两档的 K5 实际接受率分别为 30.53% 和 25.01%。图计数在执行时至少间隔五秒打印，这些增量覆盖窗口内首末图日志之间的时段。[C1 图回放和 SSE 核对](LC-1/formal/independent-audit.json) · [C4 图回放和 SSE 核对](LC-2/formal/independent-audit.json)

全量 SSE 校验确认 330 条输出均包含可读文本并返回准确 usage。153 条命中长段复读筛查，另有 12 条命中低多样性筛查。LC-1 的第 3 条正式输出有一段六词短句连续重复 86 遍。各档保留完整文本、chunk 时间戳及逐条筛查结果。[词组复读记录](LC-1/formal/text-quality.json) · [第 3 条原始输出](LC-1/formal/streams/LC-1-formal-003.json.gz)
