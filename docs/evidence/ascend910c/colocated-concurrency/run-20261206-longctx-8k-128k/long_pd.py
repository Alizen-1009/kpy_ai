"""Certify actual page contents and submitted model work, and join formal PD stage timings."""
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import time
import uuid

import admission
import long_load as lc
import pd_requests as pr
import run_pd
import site_guard as g
from repair_campaign import attest_connector

def dump_gz(path,obj):
    with gzip.open(path,'xt',compresslevel=2) as f:json.dump(obj,f,separators=(',',':'));f.write('\n')

def physical_links(folder,p,d):
    dies,owners=g.topology(g.run('npu-smi','info'))
    roles={}
    for row in (p,d):
        _,cfg,cid=row;events=[json.loads(l) for l in (pr.reader(row)/'transport-backend.jsonl').read_text().splitlines()]
        ranks=[]
        for w in g.read(row[0]/'ready.json')['rank_overlay']:
            i,di=w['rank'],w['die'];records=[e for e in events if e['rank']==i]
            init=[e for e in records if e['event']=='initialize'];regs=[e for e in records if e['event']=='register']
            pid=int(next(line for line in (Path('/proc')/str(w['pid'])/'status').read_text().splitlines() if line.startswith('NSpid:')).split()[-1])
            assert len(init)==1 and init[0]['protocol']=='ascend' and init[0]['handshake']=='P2PHANDSHAKE' and regs
            assert all(e['return_code']==0 and e['worker_pid']==pid for e in records)
            assert all(e['buffer_bytes']>0 for e in regs)
            assert [(a['cid'],a['pid']) for a in owners[di]]==[(cid,w['pid'])]
            assert di==2*i+(cfg['role']=='D')
            ranks.append(dict(rank=i,physical_die=di,card=dies[di]['card'],pci=dies[di]['bus'],worker_pid=w['pid'],handshake_port=cfg['kv_ports'][i],
                              driver_geometry=g.read(pr.reader(row)/f'geometry-rank{i}.json')))
        roles[cfg['role']]=dict(cid=cid,ranks=ranks,backend_events=events)
    g.save(folder/'rank-links.json',roles)
    attest_connector(folder,p,d)

def wait_fingerprint(row,role,remote_id,rank):
    base=pr.reader(row);key=hashlib.sha256(remote_id.encode()).hexdigest();path=base/f'{role}-{key}-rank{rank}.json'
    deadline=time.monotonic()+1800
    while not path.exists():
        if (base/'failures.jsonl').is_file():raise RuntimeError((base/'failures.jsonl').read_text()[-1500:])
        if time.monotonic()>deadline:raise TimeoutError(str(path))
        time.sleep(.25)
    return path

def compare_rank(out,rank,src,dst,wire,geometry):
    assert src['rank']==dst['rank']==rank and src['rid']==dst['rid']
    def idx(rows):
        it={(r['group'],r['name'],r['plane']):r for r in rows}
        assert len(rows)==len(it);return it
    s=idx(src['rows']);d=idx(dst['rows'])
    assert s.keys()==d.keys()
    live=set();cls=Counter();pages=0;logical=0
    for i,v in s.items():
        o=d[i]
        assert v['dtype']==o['dtype'] and v['shape'][1:]==o['shape'][1:] and v['spec']==o['spec']
        ps=v['pages'];ds=o['pages']
        assert ps and len(ps)==len(ds) and len({p['p_block'] for p in ps})==len(ps) and len({p['local_block'] for p in ds})==len(ds)
        for x,y in zip(ps,ds):
            assert x['p_block']==y['p_block'] and x['bytes']==y['bytes'] and x['sha256']==y['sha256'],(rank,i,x,y)
            pages+=1;logical+=y['bytes'];cls[v['spec']]+=1
            if y['nonzero']:live.add(v['spec'])
    assert live=={'DeepseekV41FullSpec','DeepseekV41SWASpec','DeepseekV41IndexerSpec','DeepseekV41CompressorStateSpec'},(rank,live)
    strides=geometry['slot_strides'];groups=geometry['slot_groups']
    physical=[len(set(blocks))*sum(st for st,grp in zip(strides,groups) if group in grp) for group,blocks in enumerate(wire['source_pages'])]
    assert len(physical)==12 and physical==wire['bytes_by_target_group'] and min(physical)>0
    return dict(rank=rank,checked_pages=pages,matches=pages,logical_checked_bytes=logical,wire_bytes=sum(physical),four_classes=dict(cls))

def gate_case(out,p,d,row):
    out.mkdir();n=row['prompt_tokens'];rid='pb-'+uuid.uuid4().hex;nout=1024
    front=lc.prepare(row,d[1]['name'],nout,{'request_id':rid})
    pp=pr.producer_payload(json.loads(front),p[1]);lc.archive(out/'p-request.json.gz',pp)
    before=lc.snapshots([p,d]);g.save(out/'metrics-before.json',before)
    pres=pr.post(p[1],pp,timeout=1800);lc.archive(out/'p-response.json.gz',pres)
    kv=pr.contract(pres.get('kv_transfer_params'),p[1]);remote=kv['remote_request_id']
    sp=[wait_fingerprint(p,'P',remote,i) for i in range(8)]
    opts=lc.prepare(row,d[1]['name'],nout,{'request_id':rid,'kv_transfer_params':kv})
    lc.archive(out/'d-request.json.gz',json.loads(opts))
    watch=lc.Deadlines(time.monotonic)
    try:rec,stream=lc.request(watch,('127.0.0.1',d[1]['port'],d[1]['name']),row,nout,0,opts,time.monotonic()+1800)
    finally:watch.close()
    lc.archive(out/'d-stream.json.gz',stream);g.save(out/'d-result.json',rec)
    assert not rec['error'],rec['error']
    from output_quality import screen
    g.save(out/'text-quality.json',screen(stream['text']))
    dp=[wait_fingerprint(d,'D',remote,i) for i in range(8)]
    allw=[];proof=[]
    for i,(src,dst) in enumerate(zip(sp,dp)):
        for role,path in [('P',src),('D',dst)]:
            with path.open('rb') as rf,gzip.open(out/f'{role}-rank{i}.json.gz','xb',compresslevel=2) as wf:shutil.copyfileobj(rf,wf)
        wire=[x for l in (pr.reader(d)/f'transfer-rank{i}.jsonl').read_text().splitlines() if (x:=json.loads(l))['p_request']==remote]
        assert len(wire)==1;w=wire[0]
        assert w['rank']==i and w['p_handshake_port']==p[1]['kv_ports'][i] and w['d_handshake_port']==d[1]['kv_ports'][i]
        allw.append(w)
        geo=g.read(pr.reader(p)/f'geometry-rank{i}.json')
        proof.append(compare_rank(out,i,g.read(src),g.read(dst),w,geo))
    lc.archive(out/'wire-receipts.json.gz',allw)
    work=pr.save_prompt_work(out,p,d,rid,n);boundary=pr.producer_boundary(pr.reader(p),rid,n)
    stats={role:pr.samples(pr.reader(engine),rid) for role,engine in [('P',p),('D',d)]}
    assert all(s['local_compute']==1 and s['external']==n-1 and s['local_cache']==0 for s in stats['D'][0])
    pr.tail_evidence(out,d,rid);g.save(out/'model-stage-timing.json',stats)
    g.save(out/'idle-after.json',lc.idle([p,d]));after=lc.snapshots([p,d]);g.save(out/'metrics-after.json',after)
    delta={k:after[d[1]['name']][k]-before[d[1]['name']][k] for k in ('target','rounds','proposed','accepted')}
    assert delta['target']==nout and 0<=delta['accepted']<=delta['proposed']<=5*delta['rounds'] and delta['proposed']>0
    g.save(out/'pass.json',dict(utc=g.now(),rid=rid,remote_request_id=remote,input_tokens=n,output_tokens=nout,
                               rank_checks=proof,model_work=work,producer_boundary=boundary,d_counters=delta,
                               wire_bytes=sum(v['wire_bytes'] for v in proof),match_fraction=1.0))

def gate(folder,p,d):
    root=folder/'admission';root.mkdir()
    physical_links(folder,p,d)
    for row in (p,d):
        a=pr.reader(row);assert a.exists() and not (a/'verify-on').exists() and not (a/'verify-closed').exists()
        (a/'verify-on').touch(exist_ok=False)
    try:
        for row in lc.corpus('admission'):
            print(g.now(),'SHA admission',row['id'],flush=True)
            gate_case(root/row['id'],p,d,row)
    finally:
        for row in (p,d):(pr.reader(row)/'verify-on').unlink(missing_ok=True)
        (pr.reader(p)/'verify-closed').touch(exist_ok=True)
    time.sleep(1)
    g.save(root/'pass.json',dict(utc=g.now(),hash_off=admission.hash_state(p,d),cids=[p[2],d[2]],lengths=[64,8405,126950]))

def start_offsets(folder,p,d):
    files=run_pd.scenario_sources(folder,p,d)
    return files,{k:v.stat().st_size if v.exists() else 0 for k,v in files.items()}

def breakdown(folder,p,d,paths,starts,length):
    data=run_pd.collect(folder,paths,starts)
    assert not data['p-failures'] and not data['d-failures']
    def uid(s):
        a=re.findall(r'pb-[0-9a-f]{32}',s);assert len(a)==1;return a[0]
    records=[json.loads(l) for l in (folder/'requests.jsonl').read_text().splitlines()]
    fr={r['seq']:r for r in data['frontend']};assert len(fr)==len(records)
    keyed={k:{uid(r['rid']):r for r in data[k]} for k in ('p-boundary','p-prefill','d-prefill','p-finished','d-finished')}
    work={k:defaultdict(list) for k in ('p','d')}
    for k in work:
        for row in data[k+'-prompt-work']:work[k][uid(row['rid'])].append(row)
    wire=defaultdict(list)
    for i in range(8):
        for x in data['x'+str(i)]:
            assert x['rank']==i and x['p_handshake_port']==p[1]['kv_ports'][i] and x['d_handshake_port']==d[1]['kv_ports'][i]
            wire[uid(x['p_request'])].append(x)
    details=[]
    for rec in records:
        rid=fr[rec['seq']]['rid'];assert fr[rec['seq']]['ok'] and not rec['error']
        model=pr.verify_prompt_work({k:v[rid] for k,v in work.items()},length)
        boundary=keyed['p-boundary'][rid];ds=keyed['d-prefill'][rid]
        assert boundary['prompt']==boundary['processed']==length-1 and ds['external']==length-1 and ds['local_compute']==1 and ds['local_cache']==0
        ts=wire[rid];assert {t['rank'] for t in ts}==set(range(8)) and len(ts)==8 and all(len(t['bytes_by_target_group'])==12 and min(t['bytes_by_target_group'])>0 for t in ts)
        pairs=[(x['sync_start_ns'],x['sync_end_ns']) for x in ts];wall=(max(b for a,b in pairs)-min(a for a,b in pairs))/1e9
        size=sum(sum(x['bytes_by_target_group']) for x in ts)
        pw=keyed['p-finished'][rid];dw=keyed['d-finished'][rid]
        blocked=run_pd.overlap_seconds(pairs+[(round(pw['queued_s']*1e9),round(pw['first_token_s']*1e9))],dw['queued_s'],dw['scheduled_s'])
        row=dict(id=rec['id'],rid=rid,model_work=model,p_queue_s=pw['queue_s'],p_compute_s=pw['prefill_s'],
                 wire_s=wall,wire_bytes=size,wire_GBs=size/wall/1e9,d_queue_net_s=max(0,dw['queue_s']-blocked),
                 d_queue_inclusive_s=dw['queue_s'],d_tail_s=dw['prefill_s'],d_decode_s=dw['decode_s'])
        g.append(folder/'request-breakdown.jsonl',row);details.append(row)
    fields=('p_queue_s','p_compute_s','wire_s','wire_bytes','wire_GBs','d_queue_net_s','d_queue_inclusive_s','d_tail_s','d_decode_s')
    agg={k:{'mean':lc.avg([r[k] for r in details]),'p50':lc.quant([r[k] for r in details],.5),'p95':lc.quant([r[k] for r in details],.95)} for k in fields}
    g.save(folder/'pd-breakdown.json',dict(requests=len(details),stats=agg,sum_wire_bytes=sum(r['wire_bytes'] for r in details)))
    return agg
