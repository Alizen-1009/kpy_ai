短例、8K、128K 的 8 个 rank 均通过四类缓存逐页 SHA-256 核验，分别匹配 440、7,000、95,896 份页摘要。最长输入在 P 端分 16 批实际计算 126,949 个 token，D 端实际计算最后 1 个，随后流式交付 1,024 个输出 token。短例和 128K 的验收文本出现复读。三例全部完成后，两端关闭逐页哈希，14 个正式或 warmup 窗口前后的指纹文件清单均一致。[短例](admission/gate-64/pass.json) · [8K](admission/gate-8405/pass.json) · [128K](admission/gate-126950/pass.json) · [关闭哈希收据](admission/pass.json)

七档共完成 330 条正式请求。D 的原生 target 增量与客户端 usage 均为 337,920，抢占为 0。8K C4、32K C4、64K C4、128K C4 每请求跨八 rank 提交给同步传输调用的载荷依次为 375,304,192、1,167,222,784、2,240,423,936、4,382,498,816 字节，对应的请求传输跨度中位数为 1.70、4.00、6.55、12.47 ms。128K 的有效带宽中位数为 351.39 GB/s。每个 rank 的源页、目标页、分组长度和同步起止时间均已归档。[逐请求分解](LC-7/formal/request-breakdown.jsonl) · [传输与排队分位数](LC-7/formal/pd-breakdown.json)

从 64K 到 128K，平均 TTFT 从 24.07 s 增至 119.59 s。128K 下 P 平均排队 77.47 s、计算 40.47 s，D 的平均净排队为 13.55 ms、解码为 20.56 s。D 的运行请求峰值从 4 降至 1，单请求 TPOT 从 94.23 ms 降至 20.04 ms。128K 正式窗口首末图日志之间，D 记录了 14,245 次单槽 FULL 回放和 39 次直接执行，符合排队集中在 P、D 通常单流运行的观测。[128K 原生指标](LC-7/formal/result.json) · [图日志独立核对](LC-7/formal/independent-audit.json)

330 条正式输出均有可读字符和精确 usage，其中 157 条命中长段复读筛查，另有 12 条需复核词汇多样性。短例验收中，模型将同一组三个英文词连续输出 335 遍。原始文本、每个 SSE 帧和客户端时间戳均已保留。[短例词组证据](admission/gate-64/text-quality.json) · [128K 正式输出逐条筛查](LC-7/formal/text-quality.json)
