"""Park exactly the handoff CID and validate a same-CID restart with 1024/256."""
import json
import subprocess
import sys
import time
from pathlib import Path
import site_guard as g

def bindings(r):
    want=g.read(g.BASE/'runs_yh/colocated-a-20261201/deployment/docs/evidence/ascend910c/vllm-reproduction/launch/runtime-map.json')
    ms={m['Destination']:m for m in r['Mounts']}
    for m in ms.values(): g.need(Path(m['Source']).exists(),('restore source absent',m))
    for patch in want['mounts']:
        if patch['selected']:
            m=ms[patch['destination']]
            g.need(not m['RW'] and g.sha(m['Source'])==patch['sha256'],('restore payload drift',m))
    g.need(not ms[str(g.MODEL)]['RW'] and ms[str(g.MODEL)]['Source']==str(g.MODEL),'original weight binding')
    api=g.run('ss','-Hlnt','sport','=',':18561')
    g.need('127.0.0.1:18561' in api,'original loopback listener')
    return {'verified_payloads':{p['destination']:p['sha256'] for p in want['mounts'] if p['selected']},
            'same_cid_restore':['docker','start',g.ORIG],'api':api}

def park():
    g.volume()
    g.need(not (g.ROOT/'parked-by-run.json').exists(),'original already parked by this run')
    r=g.orig()
    g.need(r['State']['Running'],'original no longer running')
    g.snapshot(g.ROOT/'before-park.jsonl',expected_original=True)
    cfg=bindings(r)
    ctrl=g.run('ps','-eo','pid,comm,args')
    other=[l for l in ctrl.splitlines() if __import__('re').search(r'^\s*\d+\s+(python[\d.]*|bash)\s+.*(?:colocated_load\.py|run_colocated_stage\.sh)',l)]
    g.need(not other,('load client present',other))
    samples=g.idle(18561,'colocated-a')
    g.need(g.read(g.ROOT/'original-start.json')==g.original_signature(),'original identity or usage changed')
    g.save(g.ROOT/'park-intent.json',{'utc':g.now(),'original':g.summary(r),'idle':samples,'restore':cfg})
    g.need(g.orig()['State']['Pid']==r['State']['Pid'],'last-moment original PID drift')
    g.run('docker','stop','-t','45',g.ORIG,timeout=90)
    state=g.orig()
    g.need(not state['State']['Running'],'original stop incomplete')
    g.save(g.ROOT/'parked-by-run.json',{'utc':g.now(),'original':g.summary(state)})
    g.snapshot(g.ROOT/'after-park.jsonl',expected_original=False)

def restore(folder):
    g.volume()
    folder=Path(folder)
    folder.mkdir(exist_ok=True)
    r=g.orig()
    g.need((g.ROOT/'park-intent.json').is_file(),'absent proof of our original stop')
    if r['State']['Running']:
        restarted=folder/'restarted.json'
        if not restarted.is_file() or g.read(restarted)['State']['StartedAt']!=r['State']['StartedAt']:
            g.save(folder/'unexpected-original-start.json',{'utc':g.now(),'original':g.summary(r)})
            raise RuntimeError('original CID was started outside this recovery attempt; preserve its current traffic')
    else:
        g.snapshot(folder/'before-start.jsonl',range(8,16),(18561,28561),expected_original=False)
        g.save(folder/'start-intent.json',{'utc':g.now(),'cid':g.ORIG,'stopped':g.summary(r),'argv':['docker','start',g.ORIG]})
        g.run('docker','start',g.ORIG,timeout=120)
    if not (folder/'restarted.json').exists():g.save(folder/'restarted.json',g.summary(g.orig()))
    for attempt in range(190):
        r=g.orig()
        g.need(r['State']['Running'] and not r['State']['OOMKilled'],'original failed during restart')
        if attempt%3==0:
            g.snapshot(folder/'startup-site.jsonl',check_idle=False,expected_original=True)
        try:
            current=g.service(18561,'colocated-a')
            g.append(folder/'startup-observations.jsonl',dict(utc=g.now(),**current))
            idle=g.idle(18561,'colocated-a')
        except (OSError,TimeoutError): time.sleep(10)
        else: break
    else: raise RuntimeError('original startup deadline')
    g.save(folder/'ready.json',{'utc':g.now(),'idle':idle,'bindings':bindings(r)})
    g.need(all(s['metrics']['generation_tokens_total']==s['metrics']['prompt_tokens_total']==0 for s in idle),
           'the restarted original already served traffic before calibration')
    argv=[sys.executable,'-B',str(g.ROOT/'colocated_load.py'),'--mode','check','--endpoint','http://127.0.0.1:18561','colocated-a',
          '--corpus',str(g.ROOT/'original-calibration/prompts.jsonl.gz'),'--out',str(folder/'check'),'--round-timeout','3600','--request-timeout','1200','--drain-timeout','1200']
    with (folder/'check.log').open('x') as f: subprocess.run(argv,stdout=f,stderr=subprocess.STDOUT,check=True)
    s=g.read(folder/'check/summary.json')
    final=g.idle(18561,'colocated-a')
    count=final[-1]['metrics']['generation_tokens_total']-idle[-1]['metrics']['generation_tokens_total']
    inputs=final[-1]['metrics']['prompt_tokens_total']-idle[-1]['metrics']['prompt_tokens_total']
    g.need(s['status']=='complete' and s['calibration']['drained']['successful']==2 and count==512 and inputs==2048,'restore calibration')
    g.snapshot(folder/'final-site.jsonl',expected_original=True)
    g.save(folder/'complete.json',{'utc':g.now(),'cid':g.ORIG,'calibration_output_delta':count,'calibration_prompt_delta':inputs,'idle':final})

if __name__=='__main__':
    if sys.argv[1]=='park': park()
    elif sys.argv[1]=='restore': restore(sys.argv[2])
