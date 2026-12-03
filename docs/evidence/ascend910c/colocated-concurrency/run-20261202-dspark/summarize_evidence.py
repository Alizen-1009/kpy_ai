"""Read collected round artifacts and print Markdown tables plus a per-round CSV."""
import csv
import json
from pathlib import Path
import re
from statistics import median
import sys

FIELDS = ("arm", "concurrency", "repeat", "window_s", "success", "drained_success",
          "target_tokens", "target_tps", "ttft_p95_s", "elapsed_p95_s", "running_peak",
          "waiting_peak", "kv_peak_pct", "preemptions", "draft_rounds", "proposed",
          "accepted", "acceptance_rate", "accepted_per_round", "accept_length",
          "draft_proposed_per_round", "target_remainder", "target_replay",
          "target_direct", "draft_replay", "draft_direct")


def read(path):
    return json.loads(path.read_text())


def count(graph, field):
    return sum(graph[field].values()) if field in graph else None


def host_resources(path):
    snapshots = [json.loads(line) for line in path.read_text().splitlines()]
    hbm = []
    for sample in snapshots:
        for line in sample["npu"].splitlines():
            chip = re.match(r"^\|\s*[01]\s+(\d+)\s*\|[^|]+\|(.*)\|", line)
            if chip and 8 <= int(chip[1]) <= 15:
                memory = re.search(r"(\d+)\s*/\s*(\d+)\s*$", chip[2])
                if memory:
                    hbm.append(int(memory[1]))
    return len(snapshots), max(hbm), min(s["mem"]["MemAvailable_kib"] for s in snapshots) / 1024**2


def rounds(arm, point):
    folder = arm / "measure" / f"C{point}"
    if not (folder / "paired-observations.json").is_file():
        return []
    obs = read(folder / "paired-observations.json")
    result = read(folder / "summary.json")
    if obs["issues"] or result["status"] != "complete" or len(result["repeats"]) != 3:
        return []
    rows = []
    for run, audit in zip(result["repeats"], obs["rounds"], strict=True):
        steady = run["steady"]
        assert steady["source"] == "generation_counter", folder
        assert steady["common_inner_s"] >= 60 and steady["inner_successful"] >= 2 * point, folder
        peak = steady["sampled_peaks_by_endpoint"][0]
        completed = steady["completed"]
        spec = audit.get("speculation", {})
        graph = audit["graph"]
        rows.append(dict(arm=arm.name, concurrency=point, repeat=run["repeat"],
                         window_s=steady["common_inner_s"], success=steady["inner_successful"],
                         drained_success=run["drained_all"]["successful"],
                         target_tokens=steady["generation_deltas"][0], target_tps=steady["tok_s"],
                         ttft_p95_s=completed["success_ttft_s"]["p95"],
                         elapsed_p95_s=completed["success_elapsed_s"]["p95"],
                         running_peak=peak["num_requests_running"],
                         waiting_peak=peak["num_requests_waiting"],
                         kv_peak_pct=100 * peak.get("kv_cache_usage_perc", peak.get("gpu_cache_usage_perc")),
                         preemptions=steady["preemption_deltas"][0],
                         draft_rounds=spec.get("rounds"), proposed=spec.get("proposed"), accepted=spec.get("accepted"),
                         acceptance_rate=spec.get("acceptance_rate"), accepted_per_round=spec.get("accepted_per_round"),
                         accept_length=spec.get("conventional_accept_length"), draft_proposed_per_round=spec.get("proposed_per_round"),
                         target_remainder=spec.get("target_minus_rounds_and_accepted"),
                         target_replay=count(graph["target"], "replay_by_tokens"),
                         target_direct=count(graph["target"], "direct_by_mode") or 0,
                         draft_replay=count(graph.get("draft", {}), "replay_by_tokens"),
                         draft_direct=(count(graph["draft"], "direct_by_mode") or 0) if "draft" in graph else None))
    return rows


def table(root, spec0, k5):
    print("| 并发 | 配置 | Target tok/s | TTFT P95 (s) | 请求 P95 (s) | Running / waiting 峰 | KV 峰 | 接受率 | 平均接受长度 |")
    print("|---:|---|---:|---:|---:|---:|---:|---:|---:|")
    matching = []
    all_rows = []
    for c in (1, 32, 64):
        throughputs = []
        for name in (spec0, k5):
            rows = rounds(root / name, c)
            if not rows:
                print(f"| {c} | {name} | — | — | — | — | — | — | — |")
                continue
            all_rows.extend(rows)
            med = {key: median(r[key] for r in rows) for key in ("target_tps", "ttft_p95_s", "elapsed_p95_s")}
            rate, length = "—", "—"
            if rows[0]["draft_rounds"] is not None:
                proposed, accepted, n = (sum(r[key] for r in rows) for key in ("proposed", "accepted", "draft_rounds"))
                rate, length = f"{accepted / proposed:.2%}", f"{1 + accepted / n:.3f}"
            print(f"| {c} | {name} | {med['target_tps']:.2f} | {med['ttft_p95_s']:.2f} | {med['elapsed_p95_s']:.2f} | "
                  f"{max(r['running_peak'] for r in rows):g} / {max(r['waiting_peak'] for r in rows):g} | "
                  f"{max(r['kv_peak_pct'] for r in rows):.2f}% | {rate} | {length} |")
            throughputs.append(med["target_tps"])
        if len(throughputs) == 2:
            matching.append((c, throughputs[1] / throughputs[0] - 1))
    for c, change in matching:
        print(f"C{c}: target tok/s change {change:+.2%}")
    return all_rows


def evidence_table(root, rows):
    print("\n| 并发 | 配置 | FULL 回放 / NONE 直通 | HBM 采样峰 (MB/die) | Host MemAvailable 采样最低 (GiB) |")
    print("|---:|---|---:|---:|---:|")
    groups = sorted({(r["concurrency"], r["arm"]) for r in rows})
    for c, arm in groups:
        selected = [r for r in rows if r["arm"] == arm and r["concurrency"] == c]
        replay, direct = (sum(r[k] for r in selected) for k in ("target_replay", "target_direct"))
        samples, hbm, available = host_resources(root / arm / "measure" / f"C{c}-host.jsonl")
        print(f"| {c} | {arm} | {replay} / {direct} | {hbm} | {available:.2f} ({samples} 次) |")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    rows = table(root, *sys.argv[1:])
    evidence_table(root, rows)
    with (root / "rounds.csv").open("x") as f:
        output = csv.DictWriter(f, fieldnames=FIELDS)
        output.writeheader()
        output.writerows(rows)
