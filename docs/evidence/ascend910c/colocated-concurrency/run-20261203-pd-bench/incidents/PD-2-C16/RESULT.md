# PD-2 跨半机整块 K5 的 C16 超时

2026-12-03 15:13（北京时间），第一轮预热的第 5、12 号客户端请求在 P 完成 1,023 个输入 token 后进入整块传输。两个请求都取得八个 D rank 的传输回执。D 的每个 rank 随后都记录了这两个请求的 `MooncakeConnector finish req not in reqs to process`。预热期间 D 的模型执行日志始终缺少这两条请求的末 token。现场快照保存了 P/D 完整 CID、客户端序号、两个引擎各自的请求 ID、八个 rank 的日志行及原始传输回执。[超时前现场快照](pre-timeout.json)

两条请求分别在 1,200.04 秒后触发客户端时限。同轮成功 910 条、失败 2 条，只有 14/16 个 worker 完成预热。C16 的有效稳态轮数为零。C1 和 C4 的三轮结果仍可独立核验。[C16 客户端结果](../../t7b03pd02-split-p8192-dk5/1024x256/C16/summary.json) · [请求明细](../../t7b03pd02-split-p8192-dk5/1024x256/C16/requests.jsonl) · [D 引擎日志](../../t7b03pd02-split-p8192-dk5/1024x256/C16-D.log.gz)

当前 t7 的 `MooncakeConnectorWorker.start_load_kv` 先逐项准备 draft 缓存并向接收线程提交读取，整个批次提交完后才向 tracker 登记请求。接收线程可以在登记之前处理完成回调。`KVCacheTaskTracker.update_done_task_count` 对未登记的 ID 记录上述错误，只有已登记的 ID 才会进入 `finished_requests`。K5 对 13 组目标/草稿分配会逐请求清零草稿槽并调用 `torch.npu.synchronize()`，增加批内早期读取先行完成的机会。[实际部署连接器](../../deploy-t7b03pd02-split-dk5/payload/mooncake_seeded.py) · [草稿槽准备](../../deploy-t7b03pd02-split-dk5/payload/pd_seed_audit.py)

离线验证提取该版本真实的 worker 方法和 tracker，调度两个快速完成和一个延迟完成。原代码只发出延迟请求的通知。仅把同一个登记循环移到提交之前，三条通知各发出一次，登记表清空。该重放用于验证事件顺序。设备上的准入和性能分别由有对应真实 CID 与请求产物的部署证明。[重放脚本](registration_replay.py) · [两种顺序的结果与源码指纹](registration-replay.json) · [候选补丁](register-before-enqueue.patch)
