"""Apply the long-context limits to each otherwise frozen deployment."""
import json
import re
import shutil
from pathlib import Path
import site_guard as g

CAP_PATH='/vllm-workspace/vllm/vllm/v1/core/kv_cache_utils.py'

def apply_config(mapping,payload,cfg):
    env=mapping['environment_whitelist']
    env.update(MAX_LEN='131072',MAX_SEQS='32',BAT_TOKENS='8192',GPU_UTIL='0.85',PREFIX='0')
    role=cfg.get('role','colocated')
    assert role!='P' or cfg['mode']=='spec0'
    assert env['CAPTURE_SIZES']==('6' if cfg['mode']=='k5' else '1') and env['DRAFT_GRAPH']=='0'
    if cfg['mode']=='k5':
        assert env['SPEC']=='1' and env['SP_TOKENS']=='5' and env['DSPARK_DRAFT_USE_CUDAGRAPH']=='0'
    assert not any(m['destination']==CAP_PATH and m['selected'] for m in mapping['mounts'])
    dest=payload/'kv_cache_utils.py'
    shutil.copyfile(g.ROOT/'patches/kv_cache_utils.py',dest)
    dest.chmod(0o444)
    mapping['mounts'].append(dict(selected=True,source_relative_to_ref=dest.name,destination=CAP_PATH,
                                  sha256=g.sha(dest),mode='ro',classification='startup KV observation and 29076-block admission cap'))
    g.save(payload.parent/'long-context-config.json',dict(role=role,mode=cfg['mode'],dies=cfg['dies'],
        environment={k:env.get(k) for k in ('TP','DP','EP','SPEC','MAX_LEN','MAX_SEQS','BAT_TOKENS','GPU_UTIL','PREFIX','CAPTURE_SIZES','SP_TOKENS','DRAFT_GRAPH','DSPARK_DRAFT_USE_CUDAGRAPH','KV_ARGS_EXTRA')},startup_probe_sha256=g.sha(dest)))

def verify(row):
    import gzip
    import engine_watch as ew
    folder,cfg,cid=row
    path=folder/'long-context-ready.json'
    if path.exists():
        assert g.read(path)['cid']==cid
        return
    with gzip.open(folder/'startup.log.gz','rt') as f:log=f.read()
    lines=[l for l in log.splitlines() if any(s in l for s in ('LONGCTX_KV','GPU KV cache size:','Maximum concurrency for','RUN_GRAPH_CAPTURE','SpeculativeConfig(method=','[serve-v2] npugraph_ex'))]
    g.save(folder/'long-context-startup-lines.txt','\n'.join(lines))
    counts=re.findall(r'LONGCTX_KV blocks=(\d+) configured_max_len=(\d+) tensor_bytes=(\d+)',log)
    assert counts and all(0<int(b)<=29076 and int(n)==131072 for b,n,_ in counts),counts
    assert 'Maximum concurrency for 131,072 tokens per request:' in log
    ready=g.read(folder/'ready.json')
    mappings=g.read(folder/'deployment/docs/evidence/ascend910c/vllm-reproduction/launch/runtime-map.json')['mounts']
    runtime=g.inspect(cid);ms={m['Destination']:m for m in runtime['Mounts']}
    selected={m['destination']:m['sha256'] for m in mappings if m['selected']}
    assert all(not ms[k]['RW'] and g.sha(ms[k]['Source'])==h for k,h in selected.items())
    extra={}
    for rank in ready['rank_overlay']:
        fp=Path('/proc')/str(rank['pid'])/'root'/CAP_PATH[1:]
        h=g.sha(fp);assert h==selected[CAP_PATH]
        extra[rank['rank']]={'pid':rank['pid'],'die':rank['die'],'capacity_observer_sha256':h}
    if cfg['mode']=='k5':
        for name in ('dsa_v1.py','dspark_proposer.py','llm_base_proposer.py'):
            assert any(Path(k).name==name for k in selected),name
    g.save(path,dict(utc=g.now(),cid=cid,roles=cfg.get('role','colocated'),physical_dies=cfg['dies'],ranks=extra,
                     startup_blocks=[int(b) for b,_,_ in counts],cache_tensor_bytes=[int(s) for _,_,s in counts],
                     target_graph_capture=[l for l in lines if 'RUN_GRAPH_CAPTURE' in l],selected_mounts=selected,
                     service=ready['service'],model_len=131072,upper_block_limit=29076))
