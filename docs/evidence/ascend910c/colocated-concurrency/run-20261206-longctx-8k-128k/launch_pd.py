"""Derive a fresh replica from the frozen, single-slot reference deployment."""
import difflib
import os
import shutil
import subprocess
import sys
from pathlib import Path
import site_guard as g

MAP=Path('docs/evidence/ascend910c/vllm-reproduction/launch/runtime-map.json')
MAN=Path('docs/evidence/ascend910c/vllm-reproduction/p0-asset-inventory/public/model-files.json')
SCRIPTS=Path('scripts/vllm_ascend_repro')
REF=g.BASE/'runs_yh/colocated-dspark-20261202'

def launch(label,mode,layout,role,budget,transfer='whole-block'):
    import json
    import re
    g.need(re.fullmatch(r'[a-z0-9-]+',label) and mode in ('spec0','k5') and role in ('P','D') and layout in ('split','interleave') and budget in (2048,8192),'invalid PD config')
    g.need(role!='P' or mode=='spec0','producer must be SPEC0')
    g.need(transfer in ('whole-block','layerwise'),'unsupported PD transfer protocol')
    orig_running=False
    os.umask(0o077)
    g.volume()
    target=list((range(0,8) if role=='P' else range(8,16)) if layout=='split' else range(int(role=='D'),16,2))
    port=18673+(role=='D')
    kvport=18780 if role=='P' else 18800
    control=port+10000
    parent=g.ROOT/('deploy-'+label)
    g.need(not parent.exists(),'fresh replica directory required')
    parent.mkdir()
    name='v41-lc1206-'+label
    cfg={'name':name,'mode':mode,'port':port,'control':control,'dies':target,'original_running':orig_running,'layout':layout,'role':role,'kv_ports':list(range(kvport,kvport+8)),'budget':budget,'transfer':transfer}
    generation=re.match(r'(?:t|ly)(\d+)b',label)
    tail_eager=role=='D' and generation is not None and int(generation[1])>=2
    cfg['prompt_tail_eager']=tail_eager
    boundary_history=bool(tail_eager and int(generation[1])>=3)
    cfg['canonical_engram_boundary']=boundary_history
    seeded=bool(generation and int(generation[1])>=4 and transfer=='whole-block')
    cfg['seeded_handoff']=seeded
    repaired=label.startswith('t7blc')
    if repaired:
        g.need(seeded and (g.ROOT/'repairs/t7-registration-order/transition.json').is_file(),
               'registration repair requires its archived transition and the t7 transport')
        cfg['transport_stack']='t7-registration-order'
    if transfer=='layerwise':cfg['physical_registration']='native compressed four-slot arena and required SWA positions v3'
    g.save(parent/'plan.json',cfg)
    g.launch_gate(parent)
    template=REF/('spec0-narrow' if mode=='spec0' else 'k5-eager-quiet-narrow')
    for line in (g.ROOT/'source-pins.txt').read_text().splitlines():
        h,rel=line.split()
        g.need(g.sha(REF/rel)==h,('reference drift',rel))
    im=__import__('json').loads(g.run('docker','image','inspect',g.IMG))[0]
    g.need(im['Id']==g.IMG and im['Architecture']=='arm64' and any(d.endswith('@sha256:16a57b897a2f475f85b0e90df1644c9870c2418b368b2adf447c5173eae211c3') for d in im['RepoDigests']), 'image digest/arch drift')
    g.save(parent/'image.json',{k:im[k] for k in ('Id','Architecture','RepoDigests')})
    code=parent/'deployment'
    payload=parent/'payload'
    ignore=shutil.ignore_patterns('__pycache__','*.pyc')
    shutil.copytree(template/'deployment',code,ignore=ignore)
    shutil.copytree(template/'payload',payload,ignore=ignore)
    mapping=g.read(template/'runtime-map.json')
    expected=g.read(template/'asset-metadata-hashes.json')
    for rel,h in expected.items():
        g.need(g.sha(g.MODEL/rel)==h,('weight metadata drift',rel))
    argv=g.read(template/'launcher-argv.json')
    verified=Path(argv[argv.index('--verified-report')+1])
    owner=g.read(g.MODEL/'.vllm-ascend-assets-owner.json')
    g.need(owner['revision']=='50029772e7757c3d9cec50481661091b369af901' and owner['model']=='chiro2001/DeepSeek-V4.1-Flash-w4a8-Ascend','weights identity drift')
    g.need(g.sha(code/MAN)=='62e252b4a6d8eb23a89b0f2af65960d564711230bb1aba8b788e8936d5ed927c' and g.sha(verified)=='2d92248932b76745a00cd6e737f2fca3ead311e751ce5c0e08aa4ac34ed43878','asset provenance drift')
    sizes={}
    for f in g.read(code/MAN):
        stat=(g.MODEL/f['Path']).stat()
        g.need(stat.st_size==f['Size'] and max(stat.st_mtime_ns,stat.st_ctime_ns)<=verified.stat().st_mtime_ns,('weight changed',f['Path']))
        sizes[f['Path']]={'inode':stat.st_ino,'bytes':stat.st_size,'ctime_ns':stat.st_ctime_ns}
    g.save(parent/'assets.json',{'owner':owner,'historical_full_sha_report':g.sha(verified),'fresh_metadata':expected,'files':sizes})
    dest=payload/'compressor_triton.py'
    shutil.copyfile(g.ROOT/dest.name,dest)
    g.need(g.sha(dest)==g.FIX and g.sha(g.ROOT/'compressor_triton.fix.patch')=='4e1e288ac69f6ddab57c4d95c14b7b5bd437c83b5c8e3e3612738df41b581e77','patch digest')
    dest.chmod(0o444)
    mapping['mounts'].append(dict(selected=True,source_relative_to_ref=dest.name,destination=g.MODULE,sha256=g.FIX,mode='ro',classification='validated compressor fix'))
    extras={
        'mooncake_hybrid_connector.py':'/vllm-workspace/vllm-ascend/vllm_ascend/distributed/kv_transfer/kv_p2p/mooncake_hybrid_connector.py',
        'pd_audit.py':'/usr/local/python3.12.13/lib/python3.12/site-packages/bench_pd_audit.py',
        'stats.py':'/vllm-workspace/vllm/vllm/v1/metrics/stats.py',
        'scheduler.py':'/vllm-workspace/vllm/vllm/v1/core/sched/scheduler.py',
        'mooncake_transfer_engine.py':'/vllm-workspace/vllm-ascend/vllm_ascend/distributed/kv_transfer/utils/mooncake_transfer_engine.py',
    }
    if tail_eager:
        extras['model_runner_history.py' if boundary_history else 'model_runner_tail.py']='/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py'
    if boundary_history:
        extras['scheduler_control.py']=extras.pop('scheduler.py')
        hist_path='/vllm-workspace/vllm-ascend/vllm_ascend/models/deepseek_v41/engram_hash.py'
        old=[m for m in mapping['mounts'] if m['destination']==hist_path]
        g.need(len(old)==1 and old[0]['sha256']=='acf1aa4a9a75eef5ebe6dbf69bbeb8dd9195797c739ecc46751e3a79776ff4a8','Engram source differs')
        mapping['mounts'].remove(old[0])
        extras['engram_history.py']=hist_path
        extras['ngram_boundary.py']='/usr/local/python3.12.13/lib/python3.12/site-packages/bench_ngram_boundary.py'
    if transfer=='layerwise':
        del extras['mooncake_hybrid_connector.py']
        extras.update({
            'mooncake_layerwise_live.py':'/vllm-workspace/vllm-ascend/vllm_ascend/distributed/kv_transfer/kv_p2p/mooncake_layerwise_connector.py',
            'dsa_v41_layer_hook.py':'/vllm-workspace/vllm-ascend/vllm_ascend/attention/dsa_v41.py',
            'layer_transport_live.py':'/usr/local/python3.12.13/lib/python3.12/site-packages/bench_layer_transport.py',
        })
    if seeded:
        extras['mooncake_seeded.py']=extras.pop('mooncake_hybrid_connector.py')
        extras['pd_seed_audit.py']=extras.pop('pd_audit.py')
        extras['seeded_handoff.py']='/usr/local/python3.12.13/lib/python3.12/site-packages/bench_seeded_handoff.py'
        if role=='D':
            extras['scheduler_seed.py']=extras.pop('scheduler_control.py')
            extras['gpu_seed_runner.py']='/vllm-workspace/vllm/vllm/v1/worker/gpu_model_runner.py'
            extras['model_runner_seed.py']=extras.pop('model_runner_history.py')
            extras['engram_seed_hash.py']=extras.pop('engram_history.py')
            extras['ngram_seed_boundary.py']=extras.pop('ngram_boundary.py')
    for local,destination in extras.items():
        dst=payload/local
        src=g.ROOT/local
        if repaired and local=='mooncake_seeded.py':
            from repair_campaign import ORIGINAL_SHA, REPAIRED_SHA
            g.need(g.sha(src)==ORIGINAL_SHA,'frozen t7 source changed')
            if role=='D':
                src=g.ROOT/'repairs/t7-registration-order'/local
                g.need(g.sha(src)==REPAIRED_SHA,'registration fix differs from replayed patch')
        shutil.copyfile(src,dst)
        dst.chmod(0o444)
        mapping['mounts'].append(dict(selected=True,source_relative_to_ref=local,destination=destination,sha256=g.sha(dst),mode='ro',classification='PD transport observability and correctness'))
    env=mapping['environment_whitelist']
    if boundary_history:
        g.need(env['V41_ENGRAM_JIT']==env['V41_ENGRAM_DEVICE_INDEX']=='0' and env['ENGRAM']=='1','different Engram path')
    if tail_eager:env.update(BENCH_PD_ROLE='D',V41_CED_GRAPH_PROMPT_TAIL_EAGER='1')
    env.update(VLLM_PORT=str(control),PYTHONDONTWRITEBYTECODE='1')
    kv={'kv_connector':'MooncakeHybridConnector','kv_role':'kv_producer' if role=='P' else 'kv_consumer',
        'kv_port':kvport,'kv_load_failure_policy':'fail','kv_connector_extra_config':{'prefill':{'dp_size':1,'tp_size':8},'decode':{'dp_size':1,'tp_size':8}}}
    if transfer=='layerwise':kv['kv_connector']='MooncakeLayerwiseConnector'
    profiler={'profiler':'torch','torch_profiler_dir':'/workspace/collective-profiles',
              'ignore_frontend':True,'max_iterations':8,'torch_profiler_with_stack':False,
              'torch_profiler_with_memory':False}
    env.update(BENCH_P_KV_PORT='18780',VLLM_MOONCAKE_ABORT_REQUEST_TIMEOUT='1800',
               BAT_TOKENS=str(budget),KV_ARGS_EXTRA='--kv-transfer-config '+json.dumps(kv,separators=(',',':'))+
               ' --profiler-config '+json.dumps(profiler,separators=(',',':')))
    g.need(env['CAPTURE_SIZES']==('1' if mode=='spec0' else '6') and env['DRAFT_GRAPH']=='0' and (mode=='spec0' or env['DSPARK_DRAFT_USE_CUDAGRAPH']=='0'),('bad capture mode',mode))
    from long_config import apply_config
    apply_config(mapping,payload,cfg)
    cfg_map=code/MAP
    cfg_map.write_text(__import__('json').dumps(mapping,indent=2)+'\n')
    runtime=g.read(template/'runtime-report.json')
    runtime.update(mapping={str(i):[d for d in target if d//2==i] for i in sorted({d//2 for d in target})},runtime_map_sha256=g.sha(cfg_map),note='Historical image checks, updated replica bindings. Fresh inspect, rank and compile evidence recorded separately.')
    g.save(parent/'runtime-report.json',runtime)
    script=code/SCRIPTS/'launch.py'
    old=script.read_text()
    start=old.index('def check_npu(')
    end=old.index('\ndef env_dict',start)
    new=old[:start]+f"def check_npu(text):\n    import sys\n    sys.path.insert(0, {str(g.ROOT)!r})\n    import site_guard\n    site_guard.launch_gate(Path({str(parent)!r}))\n\n"+old[end:]
    new=new.replace('{str(i): [2*i, 2*i+1] for i in range(4, 8)}',repr(runtime['mapping']))
    gate=code/SCRIPTS/'container_gate.py'
    gate.write_text(gate.read_text().replace('range(8, 16)',repr(target)).replace('dies8-15','selected PD dies'))
    script.write_text(new)
    g.save(parent/'launcher.diff',''.join(difflib.unified_diff(old.splitlines(True),new.splitlines(True),fromfile='template',tofile='replica')))
    argv=[x.replace(str(template),str(parent)) for x in argv]
    argv[argv.index('--port')+1]=str(port)
    argv[argv.index('--run-id')+1]=name
    g.save(parent/'launcher-argv.json',argv)
    with (parent/'launcher.log').open('x') as out:
        subprocess.run(argv,stdout=out,stderr=subprocess.STDOUT,timeout=240,check=True)
    return parent

if __name__=='__main__':
    launch(sys.argv[1],sys.argv[2],sys.argv[3],sys.argv[4],int(sys.argv[5]))
