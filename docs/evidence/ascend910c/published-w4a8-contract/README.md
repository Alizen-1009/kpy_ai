# P2：已发布 W4A8 实际存储契约（只读 header）

证据为 `headers.json`，采集程序为 `read_headers.py`。远端 SSH `910c`，资产根为 `/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model`。读取真实索引、config、quant_model_description，以及 8 个对应主权重 shard（7、16、25、34、43、52、61、70）和 6 个独立资产的 header；每文件仅读 8 字节长度及其 JSON。未读取 tensor payload、未 hash 大权重、未调用 NPU 或任何容器命令。此证据不依赖服务 Running。

原始摘录保留 tensor 全名、dtype、shape、data_offsets，文件绝对路径、header 长度与读取字节数。`data_offsets` 是文件数据区位置，不是量化 `weight_offset`。索引与量化标签分别保存，不能把标签当作 header dtype。完整逐 tensor 映射见 `tensor-map.md`。

## 映射差异

对照基线为 `docs/deepinfer-published-w4a8-compatibility.md` 中的本地源码调查；本次未重新验证 DeepInfer 或冻结 loader 源码。

| 类别 | 实际发布证据 | 对 DI 的差异/边界 |
|---|---|---|
| layer30 shared w1/w3 | I8 `[2304,5120]`；weight_scale/weight_offset 均 F32 `[2304,1]`；量化描述 W8A8_DYNAMIC | 不是 DI shared 的 E4M3 + E8M0 32×32 scale；不能仅改名称 `.scale` |
| layer30 shared w2 | I8 `[5120,2304]`；scale/offset F32 `[5120,1]` | 同上，需独立实现或转换并验证 |
| routed 35、124 w1/w3 | I8 `[1152,5120]`；scale/offset/scale_bias F32 `[2304,1]`；W4A8_DYNAMIC | shape 与双值打包相容，但 header 不证明 nibble 顺序或 INT4 解码公式；不是 DI FP4 的证据 |
| routed 35、124 w2 | I8 `[2560,2304]`；scale/offset F32 `[5120,1]`；scale_bias F32 `[5120,16]` | 必须保留额外 scale_bias；16 列含义待 loader 验证，不能当普通 per-channel scale |
| attention | wq_a/wq_b/wkv 为 I8 + F32 scale/offset；wo_a/wo_b BF16；norm/sink F32 | 真实混合存储，不能整块替换为 W8；本层索引未出现 compressor/indexer，不能推断其他层 |
| Engram | layer1/14 独立 I8 表 `[384006168,256]` / `[384016682,256]`，F32 scale `[行数,8]`；非表 k/q/wkv 为 BF16 | 表和 scale 必须按索引定位；`engram_extra.safetensors` 中同名 `[1,1]` 表/scale 非实际大表，不能覆盖索引指定资产 |
| rotation | `optional/quarot.safetensors` 的 `global_rotation` 为 F32 `[5120,5120]` | 证明资产存在，不证明其数值、正交性、block32、应用方向或离线/在线边界 |

## 未检查项

- 未读取任何 scale/offset/scale_bias 数值；不推断 offset 为零、符号、解量化公式。
- 未检查 payload 完整性、分片重组一致性或校验和；header 不能证明权重数据完整。
- 未检查其他层/专家、MTP、vision 或所有主 shards。
- 未追踪冻结 payload 父类 loader、SSZ 重排、NPU 布局及 TP/EP 分片；未验证激活 dtype 的运行时行为。
- 未测试算子、数值精度、模型推理或端到端适配。当前结论是实际文件契约与差异，不是已适配。
- 已检查本地仓库上级及 docs 下适用 AGENTS.md，未发现。
