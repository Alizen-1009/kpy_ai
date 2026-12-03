"""910C deployment, exact-CID handoff and recovery for the paired run."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
VOL = Path("/root/syf/data_yf")
UUID = "3200034b-d91e-41a7-955c-a8382e4dd1b8"
BASE = VOL / "yuhao_vllm_ascend_repro_yh"
A_DIR = BASE / "runs_yh/colocated-a-20261201"
A_CID = "ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3"
IMAGE = "sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef"
DIGEST = "sha256:16a57b897a2f475f85b0e90df1644c9870c2418b368b2adf447c5173eae211c3"
HISTORY = "dspark-fix-20261122T012300Z"
DOC = Path("docs/evidence/ascend910c/vllm-reproduction")
MAP = DOC / "launch/runtime-map.json"
MANIFEST = DOC / "p0-asset-inventory/public/model-files.json"
SCRIPTS = Path("scripts/vllm_ascend_repro")
MODEL = BASE / "model"
PORT = 18563
CONTROL = 28563
BUCKETS = [1, 2, 4, 8, 16, 32]
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
METRICS = ("num_requests_running", "num_requests_waiting", "generation_tokens_total")


def run(*args):
    return subprocess.check_output([str(a) for a in args], text=True).strip()


def require(test, message):
    if not test:
        raise RuntimeError(message)


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    with path.open("x") as f:
        if isinstance(data, str):
            f.write(data.rstrip() + "\n")
        else:
            json.dump(data, f, indent=2)
            f.write("\n")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mount():
    require(ROOT.parent == BASE / "runs_yh" and ROOT.name == "colocated-dspark-20261202",
            f"unexpected run path {ROOT}")
    source, target, fstype, uuid, options = run(
        "findmnt", "-n", "-T", ROOT, "-o", "SOURCE,TARGET,FSTYPE,UUID,OPTIONS").split()
    require((target, fstype, uuid) == (str(VOL), "xfs", UUID)
            and "rw" in options.split(",") and ROOT.stat().st_dev == Path(source).stat().st_rdev,
            "data volume mismatch")
    return source, target, fstype, uuid, options


def inspect(cid):
    row = json.loads(run("docker", "inspect", "--type", "container", cid))[0]
    require(row["Id"] == cid and row["Image"] == IMAGE, "CID/image mismatch")
    return row


def selected(row):
    return {key: row[key] for key in ("Id", "Name", "Image", "State", "RestartCount", "Mounts")} | {
        "labels": row["Config"]["Labels"],
        "devices": row["HostConfig"]["Devices"],
        "log_config": row["HostConfig"]["LogConfig"],
    }


def http(port, path):
    with OPENER.open(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
        require(response.status == 200, f"{path}: HTTP {response.status}")
        return response.read().decode()


def service(port, name):
    http(port, "/health")
    models = json.loads(http(port, "/v1/models"))
    require([(m["id"], m["root"], m["max_model_len"]) for m in models["data"]]
            == [(name, str(MODEL), 8192)], f"model identity {models}")
    body = http(port, "/metrics")
    values = {}
    for key in METRICS:
        matches = re.findall(rf'^vllm:{key}\{{[^\n]+\}} (\S+)', body, re.M)
        require(len(matches) == 1, f"unexpected {key} series: {matches}")
        values[key] = float(matches[0])
    return {"models": models, "metrics": values}


def idle(port, name):
    first = service(port, name)
    time.sleep(3)
    second = service(port, name)
    require(first["metrics"] == second["metrics"] and
            all(second["metrics"][key] == 0 for key in METRICS[:2]), f"traffic present: {first}, {second}")
    require(not run("ss", "-Hnt", "state", "established", "sport", "=", f":{port}"),
            f"established connections on {port}")
    return [first, second]


def prepare(mode, attempt=None, coverage="expanded"):
    mount()
    require(coverage in ("expanded", "singleton"), "unknown capture coverage")
    candidate = ROOT / (attempt or mode)
    candidate.mkdir()
    history = BASE / "deployment_dspark_fix_yh"
    verified = BASE / "logs/recovery-3-20261121T200226Z"
    report = BASE / "quality-run" / HISTORY / "runtime-report.json"
    require(sha(history / MAP) == "736d70d457d092b72cb2e8eb89fc8ed8057ab0f2ff01a923c55dee765ff037d4", "K5 map drift")
    require(sha(report) == "a6f32eac6950b767c6e6fc821d3d9a7d43daa472bc7e2f864b98b93a67d50873", "runtime report drift")
    require(sha(A_DIR / "deployment" / MANIFEST) == "62e252b4a6d8eb23a89b0f2af65960d564711230bb1aba8b788e8936d5ed927c",
            "weight manifest drift")
    a = read(A_DIR / "deployment" / MAP)
    k = read(history / MAP)
    a_mounts = {m["destination"]: m for m in a["mounts"] if m["selected"]}
    k_mounts = {m["destination"]: m for m in k["mounts"] if m["selected"]}
    common = set(a_mounts) & set(k_mounts)
    require(len(a_mounts) == 11 and len(k_mounts) == 13 and len(common) == 11, "mount set drift")
    changes = [dest for dest in common if a_mounts[dest]["sha256"] != k_mounts[dest]["sha256"]]
    require(len(changes) == 1 and changes[0].endswith("/attention/dsa_v1.py"), f"unexpected common source changes {changes}")
    payload = candidate / "payload"
    historical_payload = BASE / "payload" / HISTORY
    source_mounts = k_mounts
    if mode == "spec0" and coverage == "singleton":
        # Reconstruct the exact historical A target sources for the matched control.
        source_mounts = a_mounts
        historical_payload = BASE / "payload/p1-20261121T203514Z-4f842308"
        k["mounts"] = a["mounts"]
    for entry in source_mounts.values():
        src = historical_payload / entry["source_relative_to_ref"]
        dst = payload / entry["source_relative_to_ref"]
        require(sha(src) == entry["sha256"], f"patch drift {src}")
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(src, dst)
        dst.chmod(0o444)
    dsa = payload / "patches/files/draft/dsa_v1.py"
    if mode != "spec0" or coverage != "singleton":
        require(sha(dsa) == "b7ace0e1b6f7fec381feedaafe14b1665fa63e61ebb61a1a88688a81c01d5a61",
                "historical diagnostic fix missing")

    # The paired deployments use identical rank-0 graph observation.
    audit = payload / "acl_graph.py"
    shutil.copyfile(ROOT / "acl_graph.py", audit)
    audit.chmod(0o444)
    k["mounts"].append(dict(source_relative_to_ref=audit.name,
        destination="/vllm-workspace/vllm-ascend/vllm_ascend/compilation/acl_graph.py",
        sha256=sha(audit), mode="ro", selected=True, classification="rank-0 graph observation"))
    env = dict(a["environment_whitelist"])
    # Retain the undispatched draft prerequisites in SPEC0 for config symmetry.
    env.update({key: value for key, value in k["environment_whitelist"].items()
                if key.startswith("DSPARK_") or key == "SP_TOKENS"})
    buckets = BUCKETS if coverage == "expanded" else [1]
    speculative = mode in ("k5", "k5-eager")
    draft_graph = mode == "k5"
    env.update(SPEC="1" if speculative else "0", DRAFT_GRAPH="1" if draft_graph else "0",
               SPEC_EAGER="0" if speculative else "1", VLLM_PORT=str(CONTROL),
               CAPTURE_SIZES=",".join(str(b * (6 if speculative else 1)) for b in buckets))
    if mode == "k5-eager":
        # The draft-specific gate preserves the target verification graphs.
        env["DSPARK_DRAFT_USE_CUDAGRAPH"] = "0"
        # The reference logs a draft-eager warning while this diagnostic counter
        # is positive. The counter is only decremented if token dumps are on.
        env["DSPARK_TOKEN_DUMP_STEPS"] = "0"
    env["EXTRA"] += " --cudagraph-metrics"
    k["environment_whitelist"] = env
    k["scope"] = f"paired {mode}: logical decode buckets {buckets}, TP8/EP8/DP1"
    code = candidate / "deployment"
    for name in ("launch.py", "container_gate.py", "download_assets.py", "reassemble_engram.py"):
        dest = code / SCRIPTS / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(history / SCRIPTS / name, dest)
    launch = code / SCRIPTS / "launch.py"
    require(sha(launch) == "55f6dfaa467be07a29cbebb28d7453e7a61c272dd3a830af7096d63206199a78",
            "pinned launch driver drift")
    (code / MAP).parent.mkdir(parents=True)
    (code / MANIFEST).parent.mkdir(parents=True)
    shutil.copyfile(history / MANIFEST, code / MANIFEST)
    shutil.copytree(history / MANIFEST.parent / "metadata", code / MANIFEST.parent / "metadata")
    require(sha(code / MANIFEST) == sha(A_DIR / "deployment" / MANIFEST), "released weight revisions differ")
    metadata = {}
    for row in read(code / MANIFEST):
        file = MODEL / row["Path"]
        if file.suffix == ".json" or file.name == "PARTS.sha256":
            metadata[row["Path"]] = sha(file)
            require(metadata[row["Path"]] == row["Sha256"], f"metadata drift {file}")
    save(candidate / "asset-metadata-hashes.json", metadata)
    save(code / MAP, k)
    save(candidate / "runtime-map.json", k)
    runtime = read(report)
    runtime["runtime_map_sha256"] = sha(code / MAP)
    runtime["note"] = "Historical import and image checks retained. New capture geometry and rank-0 logging need live validation."
    save(candidate / "runtime-report.json", runtime)
    argv = ["python3", "-B", str(launch), "--execute", "--run-dir", str(candidate / "runtime"),
            "--model", str(MODEL), "--payload-dir", str(payload), "--image-id", IMAGE,
            "--run-id", f"colocated-{candidate.name}-20261202", "--port", str(PORT),
            "--manifest", str(code / MANIFEST),
            "--verified-report", str(verified / "verified_report.json"),
            "--reassembly-report", str(verified / "reassembly.json"),
            "--runtime-report", str(candidate / "runtime-report.json")]
    save(candidate / "launcher-argv.json", argv)


def park():
    mount()
    row = inspect(A_CID)
    require(row["Config"]["Labels"]["run_id"] == "colocated-a-20261201" and
            row["State"]["Running"] and not row["State"]["OOMKilled"] and row["RestartCount"] == 0,
            "A identity or state changed")
    require(run("docker", "ps", "-q", "--no-trunc") == A_CID, "another running container")
    processes = run("ps", "-eo", "pid,comm,args").splitlines()
    benchmarks = [line for line in processes if re.search(
        r"^\s*\d+\s+(python[0-9.]*|bash)\s+.*(?:colocated_load\.py|run_colocated_stage\.sh)", line)]
    require(not benchmarks, f"another benchmark driver {benchmarks}")
    npu = run("npu-smi", "info")
    owners = re.findall(r"^\|\s*([0-7])\s+([01])\s*\|\s*(\d+)\s*\|", npu, re.M)
    require({(int(c), int(d)) for c, d, _ in owners} == {(c, d) for c in range(4, 8) for d in range(2)}
            and len(owners) == 8 and all(A_CID in Path(f"/proc/{p}/cgroup").read_text()
                                         for _, _, p in owners), "NPU owner mismatch")
    require(all("No running processes found in NPU " + str(c) in npu for c in range(4)), "other cards busy")
    require(all("OK" in line for line in npu.splitlines() if "Ascend910" in line), "NPU health")
    for port in (PORT, CONTROL):
        require(not run("ss", "-Hlnt", "sport", "=", f":{port}"), f"port {port} in use")
    image = json.loads(run("docker", "image", "inspect", IMAGE))[0]
    require(image["Architecture"] == "arm64" and any(line.endswith("@" + DIGEST) for line in image["RepoDigests"]),
            "image digest mismatch")
    for entry in row["Mounts"]:
        require(Path(entry["Source"]).exists(), f"A recovery mount missing {entry['Source']}")
    for entry in read(A_DIR / "deployment" / MAP)["mounts"]:
        if entry["selected"]:
            actual = next(m for m in row["Mounts"] if m["Destination"] == entry["destination"])
            require(not actual["RW"] and sha(Path(actual["Source"])) == entry["sha256"], "A recovery patch drift")
    before = idle(18561, "colocated-a")
    save(ROOT / "preflight.json", dict(mount=mount(), a=selected(row), a_idle=before, npu=npu,
        disk=run("df", "-h", ROOT, "/", run("docker", "info", "-f", "{{.DockerRootDir}}")),
        ram=run("free", "-h"), image={"id": IMAGE, "digests": image["RepoDigests"]},
        restoration=["docker", "start", A_CID], clock=run("date", "-Is")))
    require(inspect(A_CID)["State"]["Pid"] == row["State"]["Pid"], "A changed during inspection")
    run("docker", "stop", "-t", "45", A_CID)
    save(ROOT / "a-stopped.json", selected(inspect(A_CID)))


def start(candidate):
    mount()
    require(not run("docker", "ps", "-q"), "another active container")
    for port in (PORT, CONTROL):
        require(not run("ss", "-Hlnt", "sport", "=", f":{port}"), f"port {port} in use")
    avail = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1])
    require(avail > 768 * 1024**2, f"insufficient host available RAM {avail} KiB")
    require(shutil.disk_usage(ROOT).free > 100 * 1024**3, "data disk space")
    require(shutil.disk_usage(run("docker", "info", "-f", "{{.DockerRootDir}}")).free > 10 * 1024**3,
            "Docker storage space")
    # The pinned launcher repeats the live die/process gate before creation and start.
    save(candidate / "before-start.txt", run("date", "-Is") + "\n" + run("free", "-h") + "\n" + run("npu-smi", "info"))
    with (candidate / "launch.log").open("x") as out:
        subprocess.run(read(candidate / "launcher-argv.json"), check=True, stdout=out, stderr=subprocess.STDOUT)
    return find_cid(candidate)


def find_cid(candidate):
    path = candidate / "runtime/container.cid"
    if not path.is_file():
        return None
    cid = path.read_text().strip()
    require(re.fullmatch(r"[a-f0-9]{64}", cid) and cid != A_CID, "invalid candidate CID")
    row = inspect(cid)
    labels = row["Config"]["Labels"]
    require(labels["owner"] == "yuhao-vllm-repro" and labels["run_id"] == f"colocated-{candidate.name}-20261202",
            "candidate ownership mismatch")
    return cid


def restore():
    mount()
    row = inspect(A_CID)
    require(row["Config"]["Labels"]["run_id"] == "colocated-a-20261201", "foreign A")
    if not row["State"]["Running"]:
        require(not run("docker", "ps", "-q"), "another active container prevents restoring A")
        # Use the same pinned eight-die gate as the fresh launch.
        sys.path.insert(0, str(ROOT / "k5/deployment" / SCRIPTS))
        from launch import check_npu
        check_npu(run("npu-smi", "info"))
        run("docker", "start", A_CID)
    return A_CID


if __name__ == "__main__":
    os.umask(0o077)
    command, *args = sys.argv[1:]
    if command == "prepare":
        prepare(*args)
    elif command == "park":
        park()
    elif command == "start":
        print(start(ROOT / args[0]), flush=True)
    elif command == "restore":
        print(restore(), flush=True)
    else:
        raise SystemExit("unknown deploy action")
