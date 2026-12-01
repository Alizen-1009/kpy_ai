# 910C 单实例 A：测量进行中

2026-12-01 UTC。A 正式矩阵在原 ready 的 TP8/EP8 CID 上运行；未启动 B。已验收的每档记录在[实测表](TABLE.md)与[逐重复 CSV](rounds.csv)，不存在的档不是 0 tok/s。最先完成的 C1 中位数为 **30.12 target tok/s**，TTFT P95 **0.35 s**、请求 P95 **8.52 s**；27/27 个全轮请求通过，三次稳态窗口各通过 7 条、超过 60 s。固定 1024 输入 / 256 输出、SPEC0、无前缀缓存。

[预检及超时定位](PILOT.md)：C32 pilot 成功，C128 pilot 的 32 条失败是客户端 180 s 排空截止，非引擎崩溃。正式九档使用同一组[有界客户端预算](driver-config.json)，不拼曲线、不改变引擎和 oracle。启动时 [A 的健康、CID 与 running/waiting](ready.json)。远端 `910c:/root/syf/data_yf/colocated-load-20261201-0xYLK5/formal-driver-01/A-measure-01/`，驱动 PID 293200。请勿重复执行或并行对 A 发请求。
