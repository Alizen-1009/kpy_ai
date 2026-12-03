"""Recover per-replica patch evidence even when native model initialization stops early."""
import sys
from pathlib import Path

import site_guard as g
from engine_watch import compile_proof, get


def capture(label):
    g.volume()
    folder, cfg, cid = get(label)
    original = g.inspect(cid)
    mount = next(m for m in original["Mounts"] if m["Destination"] == g.MODULE)
    source = Path(mount["Source"])
    g.need(not mount["RW"] and source == folder/"payload/compressor_triton.py" and g.sha(source) == g.FIX,
           ("unverified compressor mount",cid))
    report = dict(utc=g.now(), cid=cid, actual_container_running=original["State"]["Running"],
                  image=original["Image"], mount=mount, mounted_source_sha256=g.sha(source))
    report["prior_ready_ranks"] = len(g.read(folder/"ready.json")["rank_overlay"]) if (folder/"ready.json").is_file() else 0
    private = folder/"runtime/workspace/cache/triton"
    report["fresh_ir_files_observed"] = len(list(private.rglob("_pool_kernel.ttadapter")))
    if not original["State"]["Running"] and report["fresh_ir_files_observed"] and not (folder/"compiled.json").exists():
        compile_proof((folder,cfg,cid))
    report["verified_compiler_receipt"] = (folder/"compiled.json").is_file()
    stage = "running" if original["State"]["Running"] else "stopped"
    if original["State"]["Running"]:
        text = g.run("npu-smi","info")
        _, processes = g.topology(text)
        rows = []
        for rank,die in enumerate(cfg["dies"]):
            workers = processes.get(die,[])
            if len(workers)!=1 or workers[0]["cid"]!=cid or workers[0]["title"]!=f"VLLM::Worker_TP{rank}_EP{rank}":
                continue
            path = Path("/proc")/str(workers[0]["pid"])/"root"/g.MODULE[1:]
            try:
                actual = g.sha(path)
            except FileNotFoundError:
                continue
            g.need(actual==g.FIX,("rank compressor changed",cid,rank,actual))
            rows.append(dict(rank=rank,die=die,pid=workers[0]["pid"],path=str(path),sha256=actual))
        if len(rows)!=8:
            return
        report.update(rank_visible_sources=rows,npu_smi=text)
    out = folder/f"compressor-evidence-{stage}.json"
    if not out.exists():
        g.save(out,report)

if __name__=="__main__":
    for label in sys.argv[1:]:
        capture(label)
