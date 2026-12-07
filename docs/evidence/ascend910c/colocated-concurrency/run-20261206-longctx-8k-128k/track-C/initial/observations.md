两套独立 TP8 × EP8、DP1、K5 服务分别占用物理卡 0–3 和 4–7，启动日志给出的实际 KV 块数分别为 11,842 和 11,838。C1 的正式请求发给左副本，C4 和 C8 分别为每副本分配 2 和 4 个闭环 worker。330 条正式请求全部返回准确 usage，两副本原生 target 增量合计 337,920，七档均无抢占。[左副本启动收据](../../deploy-lcc-left/long-context-ready.json) · [右副本启动收据](../../deploy-lcc-right/long-context-ready.json)

128K C4 两副本各完成 20 条，分别交付 20,480 个 target token。两副本的 running 峰值均为 2，合计实测 25.69 tok/s。平均 TTFT 为 45.66 s，TPOT 为 107.21 ms，ITL 为 310.29 ms，请求延迟 P50/P99 为 152.17/247.04 s。正式窗口内两个 rank 0 的图日志合计记录 685 次 FULL 回放与 7,029 次直接执行。单引擎 KV 峰值为 28.70%，单 die HBM 峰值为 59,754 MiB，Host MemAvailable 最低为 413.99 GiB。[逐副本计数](LC-7/formal/counter-deltas.json) · [延迟与资源](LC-7/formal/result.json) · [图日志核对](LC-7/formal/independent-audit.json)

330 条正式输出中，169 条命中长段复读筛查，另有 12 条需复核词汇多样性。8K C4 的第 26 条正式请求包含一个连续重复 35 遍的 25 词片段。语料、成功请求和复读请求均按原始输入 ID 保留。[逐条文本筛查](LC-2/formal/text-quality.json) · [对应原始 SSE](LC-2/formal/streams/LC-2-formal-026.json.gz)
