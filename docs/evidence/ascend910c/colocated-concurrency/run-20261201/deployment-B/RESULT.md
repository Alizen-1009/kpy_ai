# B 副本：部署与释放记录

远端：`5487496c239dd93933ca652bea5d5a7024a4267e38de95d1721762f4ab2cdbde`。A 始终按完整 CID `ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3` 校验；不改 A。

部署前可用 / 启动门：**698.94 / 683.00 GiB**（A 实测累计 cgroup 峰值向上取整 + 96 GiB；包含 A 的文件 cache，未以共享 cache 抵扣）。运行 guard 的 Host 可用下限为 96 GiB，同时要求 A PID、启动时间、健康、cgroup failcnt 与 OOM 状态不变。[逐次预检](preflight.jsonl) · [watchdog 采样](watch.jsonl.gz)。

B 与 A 复用相同的 arm64 镜像和只读权重、11 个只读补丁/启动脚本；分别用不同可写工作区、cache、IPC、/dev/shm 和容器私有 /tmp。B API 回环 18562，控制端口 28562，host 网络不是网络隔离。TP8/EP8/DP1、max_seqs=32、bat8192、SPEC0、PREFIX0；未启用 DP2 或 P/D 分离。A 已验过的大对象没有重新全量读取做哈希：[资产 inode、时间戳与 A 全量/Engram 哈希凭据](asset-identity.json)、[派生差异](launcher.diff)。

B 接口真实 1024/256 独立验收：**通过**。 返回 `{'prompt_tokens': 1024, 'total_tokens': 1280, 'completion_tokens': 256, 'prompt_tokens_details': None}`；[请求与响应](smoke-usage.json)。
双端 C2 分流 pilot：**complete**；正式扫描见 [sweep-B](../sweep-B/RESULT.md)。

全程已回收 423 个 host 样本；MemAvailable 采样最低 **417.27 GiB**。cgroup 累计峰值 A/B **586.20/443.60 GiB**（含文件 cache；A 含之前运行）。

[实际 16-die / PID / rank 映射](ready-devices.json)，B 物理 0–3 / die 0–7；A 物理 4–7 / die 8–15。各 rank 的 HCCL world=8、本地/全局 rank、控制地址以及 KV / 图日志见 [startup-lines](startup-lines.txt)。[API 与控制端口归属](owned-listeners.txt) · [namespace 对比](namespaces.json) · [容器内可见设备与 shm](inside.txt)。

B 每 rank 权重 37.43 GiB，rank 0 可用 KV 8.00 GiB；引擎报告 181,976 KV tokens，图捕获 10 s、0.27 GiB。全局 C16 首轮 warmup 时发生 [设备内核错误](../sweep-B/C16-INCIDENT.md)，B 自行退出，守护进程复核了完整 CID 与 owner。未重启。

最终交接 **2026-12-01T07:33:22.870170+00:00**：同一 A CID / PID 253522、health 200，running/waiting=0/0、KV=0，连续两次一致；B `exited`、OOMKilled=false，18562/28562 无监听，0–3 空闲。[独立排空复核](postmortem.json) · [退出时原始快照](exit.json)。
