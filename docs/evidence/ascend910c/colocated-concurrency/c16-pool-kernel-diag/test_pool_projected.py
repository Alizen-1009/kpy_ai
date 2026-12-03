"""C2 pooling regression. Default: standard-library index checks. --npu: also test the Triton wrapper."""

import argparse
from itertools import accumulate


WIDTH, RING, PAGES = 512, 32, 9


def controls(decode_at, decode_pos, padded=False):
    used = [1024] * 7
    used.insert(decode_at, 1)
    start = [0] * 8
    start[decode_at] = decode_pos
    page = [8, 3, 7, 2, 5, 1, 4, 6]  # Synthetic physical pages, distinct from batch indices.
    if padded:
        used.append(0)
        start.append(0)
        page.append(0)
    base = list(accumulate([0, *used]))[:-1]
    return start, used, base, page


def check_indices(start, used, base, page):
    tokens = sum(used)
    groups = (max(used) + 1) // 2
    completions = set()
    for task in range(len(used) * groups):
        b, g = divmod(task, groups)
        s, u, q, p = start[b], used[b], base[b], page[b]
        if g >= (s + u) // 2 - s // 2 or not 0 < p < PAGES:
            continue
        first = 2 * (s // 2 + g)
        for pos in (first, first + 1):
            if pos < s:
                assert pos == s - 1
                last_elem = (p * RING + pos % RING) * (2 * WIDTH) + 2 * WIDTH - 1
                assert 0 <= last_elem < PAGES * RING * 2 * WIDTH
            else:
                assert q <= q + pos - s < q + u <= tokens
        row = q + first + 1 - s
        assert row not in completions
        completions.add(row)
    expected = {q + i for s, u, q in zip(start, used, base) for i in range(u) if (s + i) % 2}
    assert completions == expected
    assert tokens == 7169 and groups == 512
    assert len(completions) == 3584 + (max(start) % 2)

    # Independent streaming oracle: the last token at each physical slot wins.
    history = {(p, (s + i) % RING): q + i
               for s, u, q, p in zip(start, used, base, page) for i in range(u)}
    tail = {}
    for task in range(len(used) * RING):
        b, w = divmod(task, RING)
        count = min(used[b], RING)
        if w < count and 0 < page[b] < PAGES:
            i = used[b] - count + w
            key = (page[b], (start[b] + i) % RING)
            assert key not in tail
            tail[key] = base[b] + i
    assert len(tail) == 225 and tail == history


def check_triton(start, used, base, page):
    import torch
    import torch_npu  # noqa: F401 -- registers the NPU backend
    from vllm_ascend.ops.triton.compressor.compressor_triton import _cube_core_num, compressor_from_projected

    gen = torch.Generator().manual_seed(11)
    tokens = sum(used)
    kv = torch.randn(tokens, WIDTH, generator=gen)
    scores = torch.randn(tokens, WIDTH, generator=gen)
    initial = torch.randn(PAGES, RING, 2 * WIDTH, generator=gen)
    state = initial.clone()
    expected = torch.zeros(tokens, WIDTH, dtype=torch.bfloat16)
    # CPU reference in absolute token order, including the pre-step ring contents.
    for s, u, q, p in zip(start, used, base, page):
        for i in range(u):
            pos, row = s + i, q + i
            if pos % 2:
                prev = state[p, (pos - 1) % RING]
                logits = torch.stack((prev[WIDTH:], scores[row]))
                values = torch.stack((prev[:WIDTH], kv[row]))
                expected[row] = (logits.softmax(0) * values).sum(0)
            state[p, pos % RING] = torch.cat((kv[row], scores[row]))

    kv_dev, scores_dev, ring_dev = (x.to("npu") for x in (kv, scores, initial))
    meta = torch.tensor([start, used, base, base, page], dtype=torch.int32, device="npu")
    backing = torch.full((8192, WIDTH), -7, dtype=torch.bfloat16, device="npu")
    actual = compressor_from_projected(kv_dev, scores_dev, ring_dev, meta, backing[:tokens],
                                       max_query_len=max(used), num_cores=_cube_core_num())
    torch.npu.synchronize()
    torch.testing.assert_close(actual.cpu(), expected, rtol=0.008, atol=0.001)
    torch.testing.assert_close(ring_dev.cpu(), state, rtol=0, atol=0)  # Includes page zero.
    assert (backing[tokens:].cpu() == -7).all()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--npu", action="store_true")
    args = parser.parse_args()
    for at in range(8):
        for pos in (1024, 1025):
            for padded in (False, True):
                check_indices(*controls(at, pos, padded))
    print("32 CPU index cases passed")
    if args.npu:
        import torch

        torch.set_num_threads(1)
        for at, pos, padded in ((0, 1025, False), (7, 1025, False), (0, 1024, False), (0, 1025, True)):
            check_triton(*controls(at, pos, padded))
        print("4 NPU numerical and ring-state cases passed")
