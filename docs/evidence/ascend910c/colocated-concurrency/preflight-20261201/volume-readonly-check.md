# 910C 数据卷：隔离只读复核（2026-12-01 UTC）

SSH 预检时间 01:59:41 UTC；当前账户 uid=0。`findmnt -T /root/syf/data_yf` 当时仍指向根文件系统。历史 multipath 设备 `/dev/mapper/uuid.c1130000-0000-0100-edd9-b01cd12f83ae` 为 XFS，文件系统 UUID `3200034b-d91e-41a7-955c-a8382e4dd1b8`。未查到该路径的 fstab 条目；对应 systemd mount unit 为 `not-found`。这不证明卸载原因。

仅在 `unshare --mount --propagation private` 下临时 `mount -i -n -t xfs -o ro,norecovery,nodev,nosuid,noexec`，没有对宿主全局挂载或回放 XFS 日志。读取发布模型索引、逐个 stat 引用文件，然后卸载并复核宿主视图。原始输出摘录：

```
index=/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights.safetensors.index.json tensors=190728 referenced_files=82 missing_referenced_files=0
deployment_dir_exists= True
missing_examples= []
host after private check: /      /dev/mapper/openeuler-root
```

**结论**：模型索引、其指向的全部 82 个文件以及冻结部署目录在原卷上可见。未扫描大权重 payload/hash，不是全量数据完整性或可起服证明。宿主全局挂载、读写和开机自动挂载配置均未变更。普通 XFS 全局读写挂载前应确认此 LUN 未被另一主机读写使用。
