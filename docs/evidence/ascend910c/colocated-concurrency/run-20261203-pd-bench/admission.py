"""Certify the actual P/D data path, then disable page fingerprints for the campaign."""
import hashlib
import json
import time
from contextlib import nullcontext
from pathlib import Path

import site_guard as g
from guard_requests import monitored
from pd_requests import audit_case, reader


def hash_state(*rows):
    state={}
    for row in rows:
        root=reader(row)
        g.need(not (root/'verify-on').exists(),'acceptance hashing still enabled')
        inventory=[]
        for pattern in ('source-job-*.json','P-*-rank*.json','D-*-rank*.json'):
            for path in sorted(root.glob(pattern)):
                stat=path.stat()
                inventory.append((path.name,stat.st_size,stat.st_mtime_ns))
        digest=hashlib.sha256(json.dumps(inventory).encode()).hexdigest()
        state[row[1]['role']]=dict(cid=row[2],files=len(inventory),inventory_sha256=digest,
                                  verify_on=False,producer_hash_thread_closed=(root/'verify-closed').is_file())
    return state


def review(folder,cases,cids):
    transcripts={}
    for name,response,expected in cases:
        ch,usage=response['choices'][0],response['usage']
        text=ch['text']
        n,m=expected
        g.need(ch['finish_reason']=='length' and len(ch['token_ids'])==m and
               (usage['prompt_tokens'],usage['completion_tokens'],usage['total_tokens'])==(n,m,n+m),
               ('invalid response length/usage',name,usage))
        g.need(text.strip() and '\ufffd' not in text and all(c.isprintable() or c.isspace() for c in text),
               ('invalid visible output',name))
        transcripts[name]=dict(text=text,text_sha256=hashlib.sha256(text.encode()).hexdigest())
    hashes={k:v['text_sha256'] for k,v in transcripts.items()}
    g.save(folder/'review-needed.json',dict(utc=g.now(),cids=cids,outputs=transcripts))
    previous=g.ROOT/'reviewed-texts.jsonl'
    reviewed={(v['case'],v['text_sha256']) for v in g.read(g.ROOT/'semantic-reference.json')}
    if previous.is_file():
        reviewed.update((v['case'],v['text_sha256']) for line in previous.read_text().splitlines() if (v:=json.loads(line)))
    if all((k.split('/')[-1],v) in reviewed for k,v in hashes.items()):
        g.save(folder/'semantic-review.json',dict(cids=cids,hashes=hashes,verdict='pass',basis='Full text matches the same individually reviewed fixture in semantic-reference.json or reviewed-texts.jsonl.'))
    print(g.now(),'SEMANTIC REVIEW',folder,flush=True)
    while not (folder/'semantic-review.json').is_file():
        time.sleep(3)
    result=g.read(folder/'semantic-review.json')
    g.need(result['cids']==cids and result['hashes']==hashes and result['verdict']=='pass',
           ('semantic review rejected or stale',result))
    for key,digest in hashes.items():
        g.append(previous,dict(case=key.split('/')[-1],text_sha256=digest,source=str(folder/'semantic-review.json')))


def admit(folder,p,d,oracle,transfer,length):
    root=folder/'accept'
    if (root/'pass.json').is_file():
        g.need(g.read(root/'pass.json')['cids']==[p[2],d[2]],'stale deployment admission')
        hash_state(p,d)
        return
    root.mkdir()
    keys=['short','1024-0','1024-1']+(['4096-0'] if length==4096 else [])
    requests=[]
    for row in (p,d):(reader(row)/'verify-on').touch(exist_ok=False)
    try:
        with monitored([p,d],folder/'accept-host.jsonl'):
            if transfer=='layerwise':
                from layer_accept import case
                from layer_broker import Broker
                context=Broker(p[1],d[1])
            else:context=nullcontext()
            with context as broker:
                for key in keys:
                    body=g.read(oracle/(key+'-request.json'))
                    baseline=g.read(oracle/(key+'-response.json'))
                    if transfer=='layerwise':case(root,p,d,key,baseline,body,broker)
                    else:audit_case(root,p,d,key,baseline,body)
                    answer=g.read(root/key/'d-response.json')
                    requests.append((key,answer,(len(body['prompt']),body['max_tokens'])))
    finally:
        for row in (p,d):(reader(row)/'verify-on').unlink(missing_ok=True)
    k5=None
    if d[1]['mode']=='k5':
        counts=[json.loads(l) for l in (d[0]/'diagnostic-per-request-counters.jsonl').read_text().splitlines()]
        wanted={g.read(root/k/'d-request.json')['request_id'] for k in keys}
        selected=[x for x in counts if x.get('request_id') in wanted]
        g.need(len(selected)==len(keys) and all(x['valid'] for x in selected),'isolated native K5 counters missing')
        diffs=[x['delta'] for x in selected]
        r,pr,ac=[sum(x['spec_decode_num_'+field+'_total'] for x in diffs) for field in ('drafts','draft_tokens','accepted_tokens')]
        k5=dict(rounds=r,proposed=pr,accepted=ac,acceptance=ac/pr if pr else 0,source_requests=len(selected))
        g.need(r>0 and 0<ac<=pr<=5*r and k5['acceptance']>=.35,('K5 serial acceptance below threshold',k5))
    review(root,requests,[p[2],d[2]])
    if transfer=='whole-block':(reader(p)/'verify-closed').touch(exist_ok=False)
    off=hash_state(p,d)
    g.save(root/'pass.json',dict(utc=g.now(),cids=[p[2],d[2]],cases=keys,cache_checked_ranks=8,
                                 sha_off=off,k5=k5,token_equality_observational=True))
