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

def launch(label,mode,side,orig_running):
    os.umask(0o077)
    g.volume()
    target=list(range(0,8) if side=='left' else range(8,16))
    port=18671+(side=='right')
    control=port+10000
    parent=g.ROOT/('deploy-'+label)
    g.need(not parent.exists(),'fresh replica directory required')
    parent.mkdir()
    name='v41-031025-'+label
    cfg={'name':name,'mode':mode,'port':port,'control':control,'dies':target,'original_running':orig_running}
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
    for srcfile,destination in {
        'model_runner_v1.py':'/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py',
        'scheduler.py':'/vllm-workspace/vllm/vllm/v1/core/sched/scheduler.py',
        'cache_observe.py':'/usr/local/python3.12.13/lib/python3.12/site-packages/bench_cache_observe.py',
    }.items():
        file=payload/srcfile
        shutil.copyfile(g.ROOT/srcfile,file)
        file.chmod(0o444)
        mapping['mounts'].append(dict(selected=True,source_relative_to_ref=srcfile,destination=destination,sha256=g.sha(file),mode='ro',classification='B actual request cache-byte observation'))
    env=mapping['environment_whitelist']
    env.update(VLLM_PORT=str(control),PYTHONDONTWRITEBYTECODE='1')
    g.need(env['CAPTURE_SIZES']==('1' if mode=='spec0' else '6') and env['DRAFT_GRAPH']=='0' and (mode=='spec0' or env['DSPARK_DRAFT_USE_CUDAGRAPH']=='0'),('bad capture mode',mode))
    cfg_map=code/MAP
    cfg_map.write_text(__import__('json').dumps(mapping,indent=2)+'\n')
    runtime=g.read(template/'runtime-report.json')
    runtime.update(mapping={str(i):[2*i,2*i+1] for i in sorted({d//2 for d in target})},runtime_map_sha256=g.sha(cfg_map),note='Historical image checks, updated replica bindings. Fresh inspect, rank and compile evidence recorded separately.')
    g.save(parent/'runtime-report.json',runtime)
    script=code/SCRIPTS/'launch.py'
    old=script.read_text()
    start=old.index('def check_npu(')
    end=old.index('\ndef env_dict',start)
    new=old[:start]+f"def check_npu(text):\n    import sys\n    sys.path.insert(0, {str(g.ROOT)!r})\n    import site_guard\n    site_guard.launch_gate(Path({str(parent)!r}))\n\n"+old[end:]
    if side=='left':
        new=new.replace('for i in range(4, 8)','for i in range(0, 4)')
        gate=code/SCRIPTS/'container_gate.py'
        gate.write_text(gate.read_text().replace('range(8, 16)','range(0, 8)').replace('dies8-15','dies0-7'))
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
    launch(sys.argv[1],sys.argv[2],sys.argv[3],sys.argv[4]=='original')
