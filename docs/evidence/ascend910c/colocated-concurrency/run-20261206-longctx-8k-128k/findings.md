## 实测结论

三种部署各完成 330 条正式请求，合计 990/990 条通过 SSE 与 usage 核验。共交付 1,013,760 个 target 输出 token，逐档与原生计数一致。42 条 warmup 独立归档。三轨所有正式档的抢占数均为 0。轨道 A 的 128K C1、C4 短生成探针均通过，随后三轨各自完成了 40 条 126,950 输入加 1,024 输出的正式请求。[128K 探针](track-A/initial/probe/pass.json) · [完整数值](summary.csv)

同 8 卡比较中，1P1D 的输出吞吐在三个 8K 档分别比双副本低 5.5%、6.7%、1.7%。16K C8 下 1P1D 高 8.7%，32K C4 低 1.6%，64K C4 高 1.6%，128K C4 高 10.1%。这些差值来自每档一组固定请求。输入 ID、输出长度和测量时限逐档相同。[1P1D 七档](track-B/initial/RESULT.md) · [双副本七档](track-C/initial/RESULT.md)

128K C4 下，1P1D 与双副本的平均首 token 时延分别为 119.59 和 45.66 s，首 token 之后的 TPOT 分别为 20.04 和 107.21 ms。请求延迟 P99 分别为 162.45 和 247.04 s。1P1D 的 P 平均排队 77.47 s、计算 40.47 s，D 平均解码 20.56 s。每请求同步传输了 4,382,498,816 字节，八 rank 传输跨度中位数 12.47 ms，有效带宽中位数 351.39 GB/s。这一档的等待时间主要集中在 P。D 最多同时运行 1 条，双副本每实例最多运行 2 条，前者的单槽 target 图回放更频繁。两种部署的 K5 接受率分别为 37.50% 和 38.03%。[1P1D 分段](track-B/initial/LC-7/formal/pd-breakdown.json) · [D 图与流式输出](track-B/initial/LC-7/formal/independent-audit.json) · [双副本资源](track-C/initial/LC-7/formal/result.json)

四卡单实例在 8K C1 达到 54.12 tok/s，参考图为 60.98 tok/s。128K C4 为 15.53 tok/s，参考图为 44.20 tok/s。A 的 128K 正式窗口记录了 47 次 FULL 回放和 4,093 次直接执行，TPOT 为 207.78 ms。参考图的原始语料和逐步图日志不可核对，跨栈差异的单项贡献尚未测定。[A 的 128K 图日志核对](track-A/initial/LC-7/formal/independent-audit.json) · [参考表来源](inputs/longctx-plan.md)

**输出质量有明确的复读现象。** A、B、C 分别有 153、157、169 条正式输出命中长段复读，共 479/990 条。另有 36 条仅命中低多样性筛查。按 330 个固定输入 ID 对齐，其中 78 个输入在三轨都出现长段复读。每条结果均保留原文和 token 计数。自动筛查衡量可见字符和可复核的重复片段，语义通顺度不能由流式请求成功数推出。[筛查方法](output_quality.py) · [A 的逐条样例](track-A/initial/LC-1/formal/text-quality.json) · [B 的逐条样例](track-B/initial/LC-7/formal/text-quality.json) · [C 的逐条样例](track-C/initial/LC-2/formal/text-quality.json)
