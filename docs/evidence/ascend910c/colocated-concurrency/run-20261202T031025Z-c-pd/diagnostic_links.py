"""Summarize only hash-verified real cache transfers on a common host monotonic clock."""
import csv
import hashlib
import json
import math
import re
from collections import defaultdict


def load(path):
    return json.loads(path.read_text())


def write_rows(path, rows):
    if rows:
        with path.open("w") as out:
            writer = csv.DictWriter(out, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def quantile(values, fraction):
    ordered = sorted(values)
    index = fraction * (len(ordered) - 1)
    lo, hi = math.floor(index), math.ceil(index)
    return ordered[lo] + (index - lo) * (ordered[hi] - ordered[lo])


def merged_ns(intervals):
    start, end = intervals[0]
    total = 0
    for a, b in intervals[1:]:
        if a > end:
            total += end - start
            start = a
        end = max(b, end)
    return total + end - start


def compare_controls(root, rows):
    dimensions = ("transfer", "placement", "budget", "decode_mode")
    indices = defaultdict(list)
    for row in rows:
        key = (row["generation"], row["workload_sha256"], row["request"],
               tuple(row[dim] for dim in dimensions))
        indices[key].append(row)
    pairs = []
    for first in rows:
        for dim, start, end in (("transfer", "whole-block", "layerwise"),
                                ("budget", 8192, 2048), ("decode_mode", "spec0", "k5")):
            if first[dim] != start:
                continue
            config = tuple(end if d == dim else first[d] for d in dimensions)
            key = (first["generation"], first["workload_sha256"], first["request"], config)
            for second in indices.get(key, []):
                if first["logical_bytes"] != second["logical_bytes"] or first["target_tokens"] != second["target_tokens"]:
                    continue
                pair = dict(dimension=dim, first_value=start, second_value=end, first_scenario=first["scenario"],
                            second_scenario=second["scenario"], generation=first["generation"], request=first["request"],
                            workload_sha256=first["workload_sha256"], input_tokens=first["input_tokens"],
                            target_tokens=first["target_tokens"], verified_logical_bytes=first["logical_bytes"])
                for field in ("exact_output", "first_difference", "wire_bytes", "wire_span_ms", "union_ms", "active_GBs",
                              "p_confirmed_prompt_ranges", "d_confirmed_prompt_ranges", "p_queue_ms", "p_scheduled_to_first_token_ms",
                              "d_queue_minus_p_and_wire_ms", "d_decode_ms", "d_tpot_ms", "engine_first_queue_to_d_first_token_ms",
                              "engine_first_queue_to_d_last_token_ms"):
                    pair["first_"+field] = first[field]
                    pair["second_"+field] = second[field]
                pairs.append(pair)
    write_rows(root/"verified-diagnostic-comparisons.csv", pairs)
    return len(pairs)


def measure(root):
    rows = []
    index = defaultdict(dict)
    inputs = sorted([*root.glob("*/accept/*/cache-byte-accounting.json"),
                     *root.glob("*/4096x256/oracle/*/cache-byte-accounting.json")])
    for inp in inputs:
        path = inp.parent
        stage = path.relative_to(root).parts[0]
        cfg = re.fullmatch(r"(t|ly)(\d+)b(\d+)(?:-r\d+)?-(split|interleave)-p(\d+)-d(spec0|k5)", stage)
        if cfg is None or cfg[3] != cfg[5]:
            raise ValueError(("unrecognized deployment", stage))
        needed = ["transfers.json", "verified-pages.json", "request-stats.json", "output-comparison.json"]
        if any(not (path / f).is_file() for f in needed):
            continue
        transfers, pages, stats, output = [load(path / f) for f in needed]
        if sorted(r["rank"] for r in transfers) != list(range(8)) or {r["rank"] for r in pages} != set(range(8)):
            raise ValueError(("incomplete rank receipts or content hashes", path))
        sizes = load(inp)
        total = sum(sum(r["bytes_by_target_group"]) for r in transfers)
        if total != sizes["all_rank_wire_bytes"] or sum(r["bytes"] for r in pages) != sizes["all_rank_logical_bytes"]:
            raise ValueError(("content or wire byte count differs", path))
        send = []
        rank_duration = []
        early = []
        for r in transfers:
            layers = r.get("layers")
            if layers:
                if [l[0] for l in layers] != list(range(40)):
                    raise ValueError(("missing hardware layer", path))
                intervals = [(l[2], l[3]) for l in layers]
                early.append(sum(l[5] for l in layers if l[3] < layers[-1][1]))
            else:
                intervals = [(r["sync_start_ns"], r["sync_end_ns"])]
            if any(b <= a for a, b in intervals):
                raise ValueError(("nonpositive completed interval", path))
            send.extend(intervals)
            rank_duration.append(merged_ns(sorted(intervals)))
        send.sort()
        wall = max(b for _, b in send) - send[0][0]
        active = merged_ns(send)
        pw, dw = stats["p"]["finished"][0], stats["d"]["finished"][0]
        request = load(path / "monolithic-request.json")
        workload = {k:v for k,v in request.items() if k not in ("model", "request_id")}
        workload_sha = hashlib.sha256(json.dumps(workload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        first_queue = min(pw["queued_s"], dw["queued_s"])
        producer = (round(pw["queued_s"] * 1e9), round(pw["first_token_s"] * 1e9))
        d_queued, d_scheduled = (round(dw[k] * 1e9) for k in ("queued_s", "scheduled_s"))
        clipped = [(max(start, d_queued), min(end, d_scheduled)) for start, end in [*send, producer]
                   if max(start, d_queued) < min(end, d_scheduled)]
        overlapping_ns = merged_ns(sorted(clipped)) if clipped else 0
        work = load(path / "prompt-work.json") if (path / "prompt-work.json").is_file() else {}
        ranges = {k: " ".join(f"[{event['start']},{event['end']})" for event in events)
                  for k, events in work.items()}
        role = "layerwise" if cfg[1] == "ly" else "whole-block"
        row = dict(scenario=stage, generation=int(cfg[2]), transfer=role, placement=cfg[4],
                   budget=int(cfg[5]), decode_mode=cfg[6], request=path.name, input_tokens=sizes["prefix_tokens"]+1,
                   workload_sha256=workload_sha,reference_model=request["model"],
                   target_tokens=output["pd_token_count"], exact_output=output["token_ids_equal"] and output["text_equal"],
                   first_difference=output["first_different_index"], verified_pages=len(pages),
                   logical_bytes=sizes["all_rank_logical_bytes"], wire_bytes=total, wire_span_ms=wall*1e-6,
                   wire_span_GBs=total/wall, union_ms=active*1e-6, active_GBs=total/active,
                   rank_active_p50_ms=quantile(rank_duration,.5)*1e-6, rank_active_p95_ms=quantile(rank_duration,.95)*1e-6,
                   completed_device_transfers=len(send), bytes_before_final_layer_submit=sum(early) if early else None,
                   ranks_before_final_layer_submit=sum(v>0 for v in early) if early else None,
                   p_queue_ms=pw["queue_s"]*1000,p_scheduled_to_first_token_ms=pw["prefill_s"]*1000,
                   d_queue_ms=dw["queue_s"]*1000,d_schedule_to_first_token_ms=dw["prefill_s"]*1000,
                   d_decode_ms=dw["decode_s"]*1000,d_tpot_ms=dw["tpot_s"]*1000,
                   p_confirmed_prompt_ranges=ranges.get("p"),d_confirmed_prompt_ranges=ranges.get("d"),
                   d_queue_minus_p_and_wire_ms=max(0, dw["queue_s"]*1000-overlapping_ns*1e-6),
                   engine_first_queue_to_d_first_token_ms=(dw["first_token_s"]-first_queue)*1000,
                   engine_first_queue_to_d_last_token_ms=(dw["last_token_s"]-first_queue)*1000)
        rows.append(row)
        index[(row["generation"],role,row["budget"],cfg[6],path.name)][cfg[4]] = row
    write_rows(root/"verified-transfer-diagnostics.csv", rows)
    pairs = []
    for (generation, role, budget, mode, request), group in index.items():
        if set(group) != {"split","interleave"}:
            continue
        a, b = group["split"], group["interleave"]
        if (a["workload_sha256"],a["wire_bytes"],a["logical_bytes"],a["target_tokens"]) != (b["workload_sha256"],b["wire_bytes"],b["logical_bytes"],b["target_tokens"]):
            continue
        pairs.append(dict(generation=generation, transfer=role, budget=budget, decode_mode=mode, request=request,
                          split=a["scenario"], interleaved=b["scenario"], logical_bytes=a["logical_bytes"],
                          wire_bytes=a["wire_bytes"], split_exact=a["exact_output"], interleaved_exact=b["exact_output"],
                          split_span_ms=a["wire_span_ms"], interleaved_span_ms=b["wire_span_ms"],
                          split_GBs=a["wire_span_GBs"], interleaved_GBs=b["wire_span_GBs"],
                          split_active_ms=a["union_ms"], interleaved_active_ms=b["union_ms"],
                          split_early_bytes=a["bytes_before_final_layer_submit"], interleaved_early_bytes=b["bytes_before_final_layer_submit"]))
    write_rows(root/"verified-placement-diagnostics.csv", pairs)
    return len(rows), len(pairs), compare_controls(root, rows)
