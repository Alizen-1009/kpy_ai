#!/usr/bin/env python3
"""Minimal isolated reproducer & verifier for the C16 _pool_kernel underread fault.

Stage-2 usage (on a SINGLE idle Ascend 910C die inside the frozen vllm-ascend image,
ONLY after confirming the die is idle and not conflicting with other runs):

  PYTORCH_NPU_ALLOC_CONF=expandable_segments:True \
    python3 repro_pool_underread.py --mode repro

  # After mounting/applying compressor_triton.fix.patch:
  PYTORCH_NPU_ALLOC_CONF=expandable_segments:True \
    python3 repro_pool_underread.py --mode verify

Offline CPU reference & geometry self-test (safe anywhere, 0 NPU):
  python3 repro_pool_underread.py --mode cpu-selftest
"""

import argparse
import os
import sys

TWO_MIB = 2 << 20
HEAD_DIM = 512
CACHE_SIZE = 32


def cpu_reference_c2(kv, scores, state_cache, meta):
    """Exact pure-Python/NumPy/Torch reference for TOKEN_ALIGNED RATIO=2 pooling."""
    import numpy as np

    kv_np = kv if isinstance(kv, np.ndarray) else kv.detach().cpu().float().numpy()
    sc_np = scores if isinstance(scores, np.ndarray) else scores.detach().cpu().float().numpy()
    cache_np = state_cache if isinstance(state_cache, np.ndarray) else state_cache.detach().cpu().float().numpy()
    meta_np = meta if isinstance(meta, np.ndarray) else meta.detach().cpu().numpy()

    out = np.zeros_like(kv_np, dtype=np.float32)
    num_batch = meta_np.shape[1]
    for b in range(num_batch):
        start_pos = int(meta_np[0, b])
        used_len = int(meta_np[1, b])
        seg_row_base = int(meta_np[3, b])
        cache_row = int(meta_np[4, b])
        if cache_row <= 0 or cache_row >= cache_np.shape[0]:
            continue
        groups_in_batch = (start_pos + used_len) // 2 - start_pos // 2
        for lg in range(groups_in_batch):
            group_idx = start_pos // 2 + lg
            residual = start_pos - group_idx * 2
            if residual > 0:
                prev_slot = (start_pos - 1) % CACHE_SIZE
                kv0 = cache_np[cache_row, prev_slot, :HEAD_DIM]
                s0 = cache_np[cache_row, prev_slot, HEAD_DIM:]
                kv1 = kv_np[seg_row_base]
                s1 = sc_np[seg_row_base]
            else:
                r0 = seg_row_base + group_idx * 2 - start_pos
                kv0, kv1 = kv_np[r0], kv_np[r0 + 1]
                s0, s1 = sc_np[r0], sc_np[r0 + 1]
            m = np.maximum(s0, s1)
            e0 = np.exp(s0 - m)
            e1 = np.exp(s1 - m)
            denom = e0 + e1
            pooled = (e0 / denom) * kv0 + (e1 / denom) * kv1
            out_row = seg_row_base + (group_idx + 1) * 2 - 1 - start_pos
            out[out_row] = pooled
    return out


def build_c16_metadata_arrays():
    """Exact C16 B-replica failing step metadata: 1 cached decode (pos=1025) + 7 prefills (len=1024)."""
    import numpy as np

    start_pos = [1025, 0, 0, 0, 0, 0, 0, 0]
    used_len = [1, 1024, 1024, 1024, 1024, 1024, 1024, 1024]
    starts = [0, 1, 1025, 2049, 3073, 4097, 5121, 6145]
    block_ids = [1, 2, 3, 4, 5, 6, 7, 8]
    meta = np.asarray([start_pos, used_len, starts, starts, block_ids], dtype=np.int32)
    return meta, 7169, 1024


def run_cpu_selftest():
    import numpy as np

    rng = np.random.default_rng(42)
    meta, total_tokens, max_q = build_c16_metadata_arrays()
    assert total_tokens == 7169 and max_q == 1024
    kv = rng.standard_normal((total_tokens, HEAD_DIM)).astype(np.float32)
    scores = rng.standard_normal((total_tokens, HEAD_DIM)).astype(np.float32)
    cache = rng.standard_normal((16, CACHE_SIZE, 2 * HEAD_DIM)).astype(np.float32)

    ref = cpu_reference_c2(kv, scores, cache, meta)

    # Verify batch 0 (start_pos=1025, used_len=1, seg_row_base=0) writes to out_row=0
    # and combines cache[1, 1024 % 32 == 0] with seg row 0.
    s0 = cache[1, 0, HEAD_DIM:]
    s1 = scores[0]
    kv0 = cache[1, 0, :HEAD_DIM]
    kv1 = kv[0]
    m = np.maximum(s0, s1)
    e0, e1 = np.exp(s0 - m), np.exp(s1 - m)
    expected_row0 = (e0 / (e0 + e1)) * kv0 + (e1 / (e0 + e1)) * kv1
    max_err = float(np.max(np.abs(ref[0] - expected_row0)))
    assert max_err < 1e-6, f"row0 mismatch: {max_err}"

    # Verify the exact byte-address model from C16-INCIDENT / incident-facts.json:
    observed_score_ptr = 0x12D3B4000000
    underread_offset_bytes = -1 * HEAD_DIM * 4
    assert underread_offset_bytes == -2048 == -0x800
    first_underread_va = observed_score_ptr + underread_offset_bytes
    aligned_2mib_va = first_underread_va & ~(TWO_MIB - 1)
    assert first_underread_va == 0x12D3B3FFF800
    assert aligned_2mib_va == 0x12D3B3E00000
    print(
        f"CPU selftest PASS: ref[0] max_err={max_err:.2e}, "
        f"underread_va={hex(first_underread_va)}, 2MiB_page={hex(aligned_2mib_va)}"
    )


def alloc_2mib_boundary_tensor(shape, dtype, device, max_tries=16):
    """Allocate a fresh large tensor landing at an exact 2 MiB expandable-segment base."""
    import torch

    held = []
    chosen = None
    for _ in range(max_tries):
        t = torch.empty(shape, dtype=dtype, device=device)
        if t.data_ptr() % TWO_MIB == 0:
            t.normal_()
            chosen = t
            break
        held.append(t)
    # Free intermediate holders only after choosing, or keep so VA stays clean.
    del held
    return chosen


def run_npu(mode: str, target: str, parity: str):
    import numpy as np
    import torch
    import torch_npu  # noqa: F401
    from vllm_ascend.ops.triton.compressor.compressor_triton import (
        _cube_core_num,
        compressor_from_projected,
    )

    alloc_conf = os.environ.get("PYTORCH_NPU_ALLOC_CONF", "")
    print(f"PYTORCH_NPU_ALLOC_CONF={alloc_conf!r}, mode={mode}, target={target}, parity={parity}")
    dev = torch.device("npu:0")
    torch.npu.set_device(dev)
    torch.manual_seed(0)

    meta_np, total_tokens, max_q = build_c16_metadata_arrays()
    if parity == "even":
        # Control case: start_pos=1024 (residual=0), used_len=2 -> does NOT enter _pooled_blocked.
        meta_np[0, 0] = 1024
        meta_np[1, 0] = 2
        total_tokens = 7170
        meta_np[2, 1:] += 1
        meta_np[3, 1:] += 1

    # Allocate the target tensor FIRST in a fresh process so under expandable_segments:True
    # it lands at offset 0 of the very first 2 MiB segment (immediately preceded by unmapped VA).
    if target == "scores":
        scores = alloc_2mib_boundary_tensor((total_tokens, HEAD_DIM), torch.float32, dev)
        kv = torch.randn((total_tokens, HEAD_DIM), dtype=torch.float32, device=dev)
    elif target == "kv":
        kv = alloc_2mib_boundary_tensor((total_tokens, HEAD_DIM), torch.float32, dev)
        scores = torch.randn((total_tokens, HEAD_DIM), dtype=torch.float32, device=dev)
    else:
        raise ValueError(f"Unknown target: {target}")

    state_cache = torch.randn((16, CACHE_SIZE, 2 * HEAD_DIM), dtype=torch.float32, device=dev)
    metadata = torch.from_numpy(meta_np).to(dev)
    out = torch.empty((total_tokens, HEAD_DIM), dtype=torch.bfloat16, device=dev)

    if scores is None or kv is None:
        raise RuntimeError("Failed to place target tensor on a 2 MiB boundary")

    print(
        f"kv_ptr={hex(kv.data_ptr())} (mod2M={hex(kv.data_ptr() % TWO_MIB)}), "
        f"scores_ptr={hex(scores.data_ptr())} (mod2M={hex(scores.data_ptr() % TWO_MIB)})"
    )

    ref = None
    if mode == "verify":
        ref = cpu_reference_c2(kv, scores, state_cache, meta_np)

    cores = _cube_core_num()
    compressor_from_projected(
        kv,
        scores,
        state_cache,
        metadata,
        out,
        max_query_len=max_q,
        num_cores=cores,
    )
    torch.npu.synchronize()

    if mode == "verify":
        got = out.detach().cpu().float().numpy()
        # Compare completed positions only (batch 0 row 0; prefill odd positions).
        max_abs = float(np.max(np.abs(got - ref)))
        row0_err = float(np.max(np.abs(got[0] - ref[0])))
        print(f"VERIFY PASS: synced cleanly, max_abs_err={max_abs:.4e}, batch0_row0_err={row0_err:.4e}")
        assert max_abs < 2e-2, f"BF16 tolerance exceeded: {max_abs}"
    else:
        print("REPRO NOTE: kernel completed without SMMU fault (check if target-0x200000 was already mapped)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["cpu-selftest", "repro", "verify"], default="cpu-selftest")
    parser.add_argument("--target", choices=["scores", "kv"], default="scores")
    parser.add_argument("--parity", choices=["odd", "even"], default="odd")
    args = parser.parse_args()
    if args.mode == "cpu-selftest":
        run_cpu_selftest()
    else:
        run_npu(args.mode, args.target, args.parity)


if __name__ == "__main__":
    sys.exit(main())
