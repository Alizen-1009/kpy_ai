"""Offline summary of A. Does not send any requests."""
import json,re
from pathlib import Path
D=Path(__file__).resolve().parent
load=lambda n:json.loads((D/n).read_text()); mem=[json.loads(l) for l in (D/'memory-samples.jsonl').read_text().splitlines()]; logs=(D/'container.log').read_text().splitlines(); npu=(D/'ready-npu.txt').read_text().splitlines(); host=load('host-ready.json'); procs=host['processes']; current={int(p['host_pid']):p for p in procs}; worker={}
for l in logs:
    m=re.search(r'\(Worker_TP(\d+)_EP(\d+) pid=(\d+)\)',l)
    if m: worker[int(m[3])]=(int(m[1]),int(m[2]))
chips={}; phymap={}; hbm={}
for l in npu:
    m=re.search(r'^\|\s*(\d+)\s+Ascend910',l)
    if m: card=int(m[1]); continue
    m=re.search(r'^\|\s*([01])\s+(\d+)\s*\|\s*(\S+)\s*\|.*?\s(\d+)\s*/\s*(\d+)\s*\|$',l)
    if m:
        chip,phy=int(m[1]),int(m[2]); phymap[card,chip]=phy; hbm[phy]=dict(physical=card,chip=chip,pci=m[3],used_mb=int(m[4]),total_mb=int(m[5])); continue
    m=re.search(r'^\|\s*(\d+)\s+([01])\s*\|\s*(\d+)\s*\|',l)
    if m:
        card,chip,pid=map(int,m.groups()); p=current.get(pid); role=worker.get(int(p['NSpid'].split()[-1])) if p else None; chips[phymap[card,chip]]=dict(host_pid=pid,owned=p is not None,tp_rank=role[0] if role else None,ep_rank=role[1] if role else None)
for phy,proc in chips.items(): hbm[phy].update(proc)
metrics=lambda n:{l.split('{',1)[0]:float(l.rsplit(' ',1)[-1]) for l in (D/n).read_text().splitlines() if l}; pre,post=metrics('metrics-before.txt'),metrics('metrics-after.txt'); latest=mem[-1]; GiB=2**30
summary=dict(utc=host['utc'],samples=len(mem),min_sampled_host_available_GiB=min(x['host_kib']['MemAvailable'] for x in mem)/2**20,ready_host_available_GiB=host['host_meminfo']['MemAvailable']/2**20,host_mlocked_kib=host['host_meminfo']['Mlocked'],cgroup_peak_GiB=latest['cgroup']['memory.max_usage_in_bytes']/GiB,cgroup_current_GiB=latest['cgroup']['memory.usage_in_bytes']/GiB,cgroup_rss_GiB=latest['stat_bytes']['total_rss']/GiB,cgroup_cache_GiB=latest['stat_bytes']['total_cache']/GiB,cgroup_limit_GiB=latest['cgroup']['memory.limit_in_bytes']/GiB,cgroup_failcnt=latest['cgroup']['memory.failcnt'],ready_hbm_by_die=hbm,metrics_delta={k:post[k]-v for k,v in pre.items() if k in post},ready_metrics=post)
(D/'capacity.json').write_text(json.dumps(summary,indent=2)+'\n'); patterns=r'\[serve-v2\]|rank .*assigned as|Using max model len|[Cc]hunked prefill|init engine|Profiling memory|Loading weights took|Model loading took|Available KV cache memory|KV cache size:|Maximum concurrency for|Graph capturing finished|Capturing CUDA graphs|Replaying aclgraph|Starting vLLM server|Application startup complete|POST /v1/completions'; (D/'startup-lines.txt').write_text('\n'.join(f'{i}: {l}' for i,l in enumerate(logs,1) if re.search(patterns,l))+'\n')
