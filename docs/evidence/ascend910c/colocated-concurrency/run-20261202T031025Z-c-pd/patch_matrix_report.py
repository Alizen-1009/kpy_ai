"""Bind the compressor mount, actual rank paths and fresh compiler IR to each real container."""
import csv
import hashlib
import json

FIX='a3ba226c6ef0e350884fe33a1f87ec720f86b90862d047cca3ca8b2ae0d3b311'
MODULE='/vllm-workspace/vllm-ascend/vllm_ascend/ops/triton/compressor/compressor_triton.py'


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def summarize(root):
    rows=[]
    for file in sorted(root.glob('deploy-*/runtime/container.cid')):
        dep=file.parents[1]
        cid=file.read_text().strip()
        cfg=read(dep/'plan.json')
        ready=read(dep/'ready.json')
        early=read(dep/'compressor-evidence-running.json')
        settled=read(dep/'compressor-evidence-stopped.json')
        ci=read(dep/'compiled.json')
        ranks=ready.get('rank_overlay') or early.get('rank_visible_sources',[])
        state=ready.get('container') or read(dep/'settled-state.json') or read(dep/'before-stop.json')
        mount=[m for m in state.get('Mounts',[]) if m.get('Destination')==MODULE]
        if not mount:
            mount=[m for m in [early.get('mount'),settled.get('mount')] if m and m.get('Destination')==MODULE][:1]
        unit=dep/'payload/compressor_triton.py'
        correct_src=unit.is_file() and hashlib.sha256(unit.read_bytes()).hexdigest()==FIX
        verified_mount=bool(len(mount)==1 and mount[0]['RW'] is False and correct_src)
        visible={r['rank'] for r in ranks if r['sha256']==FIX and r['path'].endswith(MODULE)}
        ir=[r for r in ci.get('entries',[]) if r.get('patched_kernel_location') and r.get('one_dimensional_patch_locs')]
        fresh_ir=len(ir) if ci.get('cid')==cid and ci.get('cache_initially_fresh') and ci.get('sha256')==FIX else 0
        rows.append(dict(deployment=dep.name,cid=cid,role=cfg.get('role'),mode=cfg.get('mode'),dies=','.join(map(str,cfg.get('dies',[]))),
                         ready=bool(ready),correct_readonly_mount=verified_mount,
                         visible_patched_rank_count=len(visible),source_sha256=FIX if correct_src else None,
                         actual_source_path=MODULE,matching_fresh_ir_variants=fresh_ir,
                         successful_native_serving_attestation=bool(ready and verified_mount and visible==set(range(8)) and fresh_ir)))
    if rows:
        with (root/'replica-patch-evidence.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    return rows
