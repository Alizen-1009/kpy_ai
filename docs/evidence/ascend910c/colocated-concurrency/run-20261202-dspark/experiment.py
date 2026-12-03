"""Drive one active TP8 instance at a time and preserve all stage evidence."""
import ast
from collections import Counter
import datetime as dt
import gzip
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import time
import traceback

import deploy as d
from colocated_load import delta

ROUNDS = "spec_decode_num_drafts_total"
PROPOSED = "spec_decode_num_draft_tokens_total"
ACCEPTED = "spec_decode_num_accepted_tokens_total"
BY_POS = "spec_decode_num_accepted_tokens_per_pos_total"
FATAL = re.compile(
    r"EngineDeadError|EngineCore failed to start|Engine core encountered an issue|"
    r"(?<!\d)(507035|507011|207008)(?!\d)|_pool_kernel.*(?:fail|fault)|"
    r"OutOfMemoryError|NPU out of memory|DYNSPEC-DIAG.*行数不一致|"
    r"failed to (?:capture|replay)|dspark-force-eager", re.I
)


def iso(seconds=None):
    when = time.time() if seconds is None else seconds
    return dt.datetime.fromtimestamp(when, dt.timezone.utc).isoformat()


def logs(cid, since=None, tail=None):
    args = ["docker", "logs", "--timestamps"]
    if since:
        args += ["--since", since]
    if tail:
        args += ["--tail", str(tail)]
    return subprocess.run([*args, cid], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, check=True).stdout


def compressed(path, body):
    with gzip.open(path, "xt", compresslevel=4) as f:
        f.write(body)


def ready(candidate, cid, arm):
    name = f"colocated-{candidate.name}-20261202"
    for _ in range(180):
        status = d.inspect(cid)
        if not status["State"]["Running"] or FATAL.search(logs(cid, tail=130)):
            raise RuntimeError("candidate startup failed (inspect and engine log retained)")
        try:
            server = d.service(d.PORT, name)
        except (OSError, RuntimeError):
            time.sleep(10)
            continue
        break
    else:
        raise RuntimeError("candidate startup deadline")
    d.save(candidate / "ready.json", {"observed_at": iso(), "service": server, "inspect": d.selected(status)})
    d.save(candidate / "metrics-ready.txt", d.http(d.PORT, "/metrics"))
    capture = logs(cid)
    compressed(candidate / "startup-engine.log.gz", capture)
    cap_lines = [line for line in capture.splitlines() if "RUN_GRAPH_CAPTURE" in line]
    d.save(candidate / "capture-lines.txt", "\n".join(cap_lines))
    expected_roles = ["target", "draft"] if arm == "k5" else ["target"]
    configured = d.read(candidate / "runtime-map.json")["environment_whitelist"]["CAPTURE_SIZES"]
    expected_buckets = [int(size) // (6 if arm.startswith("k5") else 1) for size in configured.split(",")]
    for role in expected_roles:
        completed = sorted(int(match[1]) for line in cap_lines
                           if (match := re.search(rf"role={role} .*num_reqs=(\d+)", line)))
        d.require(completed == expected_buckets, f"{role} actual capture batches {completed}")
    if arm.startswith("k5"):
        d.require(re.search(r"SpeculativeConfig\(method='dspark'.*num_spec_tokens=5\)", capture),
                  "effective DSpark K5 engine config missing")
        if arm == "k5":
            d.require("[dspark-capture-audit]" in capture, "draft capture metadata unobserved")
        else:
            d.require("Wrapping draft model with ACLGraphWrapper" not in capture
                      and not any("role=draft" in line for line in cap_lines),
                      "draft graph execution unexpectedly enabled")
            d.require("Loading draft model: method=dspark" in capture, "draft load missing")
    else:
        d.require("speculative_config=None" in capture, "SPEC0 engine config missing")
    destinations = [row["Destination"] for row in status["Mounts"] if row["Destination"].endswith(".py")]
    relevant = [p for p in destinations if p.endswith(("/acl_graph.py", "/dsa_v1.py",
                                                       "/dspark_proposer.py", "/llm_base_proposer.py"))]
    d.save(candidate / "live-source-sha256.txt", d.run("docker", "exec", cid, "sha256sum", *sorted(relevant)))
    d.save(candidate / "runtime-versions.txt", d.run("docker", "exec", cid, "bash", "-lc",
        'python -V; git -C /vllm-workspace/vllm rev-parse HEAD; '
        'git -C /vllm-workspace/vllm-ascend rev-parse HEAD; '
        'python -c "from importlib.metadata import version; print({n:version(n) for n in '
        "('vllm','vllm-ascend','torch','torch-npu')})\""))
    d.save(candidate / "ready-npu.txt", d.run("npu-smi", "info"))
    return name


def graph_samples(log):
    by_role = {"target": [], "draft": []}
    for line in log.splitlines():
        match = re.search(r"RUN_GRAPH_COUNTS role=(target|draft) (\{.*\})", line)
        if match:
            timestamp = dt.datetime.fromisoformat(line.split()[0].replace("Z", "+00:00")).timestamp()
            by_role[match[1]].append((timestamp, ast.literal_eval(match[2])))
    return by_role


def graph_window(samples, start, end):
    inside = [(t, counts) for t, counts in samples if start <= t <= end]
    if len(inside) < 2:
        return {"samples_in_window": len(inside)}
    t0, before = inside[0]
    t1, after = inside[-1]
    diff = {key: value - before.get(key, 0) for key, value in after.items()}
    d.require(all(n >= 0 for n in diff.values()), "graph counter reset")
    return {
        "samples_in_window": len(inside),
        "observed_segment": [iso(t0), iso(t1)],
        "observed_seconds": t1 - t0,
        "replay_by_tokens": {str(bucket): n for (kind, _, bucket), n in diff.items() if kind == "replay" and n},
        "direct_by_mode": {mode: n for (kind, mode, _), n in diff.items() if kind == "direct" and n},
    }


def summarize(directory, log, arm, expected_rounds, singleton_expected):
    summary = d.read(directory / "summary.json")
    observations = []
    issues = []
    if summary["status"] != "complete":
        issues.append(summary.get("error", "incomplete client"))
    if len(summary["repeats"]) != expected_rounds:
        issues.append("repeat count incomplete")
    samples = graph_samples(log)
    for repeat in summary["repeats"]:
        if "steady" not in repeat:
            continue
        steady = repeat["steady"]
        before, after = steady["start_samples"][0], steady["end_samples"][0]
        start, end = (summary["client_origin_unix_s"] + steady[k] for k in ("start_s", "end_s"))
        graph = {role: graph_window(vals, start, end) for role, vals in samples.items() if vals}
        obs = dict(repeat=repeat["repeat"], window=[iso(start), iso(end)], graph=graph)
        evidence = [delta(before, after, key) for key in (ROUNDS, PROPOSED, ACCEPTED, BY_POS)]
        if arm.startswith("k5"):
            rounds, proposed, accepted, by_pos = evidence
            if None in evidence or not 0 < accepted <= proposed <= rounds * 5 or by_pos != accepted:
                issues.append(f"invalid speculation counters repeat {repeat['repeat']}: {evidence}")
            else:
                target = steady["generation_deltas"][0]
                obs["speculation"] = dict(rounds=rounds, proposed=proposed, accepted=accepted,
                    accepted_per_round=accepted/rounds, conventional_accept_length=1+accepted/rounds,
                    acceptance_rate=accepted/proposed, proposed_per_round=proposed/rounds,
                    target_output=target, target_minus_rounds_and_accepted=target-rounds-accepted)
                if 1 + accepted / rounds < 1.3:
                    issues.append(f"acceptance length below historical smoke guard: {1 + accepted / rounds:.6f}")
                if proposed / rounds < 4.95:
                    issues.append(f"mean proposals below fixed-K5 envelope: {proposed / rounds:.6f}")
        elif any(evidence):
            issues.append(f"unexpected SPEC0 draft counter movement: {evidence}")
        for role in (("target", "draft") if arm == "k5" else ("target",)):
            if singleton_expected and int(directory.name[1:]) > 1:
                if not graph.get(role, {}).get("direct_by_mode"):
                    issues.append(f"{role} expected direct path missing at C>1, repeat {repeat['repeat']}")
            elif not graph.get(role, {}).get("replay_by_tokens"):
                issues.append(f"{role} replay absent from observed steady segment, repeat {repeat['repeat']}")
        if arm.startswith("k5-eager") and graph.get("draft", {}).get("replay_by_tokens"):
            issues.append(f"draft replay unexpected in explicit eager arm, repeat {repeat['repeat']}")
        observations.append(obs)
    d.save(directory / "paired-observations.json", dict(issues=issues, rounds=observations))
    d.require(not issues, f"steady validation failed: {issues}")


def host_sample(cid):
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        name, _, value = line.partition(":")
        if name in {"MemAvailable", "Mlocked", "Shmem"}:
            mem[name + "_kib"] = int(value.split()[0])
    npu = d.run("timeout", "10", "npu-smi", "info")
    status = d.inspect(cid)["State"]
    return dict(observed_at=iso(), pid=status["Pid"], running=status["Running"],
                oom_killed=status["OOMKilled"], mem=mem, npu=npu)


def stage(candidate, cid, arm, name, mode, concurrency):
    parent = candidate / mode
    parent.mkdir(exist_ok=True)
    dirname = f"C{concurrency}"
    out = parent / dirname
    started = iso()
    d.save(parent / (dirname + "-ready.json"), d.idle(d.PORT, name))
    flags = ["--seconds", "60" if mode == "measure" else "15", "--round-timeout", "3600",
             "--request-timeout", "1200", "--drain-timeout", "1200"]
    argv = [sys.executable, str(d.ROOT / "colocated_load.py"), "--endpoint", f"http://127.0.0.1:{d.PORT}", name,
            "--mode", mode, "-c", str(concurrency), "--corpus", str(d.ROOT / "prompts.jsonl.gz"),
            "--out", str(out), *flags]
    d.save(parent / (dirname + "-argv.json"), argv)
    print(f"{started} {candidate.name} {mode} {dirname} START", flush=True)
    monitor_problem = None
    with (parent / (dirname + "-client.log")).open("x") as output, (parent / (dirname + "-host.jsonl")).open("x", buffering=1) as host:
        proc = subprocess.Popen(argv, stdout=output, stderr=subprocess.STDOUT)
        try:
            while proc.poll() is None:
                row = host_sample(cid)
                host.write(json.dumps(row) + "\n")
                d.require(row["running"] and not row["oom_killed"], "engine container stopped or OOM")
                d.require(row["mem"]["MemAvailable_kib"] > 96 * 1024**2, "Host MemAvailable below 96 GiB")
                latest = logs(cid, since=started, tail=140)
                fault = FATAL.search(latest)
                d.require(not fault, f"engine failure signature {fault.group() if fault else ''}")
                try:
                    proc.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    pass
        except Exception as exc:
            monitor_problem = repr(exc)
            # Allow already-returning application errors to land in the request log.
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    engine = logs(cid, since=started)
    compressed(parent / (dirname + "-engine.log.gz"), engine)
    d.save(parent / (dirname + "-exit.json"), {"start": started, "end": iso(), "exit_code": proc.returncode,
                                               "monitor_problem": monitor_problem})
    d.require(not monitor_problem and not FATAL.search(engine), f"engine incident {monitor_problem}")
    d.require(proc.returncode == 0, f"load client failed: {proc.returncode}")
    summarize(out, engine, arm, 3 if mode == "measure" else 1, candidate.name.endswith("-narrow"))
    print(f"{iso()} {candidate.name} {mode} {dirname} PASS", flush=True)


def stop(candidate, cid):
    original = d.inspect(cid)
    d.save(candidate / "pre-stop.json", d.selected(original))
    compressed(candidate / "engine.log.gz", logs(cid))
    if original["State"]["Running"]:
        d.run("docker", "stop", "-t", "45", cid)
    d.save(candidate / "post-stop.json", d.selected(d.inspect(cid)))
    d.save(candidate / "post-stop-npu.txt", d.run("npu-smi", "info"))
    for path in candidate.glob("*/*/metrics.jsonl"):
        with path.open("rb") as src, gzip.open(path.with_suffix(".jsonl.gz"), "xb", compresslevel=4) as dst:
            import shutil
            shutil.copyfileobj(src, dst)
        path.unlink()


def track(candidate, cid, arm, run_stages=True):
    try:
        name = ready(candidate, cid, arm)
        if run_stages:
            if arm.startswith("k5"):
                for c in (1, 2, 4, 8, 16, 32, 64):
                    stage(candidate, cid, arm, name, "pilot", c)
            for c in (1, 32, 64):
                stage(candidate, cid, arm, name, "measure", c)
        return True
    except Exception:
        trace = traceback.format_exc()
        d.save(candidate / "failure.txt", trace)
        print(trace, flush=True)
        return False


def recover():
    d.restore()
    for _ in range(150):
        try:
            state = d.idle(18561, "colocated-a")
        except (OSError, RuntimeError):
            time.sleep(10)
        else:
            d.save(d.ROOT / "a-restored.json", {"observed_at": iso(), "a": d.selected(d.inspect(d.A_CID)),
                   "idle": state, "npu": d.run("npu-smi", "info"), "ram": d.run("free", "-h"),
                   "disk": d.run("df", "-h", d.ROOT, "/"),
                   "experimental_listener": d.run("ss", "-Hlnt", "sport", "=", f":{d.PORT}"),
                   "experimental_control": d.run("ss", "-Hlnt", "sport", "=", f":{d.CONTROL}"),
                   "containers": d.run("docker", "ps", "--no-trunc", "--format", "{{.ID}} {{.Names}} {{.Status}}")})
            return
    raise RuntimeError("A failed to recover before deadline")


if __name__ == "__main__":
    os.umask(0o077)
    d.mount()
    action, *args = sys.argv[1:]
    if action == "track":
        name = args[0]
        candidate = d.ROOT / name
        arm = name
        cid = d.find_cid(candidate) or d.start(candidate)
        if not track(candidate, cid, arm):
            sys.exit(1)
    elif action == "stop":
        candidate = d.ROOT / args[0]
        stop(candidate, d.find_cid(candidate))
    elif action == "recover":
        recover()
    else:
        raise SystemExit("unknown experiment action")
