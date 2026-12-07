"""Attest each startup and run the frozen loopback client with an independent monitor."""
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
import site_guard as g
import queue_samples
from colocated_load import delta

FATAL=re.compile(r'Worker failed with error|EngineDeadError|EngineCore failed to start|Engine core encountered an issue|(?<!\d)(507035|507011|207008)(?!\d)|OutOfMemoryError|NPU out of memory|_pool_kernel.*(?:fault|fail)|DYNSPEC-DIAG.*行数不一致',re.I)
class OwnedModelFailure(RuntimeError):
    """The monitored deployment lost an owned process after a logged fatal engine error."""

def log(cid,*flags):
    return subprocess.run(['docker','logs','--timestamps',*flags,cid],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          timeout=90,text=True,check=True).stdout

def save_gzip(path,body):
    with gzip.open(path,'xt',compresslevel=3) as f: f.write(body)

def get(label):
    d=g.ROOT/('deploy-'+label)
    cfg=g.read(d/'plan.json')
    cid=(d/'runtime/container.cid').read_text().strip()
    state=g.inspect(cid)
    g.need(cid!=g.ORIG and state['Config']['Labels'].get('owner')=='yuhao-vllm-repro'
           and state['Config']['Labels'].get('run_id')==cfg['name'],'replica identity')
    return d,cfg,cid

def watch(rows,file,original_expected,require_all=True):
    g.volume()
    mem={k:int(v) for k,v in re.findall(r'^(MemAvailable|MemFree|SwapFree|Mlocked|Shmem):\s+(\d+)',Path('/proc/meminfo').read_text(),re.M)}
    npu=g.run('npu-smi','info')
    dies,workers=g.topology(npu)
    ids=set(g.run('docker','ps','-q','--no-trunc').splitlines())
    expected={cid for _,_,cid in rows}
    if original_expected: expected.add(g.ORIG)
    rec={'utc':g.now(),'monotonic_ns':time.monotonic_ns(),'npu':npu,'mem_kib':mem,'containers':sorted(ids),'replicas':[]}
    g.append(file,rec)
    g.need(mem['MemAvailable']>96*1024**2,('RAM reserve',mem))
    g.need(not (ids-expected),('foreign container',sorted(ids-expected)))
    allowed_dies=dict.fromkeys(range(8,16),g.ORIG) if original_expected else {}
    for _,cfg,cid in rows: allowed_dies.update(dict.fromkeys(cfg['dies'],cid))
    for di,owners in workers.items():
        g.need(di in allowed_dies and all(o['cid']==allowed_dies[di] for o in owners),('foreign NPU owner',di,owners))
    missing=expected-ids
    missing_workers=set(allowed_dies)-set(workers) if require_all else set()
    if missing or missing_workers:
        if original_expected and (g.ORIG in missing or missing_workers.intersection(range(8,16))):
            raise RuntimeError(('original workload changed',sorted(missing),sorted(missing_workers)))
        affected=[(d,cfg,cid) for d,cfg,cid in rows if cid in missing or missing_workers.intersection(cfg['dies'])]
        observed=[]
        for d,cfg,cid in affected:
            state=g.inspect(cid)
            g.need(state['Config']['Labels'].get('owner')=='yuhao-vllm-repro' and
                   state['Config']['Labels'].get('run_id')==cfg['name'] and state['RestartCount']==0,'owned identity drift')
            tail=log(cid,'--tail','500')
            fatal=[line[-950:] for line in tail.splitlines() if FATAL.search(line)]
            if fatal:observed.append(dict(cid=cid,missing_process=cid in missing,missing_dies=sorted(missing_workers.intersection(cfg['dies'])),
                                         state=g.summary(state),fatal=fatal[-7:]))
        if affected and len(observed)==len(affected):
            g.append(file,dict(utc=g.now(),owned_model_failure=observed))
            raise OwnedModelFailure(('native engine failure in owned container',[(r['cid'],r['fatal'][-1]) for r in observed]))
        g.need(ids==expected,('unexpected running containers',sorted(missing)))
    if require_all:
        g.need(set(workers)==set(allowed_dies),'missing NPU workers')
    if original_expected:
        baseline=g.read(g.ROOT/'original-start.json')
        sig=g.original_signature()
        g.need(baseline==sig,('original workload changed',sig))
    for _,_,cid in rows:
        r=g.inspect(cid)
        g.need(r['State']['Running'] and not r['State']['OOMKilled'] and r['RestartCount']==0,'engine stopped')
        pid=r['State']['Pid']
        cg=re.search(r'^\d+:memory:(/[^\n]+)',Path(f'/proc/{pid}/cgroup').read_text(),re.M)
        if cg:
            home=Path('/sys/fs/cgroup/memory')/cg[1].lstrip('/')
            memcg={k:int((home/('memory.'+k)).read_text()) for k in ('usage_in_bytes','max_usage_in_bytes','failcnt')}
            g.append(file,{'utc':g.now(),'cid':cid,'memory_cgroup':memcg})
            g.need(memcg['failcnt']==0,('memory cgroup failures',memcg))

def attest(row,others,original):
    d,cfg,cid=row
    if (d/'ready.json').exists():
        g.idle(cfg['port'],cfg['name'])
        return
    for _ in range(180):
        watch([row,*others],d/'startup-host.jsonl',original,False)
        latest=log(cid,'--tail','150')
        err=FATAL.search(latest)
        g.need(not err,('startup error',latest[-3000:]))
        try:
            srv=g.service(cfg['port'],cfg['name'])
        except (OSError,TimeoutError):
            time.sleep(10)
            continue
        break
    else: raise RuntimeError('engine not ready in 30 minutes')
    full=log(cid)
    save_gzip(d/'startup.log.gz',full)
    cap=[l for l in full.splitlines() if 'RUN_GRAPH_CAPTURE' in l]
    g.save(d/'capture-lines.txt','\n'.join(cap))
    g.need(len(cap)==1 and 'role=target' in cap[0] and 'num_reqs=1,' in cap[0],'target graph missing')
    if cfg['mode']=='k5':
        g.need(re.search(r"SpeculativeConfig\(method='dspark'.*num_spec_tokens=5\)",full)
               and 'Loading draft model: method=dspark' in full and 'Wrapping draft model with ACLGraphWrapper' not in full,'K5 draft eager verification failed')
    else: g.need('speculative_config=None' in full,'SPEC0 verification failed')
    state=g.inspect(cid)
    mount=next(m for m in state['Mounts'] if m['Destination']==g.MODULE)
    g.need(not mount['RW'] and g.sha(mount['Source'])==g.FIX,'repair mount drift')
    _,workers=g.snapshot(d/'ready-site.jsonl',expected_original=original)
    ranks=[]
    for rank,di in enumerate(cfg['dies']):
        owner=workers[di][0]
        src=Path('/proc')/str(owner['pid'])/'root'/g.MODULE[1:]
        digest=g.sha(src)
        g.need(owner['title']==f'VLLM::Worker_TP{rank}_EP{rank}' and digest==g.FIX,'rank visibility/overlay')
        ranks.append({'die':di,'rank':rank,'pid':owner['pid'],'path':str(src),'sha256':digest})
    g.save(d/'ready.json',{'utc':g.now(),'service':srv,'container':g.summary(state),'rank_overlay':ranks})
    g.save(d/'metrics-ready.txt',g.http(cfg['port'],'/metrics'))

def compile_proof(row):
    d,cfg,cid=row
    if (d/'compiled.json').exists(): return
    dest=d/'compiler'
    dest.mkdir(exist_ok=True)
    cache=d/'runtime/workspace/cache/triton'
    src_mtime=(d/'runtime/container.cid').stat().st_mtime_ns
    evidence=[]
    for p in sorted(cache.rglob('_pool_kernel.ttadapter')):
        source=p.read_text()
        backing=p.with_suffix('.o')
        g.need(p.stat().st_mtime_ns>=src_mtime and g.MODULE in source and '@_pool_kernel' in source,('private cached compiler source',p))
        files=[x for x in p.parent.glob('_pool_kernel.*') if x.is_file()]
        blobs={}
        for f in files:
            blobs[f.name]={'bytes':f.stat().st_size,'mtime_ns':f.stat().st_mtime_ns,'sha256':g.sha(f)}
        key=p.parent.name
        with p.open('rb') as src,gzip.open(dest/(key+'.ttadapter.gz'),'wb') as out: shutil.copyfileobj(src,out)
        if p.with_suffix('.json').exists(): shutil.copy2(p.with_suffix('.json'),dest/(key+'.json'))
        evidence.append({'cache':str(p),'artifacts':blobs,'patched_kernel_location':g.MODULE+'":204:0' in source,
                         'one_dimensional_patch_locs':[n for n in (255,256,257,258,259,260,261,262,263,264) if f'{g.MODULE}":{n}:' in source]})
    g.need(any(i['patched_kernel_location'] and i['one_dimensional_patch_locs'] for i in evidence),
           ('compiled patched path missing',cache,len(evidence)))
    g.save(d/'compiled.json',{'utc':g.now(),'cid':cid,'cache_initially_fresh':True,'sha256':g.FIX,'entries':evidence})

def oracle(row):
    d,cfg,cid=row
    path=d/'monolithic-oracle'
    if (path/'complete.json').exists(): return
    path.mkdir(exist_ok=True)
    with gzip.open(g.ROOT/'prompts.jsonl.gz','rt') as f:
        prompts=[json.loads(next(f))['prompt'] for _ in range(2)]
    for name,ids,out_n in [('short',prompts[0][:23],16),('1024-0',prompts[0],256),('1024-1',prompts[1],256)]:
        if (path/(name+'-response.json')).exists(): continue
        body={'model':cfg['name'],'prompt':ids,'max_tokens':out_n,'min_tokens':out_n,'temperature':0,'ignore_eos':True,
              'add_special_tokens':False,'return_token_ids':True,'stream':False}
        if not (path/(name+'-request.json')).exists(): g.save(path/(name+'-request.json'),body)
        req=urllib.request.Request(f"http://127.0.0.1:{cfg['port']}/v1/completions",json.dumps(body).encode(),{'Content-Type':'application/json'})
        with g.HTTP.open(req,timeout=1200) as resp: result=json.load(resp)
        choice=result['choices'][0]
        g.need(result['usage']['prompt_tokens']==len(ids) and result['usage']['completion_tokens']==out_n and choice['finish_reason']=='length'
               and len(choice['token_ids'])==out_n and bool(choice['text']),'oracle output mismatch')
        g.save(path/(name+'-response.json'),result)
    g.save(path/'complete.json',g.idle(cfg['port'],cfg['name']))

def stage(folder,rows,c,original):
    out=folder/f'C{c}'
    if (out/'valid.json').exists(): return
    g.need(not out.exists(),('existing partial point, preserve and use new attempt',out))
    for d,cfg,cid in rows: g.idle(cfg['port'],cfg['name'])
    argv=[sys.executable,'-B',str(g.ROOT/'pd_load.py')]
    for _,cfg,_ in rows: argv+=['--endpoint',f"http://127.0.0.1:{cfg['port']}",cfg['name']]
    argv+=['--mode','measure','-c',str(c),'--corpus',str(g.ROOT/'long-corpus/prompts.jsonl.gz'),'--out',str(out),'--seconds','60','--round-timeout','3600','--request-timeout','1200','--drain-timeout','1200']
    prefix=folder/f'C{c}'
    g.save(prefix.with_suffix('.argv.json'),argv)
    start=g.now()
    print(start,folder.name,'C'+str(c),'start',flush=True)
    with prefix.with_suffix('.client.log').open('x') as logf, queue_samples.during(out.with_suffix('.queue-samples.jsonl'),rows):
        proc=subprocess.Popen(argv,env=dict(os.environ,PD_INPUT_TOKENS='4096'),stdout=logf,stderr=subprocess.STDOUT)
        try:
            while proc.poll() is None:
                watch(rows,prefix.with_suffix('.host.jsonl'),original)
                for _,_,cid in rows:
                    tail=log(cid,'--since',start,'--tail','100')
                    g.need(not FATAL.search(tail),('device or engine incident',tail[-2000:]))
                try: proc.wait(timeout=13)
                except subprocess.TimeoutExpired: pass
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            for d,cfg,cid in rows: save_gzip(folder/f'C{c}-{d.name}.log.gz',log(cid,'--since',start))
            g.save(prefix.with_suffix('.exit.json'),{'start':start,'end':g.now(),'returncode':proc.returncode})
    g.need(proc.returncode==0,(folder.name,c,'client exited',proc.returncode))
    s=g.read(out/'summary.json')
    g.need(s['status']=='complete' and len(s['repeats'])==3 and s['median']['source']=='generation_counter','formal window/counts')
    counters=[]
    for rep in s['repeats']:
        st=rep['steady']
        acc=[]
        for i,(before,after) in enumerate(zip(st['start_samples'],st['end_samples'])):
            counts=[delta(before,after,'spec_decode_num_'+n+'_total') for n in ('drafts','draft_tokens','accepted_tokens','accepted_tokens_per_pos')]
            if rows[i][1]['mode']=='k5' and st['generation_deltas'][i]>0:
                n,p,a,perpos=counts
                g.need(None not in counts and n>0 and p>0 and 0<=a<=p<=5*n and a==perpos,('K5 metrics',counts))
            else: g.need(not any(counts),('unexpected draft movement',counts))
            acc.append(counts)
        counters.append(acc)
    for row in rows: compile_proof(row)
    g.save(out/'valid.json',{'rounds':3,'inner_resource_peaks':queue_samples.inner_peaks(out,s),'draft_counters_by_round_endpoint':counters,'counter_order':['rounds','proposed','accepted','accepted_by_pos_sum'],'utc':g.now()})
    print(g.now(),folder.name,f'C{c}',s['median']['steady_tok_s'],'target tok/s',flush=True)

def sweep(group,labels,original,points):
    folder=g.ROOT/group
    folder.mkdir(exist_ok=True)
    rows=[get(n) for n in labels]
    for row in rows: attest(row,[r for r in rows if r!=row],original)
    for c in points: stage(folder,rows,c,original)
    if len(rows)==1: oracle(rows[0])
    g.save(folder/'complete.json',{'utc':g.now(),'points':points,'replicas':[r[2] for r in rows]})

def stop(label):
    d,cfg,cid=get(label)
    r=g.inspect(cid)
    g.volume()
    if r['State']['Running']:
        if (d/'ready.json').is_file():
            try:
                compile_proof((d,cfg,cid))
                if cfg.get('prompt_tail_eager') and not (d/'runner-overlay.json').is_file():
                    target='/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py'
                    m=next(x for x in r['Mounts'] if x['Destination']==target)
                    source='model_runner_seed.py' if cfg.get('seeded_handoff') else 'model_runner_history.py' if cfg.get('canonical_engram_boundary') else 'model_runner_tail.py'
                    expected=g.sha(d/'payload'/source)
                    g.need(not m['RW'] and g.sha(m['Source'])==expected,'D runner mount differs')
                    records=[]
                    for rank in g.read(d/'ready.json')['rank_overlay']:
                        path=Path('/proc')/str(rank['pid'])/'root'/target[1:]
                        actual=g.sha(path)
                        g.need(actual==expected,('D worker runner differs',rank,actual))
                        records.append(dict(rank=rank['rank'],pid=rank['pid'],path=str(path),sha256=actual))
                    g.save(d/'runner-overlay.json',dict(utc=g.now(),cid=cid,mount=m,ranks=records))
            except (OSError,RuntimeError,StopIteration) as exc:
                g.append(d/'compile-or-overlay-errors.jsonl',dict(utc=g.now(),error=repr(exc)))
        g.save(d/'before-stop.json',g.summary(r))
        save_gzip(d/'engine.log.gz',log(cid))
        g.run('docker','stop','-t','45',cid,timeout=90)
        g.save(d/'after-stop.json',g.summary(g.inspect(cid)))
        from drain_devices import wait
        wait(cid,cfg['dies'],d/'release')

if __name__=='__main__':
    os.umask(0o077)
    cmd,*args=sys.argv[1:]
    if cmd=='stop': stop(args[0])
    elif cmd=='sweep': sweep(args[0],args[1].split(','),args[2]=='original',[int(s) for s in args[3].split(',')])
