"""Associate native HBM, host RAM and engine KV samples with each acceptance window."""
import csv
import gzip
import json
import re
from datetime import datetime


HBM = re.compile(r"^\|\s*\d+\s+(\d+)\s*\|\s*[\da-fA-F:.]+\s*\|\s*\d+\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*65536\s*\|", re.M)
KV = re.compile(r"GPU KV cache usage:\s*([\d.]+)%")

def epoch(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()

def native_usage(path):
    records = []
    if path.is_file():
        with gzip.open(path, "rt", errors="replace") as source:
            for line in source:
                match = KV.search(line)
                if match:
                    records.append((epoch(line.split()[0]), float(match[1])))
    return records

def summarize(root):
    logs = {p.read_text().strip():p.parent.parent/"engine.log.gz"
            for p in root.glob("deploy-*/runtime/container.cid")}
    native = {}
    output = []
    for links in sorted(root.glob("*/rank-links.json")):
        case = links.parent
        host_path = case/"accept-host.jsonl"
        if not host_path.is_file():
            continue
        topology = json.loads(links.read_text())
        cids = {topology["P"],topology["D"]}
        hardware = []
        for line in host_path.read_text().splitlines():
            observation = json.loads(line)
            if "npu" not in observation or set(observation["containers"]) != cids:
                continue
            values = {int(d):int(m) for d,m in HBM.findall(observation["npu"])}
            if set(values) != set(range(16)):
                raise ValueError(("incomplete HBM snapshot", case.name, observation["utc"]))
            hardware.append((observation,values))
        if not hardware:
            continue
        start,end = hardware[0][0]["utc"],hardware[-1][0]["utc"]
        record = dict(scenario=case.name,first_host_sample_utc=start,last_host_sample_utc=end,
                      actual_host_samples=len(hardware),
                      host_available_GiB_min=min(obs["mem_kib"]["MemAvailable"] for obs,_ in hardware)/(1024**2))
        for role in ("P","D"):
            dies = [pair[role.lower()+"_die"] for pair in topology["pairs"]]
            cid = topology[role]
            if len(set(dies)) != 8:
                raise ValueError(("role die coverage",case.name,role))
            record[role+"_cid"] = cid
            record[role+"_hbm_8die_peak_same_sample_MiB"] = max(sum(usage[d] for d in dies) for _,usage in hardware)
            record[role+"_hbm_per_die_sampled_max_MiB"] = max(usage[d] for _,usage in hardware for d in dies)
            if cid not in native and cid in logs:
                native[cid] = native_usage(logs[cid])
            samples = [v for stamp,v in native.get(cid,[]) if epoch(start)<=stamp<=epoch(end)]
            record[role+"_logged_KV_samples"] = len(samples)
            record[role+"_logged_KV_max_pct"] = max(samples,default=None)
        output.append(record)
    if output:
        with (root/"diagnostic-resources.csv").open("w") as stream:
            writer = csv.DictWriter(stream,fieldnames=output[0])
            writer.writeheader()
            writer.writerows(output)
    return len(output)
