#!/usr/bin/env python3
"""Verify the preserved CANN archive and recover the relevant launch coordinates."""

import ast
import gzip
import hashlib
import json
import re
import struct
import tarfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN = ROOT.parent / "run-20261201"
B = RUN / "deployment-B"


def read_log(path):
    with gzip.open(path, "rt", errors="replace") as stream:
        return stream.read().splitlines()


def main():
    postmortem = json.loads((B / "postmortem.json").read_text())
    expected = {entry["path"]: entry for entry in postmortem["CANN_log_files"]}
    launches = []
    inventory = []
    archive_hash_errors = []
    with tarfile.open(B / "B-cann-logs.tar.gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            raw = archive.extractfile(member).read()
            entry = expected.pop(member.name)
            if len(raw) != entry["bytes"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                archive_hash_errors.append(member.name)
            log = raw.decode(errors="replace")
            inventory.append((member.name, len(log.splitlines())))
            if "fault kernel_name=_pool_kernel" not in log:
                continue
            fault = re.search(
                r"device_id=(\d+), stream_id=(\d+), report_stream_id=\d+, task_id=(\d+).*?"
                r"fault kernel_name=_pool_kernel.*?hash=(\d+)", log
            )
            packed = re.search(r"args\(0 to 12\) after execute:([^\n]+)", log)[1]
            words = [int(value.strip(), 0) for value in packed.rstrip(".").split(",")]
            pc = re.search(r"pc start: (0x[0-9a-f]+), current: (0x[0-9a-f]+)", log)
            launches.append({
                "die_stream_task_hash": list(map(int, fault.groups())),
                "args": [hex(word) for word in words],
                "packed_tail_u32": struct.unpack("<6I", struct.pack("<3Q", *words[-3:])),
                "smmu_fault": "Get isSmmuFault is 1" in log,
                "pc_delta": hex(int(pc[2], 16) - int(pc[1], 16)),
            })
    assert not expected and not archive_hash_errors
    assert len(launches) == 8
    assert len({tuple(launch["args"]) for launch in launches}) == 1
    args = list(map(lambda value: int(value, 16), launches[0]["args"]))
    assert args[3] == args[7] and args[9] - args[8] == 4 * 8 * 4
    assert launches[0]["packed_tail_u32"] == (4096, 512, 8, 20, 1, 1)
    source = ROOT / "source/image/compressor_triton.py"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == postmortem["source_sha256"]
    engine = read_log(B / "B-engine.log.gz")
    dump, = (line for line in engine if "Dumping scheduler output for model execution" in line)
    fresh = [(int(n), ast.literal_eval(blocks), int(start)) for n, blocks, start in re.findall(
        r"prompt_token_ids_len=(\d+),.*?block_ids=(\(\[.*?\]\)),num_computed_tokens=(\d+)", dump
    )]
    cached = ast.literal_eval(re.search(r"new_block_ids=\[None\],num_computed_tokens=(\[\d+\])", dump)[1])
    total = int(re.search(r"total_num_scheduled_tokens=(\d+)", dump)[1])
    assert len(fresh) == 7 and all(n == 1024 and start == 0 for n, _, start in fresh)
    assert cached == [1025] and total == 7169
    page_vas = sorted({int(value, 16) for value in re.findall(
        r"va=(0x[\da-f]+)", (B / "fault-kernel-journal.txt").read_text()
    )})
    score = args[5]
    first_row_underread = score - 512 * 4
    a_logs = {}
    for concurrent in (8, 16, 32):
        lines = read_log(RUN / f"sweep-A/A-measure-01/C{concurrent}-engine.log.gz")
        shapes = Counter()
        for line in lines:
            if "Worker_TP0_EP0" not in line:
                continue
            match = re.search(r"\[bneck\].*? n=(\d+) padded=(\d+)", line)
            if match and int(match[1]) > 1024:
                shapes[f"{match[1]}/{match[2]}"] += 1
        a_logs[concurrent] = {
            "lines": len(lines), "sampled_worker0_n_padded_gt_1024": shapes,
            "fault_markers": sum(bool(re.search(r"SchedulerOutput\(|_pool_kernel|507035", line)) for line in lines),
        }
    print(json.dumps({
        "archive_files_lines": inventory,
        "cann_launches": launches,
        "host_fault_reported_va": [hex(value) for value in page_vas],
        "modelled_score_first_row_underread": hex(first_row_underread),
        "modelled_2MiB_aligned_va": hex(first_row_underread & ~((2 << 20) - 1)),
        "engine_lines": len(engine),
        "cached_start_pos": cached[0],
        "total_scheduled": total,
        "fresh_block_group_lengths": [len(group) for group in fresh[0][1]],
        "scheduler_new_block_ids_in_all_groups_range": [
            min(block for _, groups, _ in fresh for group in groups for block in group),
            max(block for _, groups, _ in fresh for group in groups for block in group),
        ],
        "a_engine": a_logs,
    }, indent=2))


if __name__ == "__main__":
    main()
