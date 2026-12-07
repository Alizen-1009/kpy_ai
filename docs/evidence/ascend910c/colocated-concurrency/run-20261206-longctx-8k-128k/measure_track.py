"""Run one admitted long-context matrix. Do not replace an incomplete attempt."""
import argparse
from contextlib import contextmanager
import gzip
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path
import engine_watch as ew
import long_config
import long_load as lc
import site_guard as g

@contextmanager
def relay(folder,labels):
    assert not g.run('ss','-Hlnt','sport','=',':18675'),'another frontend is using the port'
    with (folder/'relay.log').open('a') as log:
        p=subprocess.Popen([sys.executable,'-Bu',str(g.ROOT/'pd_relay.py'),str(folder),*labels],stdout=log,stderr=subprocess.STDOUT)
        try:
            for i in range(60):
                try:g.http(18675,'/health');break
                except OSError:
                    if p.poll() is not None:raise RuntimeError(('frontend failed',p.returncode))
                    time.sleep(.5)
            else:raise RuntimeError('PD frontend health check timed out')
            yield
        finally:
            if p.poll() is None:p.terminate()
            p.wait(timeout=20)

def engine_receipts(folder,rows,start):
    for _,cfg,cid in rows:
        path=folder/(cfg['name']+'.log.gz')
        if not path.exists():ew.save_gzip(path,ew.log(cid,'--since',start))

def measure(track,labels,attempt):
    from contextlib import nullcontext
    rows=[ew.get(l) for l in labels]
    folder=g.ROOT/('track-'+track)/attempt;folder.mkdir(parents=True,exist_ok=True)
    for row in rows:
        assert g.read(row[0]/'long-context-ready.json')['cid']==row[2]
        long_config.verify(row)
    if not (folder/'deployment.json').exists():g.save(folder/'deployment.json',dict(utc=g.now(),track=track,cids=[r[2] for r in rows],labels=labels,corpus_sha256=g.sha(g.ROOT/'corpus/manifest.json')))
    assert g.read(folder/'deployment.json')['cids']==[r[2] for r in rows]
    g.snapshot(folder/'site.jsonl',expected_original=track=='A')
    if track=='A':
        root=folder/'probe';root.mkdir(exist_ok=True)
        if not (root/'pass.json').exists():
            probes=lc.corpus('probe')
            for name,subset,c in [('C1',probes[:1],1),('C4',probes[1:],4)]:
                out=root/name
                if not (out/'result.json').exists():
                    start=g.now()
                    print(start,'128K probe',name,flush=True)
                    try:r=lc.phase(out,rows,subset,c,lc.endpoints(rows),32)
                    finally:
                        if out.is_dir():engine_receipts(out,rows,start)
                r=g.read(out/'result.json')
                assert r['status']=='pass' and r['preemptions']==0,(name,r['status'],r['errors'],r['preemptions'])
                for _,cfg,_ in rows:
                    with gzip.open(out/(cfg['name']+'.log.gz'),'rt') as f:
                        incident=[line.strip()[-600:] for line in f if ew.FATAL.search(line)];assert not incident,incident[-4:]
            g.save(root/'pass.json',dict(utc=g.now(),probes=['C1','C4'],prompt_tokens=126950,completion_tokens=32,preemptions=0))
    if track=='B' and not (folder/'admission/pass.json').exists():
        import long_pd
        long_pd.gate(folder,*rows)
    with (relay(folder,labels) if track=='B' else nullcontext()):
        totals={}
        for i in range(1,8):
            key='LC-'+str(i);out=folder/key
            if not (out/'complete.json').is_file():
                start=g.now()
                try:res=lc.point(folder,key,rows)
                finally:
                    if out.is_dir():engine_receipts(out,rows,start)
                for _,cfg,_ in rows:
                    with gzip.open(out/(cfg['name']+'.log.gz'),'rt') as f:
                        fatal=[l.strip()[-600:] for l in f if ew.FATAL.search(l)]
                    assert not fatal,('fatal engine log',key,fatal[-4:])
                g.save(out/'complete.json',dict(utc=g.now(),input_tokens=lc.CASES[i-1][0],cids=[r[2] for r in rows],successful=res['successful'],status=res['status']))
            totals[key]=g.read(out/'formal/result.json')
    for row in rows:
        ew.compile_proof(row)
        if track=='B':
            from archive_backend import archive
            archive(row,folder)
    g.save(folder/'complete.json',dict(utc=g.now(),cids=[r[2] for r in rows],points=totals,success=sum(r['successful'] for r in totals.values()),idle=lc.idle(rows)))
    print(g.now(),'COMPLETE',track,flush=True)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('track',choices=['A','B','C']);ap.add_argument('labels',nargs='+');ap.add_argument('--attempt',default='initial')
    args=ap.parse_args();os.umask(0o077)
    root=g.ROOT/('track-'+args.track)/args.attempt
    try:measure(args.track,args.labels,args.attempt)
    except BaseException:
        root.mkdir(exist_ok=True,parents=True)
        g.append(root/'incident.jsonl',dict(utc=g.now(),traceback=traceback.format_exc()))
        for name in args.labels:
            try:
                row=ew.get(name);state=g.inspect(row[2]);path=root/(name+'-incident-'+str(time.time_ns())+'.log.gz')
                ew.save_gzip(path,ew.log(row[2],'--tail','5000'));g.append(root/'incident-state.jsonl',dict(utc=g.now(),cid=row[2],state=g.summary(state)))
                if args.track=='B':
                    from archive_backend import archive
                    archive(row,root)
            except Exception as exc:g.append(root/'evidence-export-errors.jsonl',dict(utc=g.now(),label=name,error=repr(exc)))
        raise
