"""Continue only after successful whole-machine A. Preserve & recover the original on exit."""
import os
import gzip
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
import site_guard as g
from original_service import restore

B=g.ROOT.with_name(g.ROOT.name.replace('-a-patched','-b-interconnect'))
C=g.ROOT.with_name(g.ROOT.name.replace('-a-patched','-c-pd'))
def run(folder,file,args,log):
    g.volume(folder)
    with (folder/log).open('x') as f:
        subprocess.run([sys.executable,'-Bu',str(folder/file),*args],cwd=folder,
                       check=True,stdout=f,stderr=subprocess.STDOUT)
def clean_role(d):
    folder=d.parents[2]
    rowdir=d.parents[1]
    cfg=g.read(rowdir/'plan.json');cid=d.read_text().strip();r=g.inspect(cid)
    g.need(cid!=g.ORIG and r['Config']['Labels']['owner']=='yuhao-vllm-repro' and r['Config']['Labels']['run_id']==cfg['name'],'owned role drift')
    if r['State']['Running']:
        subprocess.run([sys.executable,'-Bu','engine_watch.py','stop',rowdir.name[7:]],cwd=folder,check=True)
    stopped=g.inspect(cid)
    if not stopped['State']['Running']:
        if not (rowdir/'settled-state.json').exists():
            g.save(rowdir/'settled-state.json',g.summary(stopped))
        log=rowdir/'engine.log.gz'
        if not log.is_file():
            with gzip.open(log,'xb') as out:
                out.write(subprocess.run(['docker','logs','--timestamps',cid],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=True).stdout)
        tail=rowdir/'settled-log-tail.txt'
        if not tail.is_file():
            raw=subprocess.run(['docker','logs','--timestamps','--tail','160',cid],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=True)
            tail.write_bytes(raw.stdout)
    evidence=rowdir/'runtime/workspace/pd-audit'
    if evidence.is_dir(): __import__('shutil').copytree(evidence,rowdir/'telemetry',dirs_exist_ok=True)

if __name__=='__main__':
    os.umask(0o077)
    while not (g.ROOT/'A-measurement-complete.json').exists():
        if (g.ROOT/'drive-error.txt').exists(): raise SystemExit('A failed; downstream remains idle')
        time.sleep(15)
    g.need(not g.orig()['State']['Running'] and (g.ROOT/'parked-by-run.json').exists(),'original outside maintenance window')
    stage=B
    try:
        run(B,'launch_micro.py',['trial01'],'trial01-driver.log')
        run(B,'measure_request_cache.py',['bytes01'],'bytes01-driver.log')
        run(B,'report.py',[],'summary-initial.log')
        run(B,'transfer_bound.py',[],'bound.log')
        run(B,'report.py',[],'summary-final.log')
        g.save(B/'B-measurement-complete.json',{'utc':g.now()})
        stage=C
        for budget in (8192,2048):
            tag=f't1b{budget}'
            for layout in ('split','interleave'):
                for mode in ('spec0','k5'):
                    run(C,'run_pd.py',[layout,str(budget),mode,tag],f'{tag}-{layout}-{mode}.log')
                    label=f'{tag}-{layout}-d{mode}'
                    clean_role(C/f'deploy-{label}/runtime/container.cid')
                clean_role(C/f'deploy-{tag}-{layout}-p{budget}/runtime/container.cid')
        g.save(C/'whole-block-complete.json',{'utc':g.now()})
    except BaseException:
        g.save(stage/'stage-driver-error.txt',traceback.format_exc())
        raise
    finally:
        for folder in (B,C):
            for path in sorted(folder.glob('deploy-*/runtime/container.cid')):
                try:clean_role(path)
                except BaseException:g.append(folder/'cleanup-errors.jsonl',{'utc':g.now(),'error':traceback.format_exc()})
        restore(g.ROOT/'original-restored')
