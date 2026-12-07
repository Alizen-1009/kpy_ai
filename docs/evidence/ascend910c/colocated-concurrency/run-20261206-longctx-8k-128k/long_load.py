"""Finite closed-loop SSE measurement. All clocks and clients run on the 910C host."""
import argparse
import concurrent.futures
import contextlib
import gzip
import hashlib
import json
import math
import os
import re
import statistics
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import site_guard as g
from colocated_load import Deadlines

LIMIT=1800
CASES=[(8405,1),(8405,4),(8405,8),(16734,8),(31805,4),(63517,4),(126950,4)]
KEYS={'target':'generation_tokens_total','input':'prompt_tokens_total','preempt':'num_preemptions_total',
      'rounds':'spec_decode_num_drafts_total','proposed':'spec_decode_num_draft_tokens_total',
      'accepted':'spec_decode_num_accepted_tokens_total','by_pos':'spec_decode_num_accepted_tokens_per_pos_total',
      'run':'num_requests_running','wait':'num_requests_waiting','kv':'kv_cache_usage_perc'}
def utc():return g.now()
def compact(x):return json.dumps(x,separators=(',',':'),ensure_ascii=False).encode()
def archive(path,obj):
    with gzip.open(path,'xb',compresslevel=2) as f:f.write(compact(obj)+b'\n')
def quant(values,p):
    v=sorted(values)
    if not v:return None
    z=(len(v)-1)*p;a=math.floor(z);return v[a]+(v[min(a+1,len(v)-1)]-v[a])*(z-a)
def avg(v):return statistics.fmean(v) if v else None

def corpus(key):
    root=g.ROOT/'corpus'
    m=g.read(root/'manifest.json');spec=m['sets'][key];path=root/spec['file']
    g.need(g.sha(path)==spec['sha256'],('corpus hash',key))
    with gzip.open(path,'rb') as f:rows=[json.loads(l) for l in f]
    for row,reference in zip(rows,spec['records'],strict=True):
        g.need(row['id']==reference['id'] and len(row['prompt'])==row['prompt_tokens'] and hashlib.sha256(compact(row['prompt'])).hexdigest()==reference['token_ids_sha256'],'prompt length/hash')
    return rows

def snapshots(rows,out=None):
    data={}
    for _,cfg,_ in rows:
        name=cfg['name'];body=g.http(cfg['port'],'/metrics',timeout=8)
        if out:
            with gzip.open(out/(name+'.prom.gz'),'xt',compresslevel=2) as f:f.write(body)
        values=defaultdict(list)
        for line in body.splitlines():
            if not line.startswith('vllm:'):continue
            fam=line[5:].partition('{')[0].split()[0]
            if fam in KEYS.values():values[fam].append(float(line.split()[-1]))
        for fam in ('generation_tokens_total','prompt_tokens_total','kv_cache_usage_perc','num_preemptions_total','num_requests_waiting','num_requests_running'):
            g.need(len(values[fam])==1,(name,fam,values[fam]))
        data[name]={k:sum(values[fam]) if fam in values and values[fam] else None for k,fam in KEYS.items()}
    return data

class Sampler:
    def __init__(self,rows,out):
        self.rows=rows;self.out=out;self.done=threading.Event();self.obs=[];self.hbm=[];self.errors=[]
    def loop(self,kind):
        try:
            with gzip.open(self.out/(kind+'.jsonl.gz'),'xt',compresslevel=2) as f:
                while not self.done.is_set():
                    start=time.monotonic()
                    try:
                        t=time.monotonic_ns()
                        if kind=='metrics-samples':
                            val=snapshots(self.rows);self.obs.append((t,val));obj=dict(metrics=val)
                        else:
                            raw=g.run('npu-smi','info',timeout=10)
                            dies,owners=g.topology(raw)
                            ram=Path('/proc/meminfo').read_text()
                            mem=int(re.search(r'^MemAvailable:\s+(\d+)',ram,re.M)[1])
                            self.hbm.append((t,mem,{d:v['hbm_mib'] for d,v in dies.items()}))
                            for _,cfg,cid in self.rows:
                                for die in cfg['dies']:
                                    g.need(owners.get(die) and all(x['cid']==cid for x in owners[die]),('missing/foreign worker',die))
                            g.need(mem>96*1024**2,('host RAM low',mem))
                            obj=dict(npu_smi=raw,mem_available_kib=mem)
                        f.write(json.dumps(dict(utc=utc(),monotonic_ns=t,**obj))+'\n')
                    except Exception as e:
                        self.errors.append([kind,utc(),repr(e)])
                        f.write(json.dumps(dict(utc=utc(),error=repr(e)))+'\n')
                    self.done.wait(max(0,1.5-(time.monotonic()-start)))
        except BaseException as e:self.errors.append([kind,utc(),repr(e)])
    def __enter__(self):
        self.threads=[threading.Thread(target=self.loop,args=(k,)) for k in ('hardware','metrics-samples')]
        for t in self.threads:t.start()
        return self
    def __exit__(self,*args):
        self.done.set()
        for t in self.threads:t.join()
    def peaks(self,lo,hi):
        hw=[(mem,h) for t,mem,h in self.hbm if lo<=t<=hi]
        obs=[v for t,v in self.obs if lo<=t<=hi]
        if not hw or not obs:return dict(sample_counts=[len(hw),len(obs)],errors=self.errors)
        per={di:max(h[di] for _,h in hw) for di in range(16)}
        engines={cfg['name']:{k:max(v[cfg['name']][k] for v in obs) for k in ('kv','wait','run')} for _,cfg,_ in self.rows}
        mine=[d for _,cfg,_ in self.rows for d in cfg['dies']]
        return dict(sample_counts=[len(hw),len(obs)],per_die_peak_mib=per,selected_die_peak_mib=max(per[d] for d in mine),
                    host_available_min_gib=min(mem for mem,_ in hw)/1024**2,engines=engines,
                    kv_peak_pct=max(v['kv'] for v in engines.values())*100,errors=self.errors)

def prepare(row,name,nout,extra=None):
    body=dict(model=name,prompt=row['prompt'],temperature=0.,max_tokens=nout,min_tokens=nout,ignore_eos=True,
              stream=True,stream_options={'include_usage':True},add_special_tokens=False)
    if extra:body.update(extra)
    return compact(body)

def request(watch,ep,row,nout,seq,body,hard_end):
    start=time.monotonic_ns();end=start
    deadline=min(start/1e9+LIMIT,hard_end)
    u=finish=error=None;texts=[];chunks=[];events=[];done=False
    try:
        with watch.connection(ep,lambda:deadline) as conn:
            conn.request('POST','/v1/completions',body,{'Content-Type':'application/json','X-Bench-Seq':str(seq)})
            with conn.getresponse() as response:
                if response.status!=200:
                    raise RuntimeError(('HTTP',response.status,response.read(4096).decode(errors='replace')))
                g.need(response.status==200 and response.getheader('Content-Type','').startswith('text/event-stream'),('not SSE',response.status))
                for raw in response:
                    raw=raw.rstrip(b'\r\n')
                    if not raw:continue
                    if not raw.startswith(b'data:'):continue
                    arrived=time.monotonic_ns();data=raw[5:].lstrip()
                    if data==b'[DONE]':
                        done=True;end=arrived;events.append((arrived,'[DONE]'));break
                    msg=json.loads(data);events.append((arrived,msg))
                    g.need('error' not in msg,('SSE error',msg.get('error')))
                    if msg.get('usage') is not None:u=msg['usage']
                    for ch in msg.get('choices',[]):
                        g.need(ch.get('index',0)==0,'multiple outputs')
                        if ch.get('text'):
                            texts.append(ch['text']);chunks.append(arrived)
                        if ch.get('finish_reason'):finish=ch['finish_reason']
        txt=''.join(texts)
        g.need(done and finish=='length' and chunks and txt.strip() and '\ufffd' not in txt and all(c.isprintable() or c.isspace() for c in txt),'stream finish/text')
        g.need(u and (u['prompt_tokens'],u['completion_tokens'],u['total_tokens'])==(row['prompt_tokens'],nout,row['prompt_tokens']+nout),('usage',u))
    except Exception as exc:
        if not done:end=time.monotonic_ns()
        error=repr(exc)
    out=''.join(texts);ms=(end-start)/1e6
    intervals=[(y-x)/1e6 for x,y in zip(chunks,chunks[1:])]
    ttft=(chunks[0]-start)/1e6 if chunks else None
    rec=dict(seq=seq,id=row['id'],prompt_sha256=row['token_ids_sha256'],model=ep[2],port=ep[1],start_ns=start,end_ns=end,
             ttft_ms=ttft,latency_s=ms/1000,tpot_ms=(ms-ttft)/(nout-1) if ttft is not None and nout>1 else None,
             itl_ms=avg(intervals),itl_intervals=len(intervals),itl_sum_ms=sum(intervals),chunk_count=len(chunks),usage=u,prompt_tokens=(u or {}).get('prompt_tokens'),completion_tokens=(u or {}).get('completion_tokens'),
             finish_reason=finish,done=done,nonempty_text=bool(out.strip()),text_head=out[:180],text_tail=out[-180:],
             text_sha256=hashlib.sha256(out.encode()).hexdigest(),error=error)
    return rec,dict(id=row['id'],clock='host monotonic_ns',events=events,text=out)

def idle(rows):
    return {cfg['name']:g.idle(cfg['port'],cfg['name']) for _,cfg,_ in rows}

def phase(out,rows,inputs,concurrency,endpoints,nout,hard_end=None):
    out.mkdir();(out/'streams').mkdir();before_dir=out/'metrics-before';after_dir=out/'metrics-after'
    before_dir.mkdir();after_dir.mkdir()
    tick=time.monotonic_ns();real=time.time_ns();tick2=time.monotonic_ns()
    g.save(out/'clock-sync.json',dict(wall_epoch_ns=real,monotonic_before=tick,monotonic_after=tick2))
    hard_end=hard_end or time.monotonic()+3600
    planned=[(i,row,[prepare(row,ep[2],nout) for ep in endpoints]) for i,row in enumerate(inputs)]
    g.save(out/'plan.json',dict(utc=utc(),C=concurrency,requests=len(inputs),ids=[q['id'] for q in inputs],output=nout,
        endpoints=endpoints,client_options=dict(stream=True,ignore_eos=True,min_tokens=nout,max_tokens=nout,temperature=0,add_special_tokens=False,include_usage=True,request_timeout=LIMIT,point_timeout=3600)))
    b=snapshots(rows,before_dir);rec=[];lock=threading.Lock();queue=iter(planned)
    def worker(worker_id):
        while True:
            with lock:job=next(queue,None)
            if job is None:return
            i,row,bodies=job
            idx=(i if out.name=='warmup' else worker_id)%len(endpoints)
            ep=endpoints[idx];body=bodies[idx]
            item,data=request(watch,ep,row,nout,i,body,hard_end)
            with lock:
                rec.append(item);g.append(out/'requests.jsonl',item)
            archive(out/'streams'/(row['id']+'.json.gz'),data)
            if item['error']:return
    watch=Deadlines(time.monotonic)
    try:
        with Sampler(rows,out) as samp,concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures=[pool.submit(worker,i) for i in range(concurrency)]
            for f in futures:f.result()
    finally:watch.close()
    # Native stats may publish slightly after the final SSE. Never send more work to align counters.
    expected=Counter()
    for item in rec:
        if not item['error']:expected[item['model']]+=item['completion_tokens']
    settle_end=min(hard_end,time.monotonic()+45)
    while True:
        current=snapshots(rows)
        targets={cfg['name']:(expected['pd-bench'] if cfg.get('role')=='D' else expected[cfg['name']]) for _,cfg,_ in rows if cfg.get('role')!='P'}
        alignment={n:dict(expected=w,measured=current[n]['target']-b[n]['target']) for n,w in targets.items()}
        g.append(out/'counter-settle.jsonl',dict(utc=utc(),aligned=alignment))
        if all(v['expected']==v['measured'] for v in alignment.values()) or time.monotonic()>=settle_end:break
        time.sleep(1)
    g.save(out/'idle-after.json',idle(rows))
    # Scrapes enclose only this phase; all endpoints are idle at both boundaries.
    a=snapshots(rows,after_dir)
    diffs={n:{k:a[n][k]-b[n][k] if a[n][k] is not None and b[n][k] is not None else None for k in KEYS if k not in ('run','wait','kv')} for n in b}
    g.save(out/'counter-deltas.json',diffs)
    lo=min(r['start_ns'] for r in rec);hi=max(r['end_ns'] for r in rec);wall=(hi-lo)/1e9
    good=[r for r in rec if not r['error']]
    total=sum(r['completion_tokens'] for r in good);prompts=sum(r['prompt_tokens'] for r in good)
    names=[cfg['name'] for _,cfg,_ in rows if cfg.get('role')!='P'];native={k:sum(diffs[n][k] or 0 for n in names) for k in ('target','proposed','rounds','accepted','by_pos')}
    rounds=native['rounds'];proposed=native['proposed'];accepted=native['accepted']
    n_itl=sum(r['itl_intervals'] for r in good);t=[r['ttft_ms'] for r in good];l=[r['latency_s'] for r in good]
    peaks=samp.peaks(lo,hi);errors=[dict(id=r['id'],error=r['error']) for r in rec if r['error']]
    valid=(len(good)==len(inputs) and all(v['expected']==v['measured'] for v in alignment.values()) and total==native['target'] and 0<=accepted<=proposed<=5*rounds and proposed>0 and accepted==native['by_pos'] and not peaks['errors'] and min(peaks['sample_counts'])>0)
    result=dict(status='pass' if valid else 'failed',utc=utc(),planned=len(inputs),attempted=len(rec),successful=len(good),failed=len(errors),unattempted=len(inputs)-len(rec),errors=errors,concurrency=concurrency,
        first_send_ns=lo,last_done_ns=hi,wall_s=wall,prompt_tokens=prompts,target_tokens=total,output_tok_s=total/wall,total_tok_s=(total+prompts)/wall,latency_mean_s=avg(l),latency_p50_s=quant(l,.5),latency_p99_s=quant(l,.99),
        ttft_mean_ms=avg(t),ttft_p50_ms=quant(t,.5),ttft_p95_ms=quant(t,.95),tpot_mean_ms=avg([r['tpot_ms'] for r in good]),itl_mean_ms=sum(r['itl_sum_ms'] for r in good)/n_itl if n_itl else None,
        metrics_target_tok_s=native['target']/wall,native_target=native['target'],rounds=rounds,proposed=proposed,accepted=accepted,accept_rate=accepted/proposed if proposed else None,avg_accept_len=1+accepted/rounds if rounds else None,
        preemptions=sum(d['preempt'] or 0 for d in diffs.values()),resources=peaks)
    g.save(out/'result.json',result)
    return result

def endpoints(rows):
    if any(cfg.get('role')=='P' for _,cfg,_ in rows):return [('127.0.0.1',18675,'pd-bench')]
    return [('127.0.0.1',cfg['port'],cfg['name']) for _,cfg,_ in rows]

def point(folder,key,rows):
    out=folder/key;out.mkdir();case=int(key.split('-')[1]);length,c=CASES[case-1]
    all_rows=corpus(key);eps=endpoints(rows);hard=time.monotonic()+3600
    g.save(out/'idle-before.json',idle(rows))
    warm=[r for r in all_rows if r['phase']=='warmup'];formal=[r for r in all_rows if r['phase']=='formal']
    assert len(warm)==2 and len(formal)==10*c and all(r['prompt_tokens']==length for r in all_rows)
    print(utc(),folder.name,key,'warmup',flush=True)
    def measure(name,batch,concurrency):
        if not any(cfg.get('role')=='P' for _,cfg,_ in rows):
            return phase(out/name,rows,batch,concurrency,eps,1024,hard)
        import admission, long_pd
        p,d=rows
        before=admission.hash_state(p,d)
        paths,starts=long_pd.start_offsets(folder,p,d)
        res=phase(out/name,rows,batch,concurrency,eps,1024,hard)
        after=admission.hash_state(p,d)
        g.save(out/name/'hash-off.json',dict(before=before,after=after))
        g.need(before==after,'debug page hash generated during measurement')
        if res['status']=='pass':long_pd.breakdown(out/name,p,d,paths,starts,length)
        else:
            import run_pd
            run_pd.collect(out/name,paths,starts)
        return res
    wa=measure('warmup',warm,min(2,c))
    g.need(wa['status']=='pass',('warmup failed',out,wa['errors']))
    print(utc(),folder.name,key,'formal',flush=True)
    result=measure('formal',formal,c)
    g.need(result['status']=='pass',('formal failed',out,result['errors']))
    print(utc(),folder.name,key,result['output_tok_s'],'target tok/s',flush=True)
    return result
