import gzip,json,os,shutil,sys
from collections import Counter
from pathlib import Path
import urllib.request
import site_guard as g
from launch_cache_probe import launch
from engine_watch import get,attest,compile_proof,stop
from guard_requests import monitored

def main():
    os.umask(0o077)
    g.need(bool(list(g.ROOT.glob('trial*/complete.json'))),'microbenchmark has not completed')
    label=sys.argv[1]
    active_original='--original-running' in sys.argv[2:]
    if active_original:
        a=g.ROOT.with_name(g.ROOT.name.replace('-b-interconnect','-a-patched'))
        restored=a/'original-restored'
        previous=g.read(restored/'complete.json')
        identity=g.read(restored/'restarted.json')['State']
        baseline=g.original_signature()
        g.need(baseline==dict(cid=previous['cid'],started=identity['StartedAt'],pid=identity['Pid'],
                              metrics=previous['idle'][-1]['metrics']),'restored original PID/start or traffic changed')
        ledger=g.ROOT/'original-start.json'
        if ledger.exists():g.need(g.read(ledger)==baseline,'B original baseline drift')
        else:g.save(ledger,baseline)
    d=launch(label,'spec0','left',active_original)
    row=get(label)
    try:
        attest(row,[],active_original)
        cfg=row[1]
        capture=d/'request-cache'
        capture.mkdir()
        with gzip.open(g.ROOT/'prompts.jsonl.gz','rt') as f: ids=sum((json.loads(next(f))['prompt'] for _ in range(4)),[])
        for n in (23,1023,1024,4095,4096):
            body={'request_id':f'kvprobe-{n}','model':cfg['name'],'prompt':ids[:n],'min_tokens':1,'max_tokens':1,
                  'ignore_eos':True,'return_token_ids':True,'add_special_tokens':False,'temperature':0}
            g.save(capture/f'{n}-request.json',body)
            q=urllib.request.Request(f"http://127.0.0.1:{cfg['port']}/v1/completions",json.dumps(body).encode(),{'Content-Type':'application/json'})
            try:
                with monitored([row],capture/'request-host.jsonl',active_original):
                    with g.HTTP.open(q,timeout=1200) as response: result=json.load(response)
            except Exception as exc:
                g.append(capture/'failed-requests.jsonl',{'utc':g.now(),'length':n,'error':repr(exc),
                         'response':exc.read().decode(errors='replace') if hasattr(exc,'read') else None})
                raise
            g.save(capture/f'{n}-response.json',result)
            g.need(result['usage']['prompt_tokens']==n and result['usage']['completion_tokens']==1,'cache observation request')
            g.idle(cfg['port'],cfg['name'])
        for path in (d/'runtime/workspace').glob('cache-*.jsonl'):shutil.copy2(path,capture/path.name)
        requests=list(map(json.loads,(capture/'cache-requests.jsonl').read_text().splitlines()))
        g.need(len(requests)==5,'missing completed requests')
        result=[]
        for req in requests:
            groups=req['retained_blocks'];n=req['prompt']
            g.need(req['in_flight']>=0 and req['computed']-req['in_flight']==req['processed']==n
                   and len(groups)==12 and all(groups),'incorrect completed cache boundary')
            ranks=[]
            for rank in range(8):
                ranksrc=list(map(json.loads,(capture/f'cache-rank{rank}.jsonl').read_text().splitlines()))
                planes={(r['group'],r['name'],r['plane']):r for r in ranksrc}
                slots={};logical=Counter();physical_pages={}
                for (i,name,plane),r in planes.items():
                    ids=[bid for bid in groups[i] if bid!=0]
                    g.need(all(0<bid<r['num_blocks'] for bid in ids),'page outside allocation')
                    slots[i,r['slot']]=r['stride_bytes']
                    for bid in ids:
                        key=(r['slot'],bid)
                        g.need(physical_pages.setdefault(key,r['stride_bytes'])==r['stride_bytes'],'different strides for one physical page')
                    logical[r['spec']]+=len(ids)*r['page_content_bytes']
                g.need(len(logical)==4 and set(i for i,_ in slots)==set(range(12)),'missing cache categories')
                padded=sum(physical_pages.values())
                ranks.append({'rank':rank,'slot_bytes':padded,'logical_plane_page_bytes':dict(logical),
                              'distinct_physical_slot_pages':len(physical_pages),'physical_slot_page_bytes':{str(k):sum(v for (slot,bid),v in physical_pages.items() if slot==k) for k in {slot for slot,bid in physical_pages}},
                              'group_non_null_page_counts':[sum(b!=0 for b in ids) for ids in groups]})
            result.append({'prompt_tokens_computed':n,'ranks':ranks,'all_rank_slot_bytes':sum(r['slot_bytes'] for r in ranks),
                          'all_rank_plane_bytes':sum(sum(r['logical_plane_page_bytes'].values()) for r in ranks)})
        g.save(capture/'bytes.json',result)
        compile_proof(row)
    finally:
        capture=d/'request-cache'
        capture.mkdir(exist_ok=True)
        for path in (d/'runtime/workspace').glob('cache-*.jsonl'):shutil.copy2(path,capture/path.name)
        stop(label)
    g.snapshot(g.ROOT/'cache-probe-postflight.jsonl',expected_original=active_original)
    g.save(g.ROOT/'B-cache-complete.json',{'utc':g.now(),'directory':str(capture)})
if __name__=='__main__':main()
