# 实际 tensor 映射

采集 UTC：2026-11-22T03:39:51.570909+00:00

所有 shape/dtype 来自 header；量化标签来自 quant_model_description.json。scale/offset 关联按相同模块前缀列出，未读取数值。

## engram_extra.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/engram_extra.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.1.engram.embed.scale` | F32 | `[1, 1]` | 未摘录/未声明 |
| `layers.14.engram.embed.scale` | F32 | `[1, 1]` | 未摘录/未声明 |
| `layers.1.engram.k_weight` | BF16 | `[4, 5120]` | 未摘录/未声明 |
| `layers.1.engram.q_weight` | BF16 | `[4, 5120]` | 未摘录/未声明 |
| `layers.1.engram.wkv.weight` | BF16 | `[25600, 6144]` | 未摘录/未声明 |
| `layers.14.engram.k_weight` | BF16 | `[4, 5120]` | 未摘录/未声明 |
| `layers.14.engram.q_weight` | BF16 | `[4, 5120]` | 未摘录/未声明 |
| `layers.14.engram.wkv.weight` | BF16 | `[25600, 6144]` | 未摘录/未声明 |
| `layers.1.engram.embed.weight` | I8 | `[1, 1]` | 未摘录/未声明 |
| `layers.14.engram.embed.weight` | I8 | `[1, 1]` | 未摘录/未声明 |

## engram_int8/layers_14_engram_embed.scale.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/engram_int8/layers_14_engram_embed.scale.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.14.engram.embed.scale` | F32 | `[384016682, 8]` | 未摘录/未声明 |

## engram_int8/layers_14_engram_embed.weight.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/engram_int8/layers_14_engram_embed.weight.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.14.engram.embed.weight` | I8 | `[384016682, 256]` | 未摘录/未声明 |

## engram_int8/layers_1_engram_embed.scale.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/engram_int8/layers_1_engram_embed.scale.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.1.engram.embed.scale` | F32 | `[384006168, 8]` | 未摘录/未声明 |

## engram_int8/layers_1_engram_embed.weight.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/engram_int8/layers_1_engram_embed.weight.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.1.engram.embed.weight` | I8 | `[384006168, 256]` | 未摘录/未声明 |

## optional/quarot.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/optional/quarot.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `global_rotation` | F32 | `[5120, 5120]` | 未摘录/未声明 |

## quant_model_weights-00007-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00007-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.ffn.experts.35.w1.scale_bias` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w1.weight_offset` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w1.weight_scale` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w2.scale_bias` | F32 | `[5120, 16]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w2.weight_offset` | F32 | `[5120, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w2.weight_scale` | F32 | `[5120, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w3.scale_bias` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w3.weight_offset` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w3.weight_scale` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.attn.wo_a.weight` | BF16 | `[8192, 4096]` | FLOAT |
| `layers.30.ffn.experts.35.w1.weight` | I8 | `[1152, 5120]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w2.weight` | I8 | `[2560, 2304]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.35.w3.weight` | I8 | `[1152, 5120]` | W4A8_DYNAMIC |

## quant_model_weights-00016-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00016-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.attn.wq_b.weight_offset` | F32 | `[32768, 1]` | W8A8_DYNAMIC |
| `layers.30.attn.wq_b.weight_scale` | F32 | `[32768, 1]` | W8A8_DYNAMIC |
| `layers.30.attn.wq_b.weight` | I8 | `[32768, 1280]` | W8A8_DYNAMIC |

## quant_model_weights-00025-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00025-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.attn.q_norm.weight` | F32 | `[1280]` | FLOAT |
| `layers.30.ffn.experts.124.w1.scale_bias` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w1.weight_offset` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w1.weight_scale` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w2.scale_bias` | F32 | `[5120, 16]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w2.weight_offset` | F32 | `[5120, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w2.weight_scale` | F32 | `[5120, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w3.scale_bias` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w3.weight_offset` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w3.weight_scale` | F32 | `[2304, 1]` | W4A8_DYNAMIC |
| `layers.30.ffn.shared_experts.w3.weight_offset` | F32 | `[2304, 1]` | W8A8_DYNAMIC |
| `layers.30.ffn.shared_experts.w3.weight_scale` | F32 | `[2304, 1]` | W8A8_DYNAMIC |
| `layers.30.ffn.experts.124.w1.weight` | I8 | `[1152, 5120]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w2.weight` | I8 | `[2560, 2304]` | W4A8_DYNAMIC |
| `layers.30.ffn.experts.124.w3.weight` | I8 | `[1152, 5120]` | W4A8_DYNAMIC |
| `layers.30.ffn.shared_experts.w3.weight` | I8 | `[2304, 5120]` | W8A8_DYNAMIC |

## quant_model_weights-00034-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00034-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.attn.kv_norm.weight` | F32 | `[512]` | FLOAT |
| `layers.30.ffn.shared_experts.w1.weight_offset` | F32 | `[2304, 1]` | W8A8_DYNAMIC |
| `layers.30.ffn.shared_experts.w1.weight_scale` | F32 | `[2304, 1]` | W8A8_DYNAMIC |
| `layers.30.ffn.shared_experts.w1.weight` | I8 | `[2304, 5120]` | W8A8_DYNAMIC |

## quant_model_weights-00043-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00043-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.ffn.shared_experts.w2.weight_offset` | F32 | `[5120, 1]` | W8A8_DYNAMIC |
| `layers.30.ffn.shared_experts.w2.weight_scale` | F32 | `[5120, 1]` | W8A8_DYNAMIC |
| `layers.30.ffn.shared_experts.w2.weight` | I8 | `[5120, 2304]` | W8A8_DYNAMIC |

## quant_model_weights-00052-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00052-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.attn.wq_a.weight_offset` | F32 | `[1280, 1]` | W8A8_DYNAMIC |
| `layers.30.attn.wq_a.weight_scale` | F32 | `[1280, 1]` | W8A8_DYNAMIC |
| `layers.30.attn.wq_a.weight` | I8 | `[1280, 5120]` | W8A8_DYNAMIC |

## quant_model_weights-00061-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00061-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.attn.wkv.weight_offset` | F32 | `[512, 1]` | W8A8_DYNAMIC |
| `layers.30.attn.wkv.weight_scale` | F32 | `[512, 1]` | W8A8_DYNAMIC |
| `layers.30.attn.wkv.weight` | I8 | `[512, 5120]` | W8A8_DYNAMIC |

## quant_model_weights-00070-of-00072.safetensors

`/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model/quant_model_weights-00070-of-00072.safetensors`

| Tensor | dtype | shape | 量化描述 |
|---|---|---|---|
| `layers.30.attn.attn_sink` | F32 | `[64]` | FLOAT |
| `layers.30.attn.wo_b.weight` | BF16 | `[5120, 8192]` | FLOAT |
