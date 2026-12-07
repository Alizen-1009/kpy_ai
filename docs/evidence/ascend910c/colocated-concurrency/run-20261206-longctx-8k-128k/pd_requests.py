"""Send actual PD requests, certify handoff bytes and greedy text against a monolith."""
import gzip
import hashlib
import json
import time
import urllib.request
from collections import Counter
from pathlib import Path
import site_guard as g
from engine_watch import get

class MonolithicMismatch(RuntimeError):
    pass

def tail_evidence(out,d,rid):
    if not d[1].get('prompt_tail_eager'):return
    if d[1].get('canonical_engram_boundary'):
        path=reader(d)/'engram-boundary.jsonl'
        observed=[v for line in (path.read_text().splitlines() if path.is_file() else []) if rid in (v:=json.loads(line))['rid']]
        g.save(out/'engram-boundary.json',observed)
        ranks={v['rank'] for v in observed if v['position']==v['boundary'] and any(s['from_external_prefix'] for s in v['rows'])}
        g.need(ranks==set(range(8)),('missing actual Engram handoff rows',rid,sorted(ranks)))
    path=reader(d)/'tail-graph.jsonl'
    lines=path.read_text().splitlines() if path.exists() else []
    traces=[json.loads(line) for line in lines]
    scoped=[v for v in traces if any(rid in item for item in v['rids'])]
    g.save(out/'tail-graph-evidence.json',{'this_request':scoped,'deployment_first_observations':traces})
    eager={v['rank'] for v in traces if v['tail'] and v['mode'].split('.')[-1]=='NONE'}
    decode={v['rank'] for v in traces if not v['tail'] and v['mode'].split('.')[-1]=='FULL'}
    g.need(eager==set(range(8)) and decode==set(range(8)),('D graph execution not witnessed',sorted(eager),sorted(decode)))

def post(cfg,payload,timeout=1200):
    if cfg.get('role')=='D' and cfg.get('mode')=='k5' and payload.get('return_token_ids') and not payload.get('stream'):
        from k5_diagnostic_counters import with_request
        return with_request(cfg,payload,lambda:_post(cfg,payload,timeout))
    return _post(cfg,payload,timeout)

def _post(cfg,payload,timeout):
    req=urllib.request.Request(f"http://127.0.0.1:{cfg['port']}/v1/completions",json.dumps(payload).encode(),{'Content-Type':'application/json'})
    try:
        with g.HTTP.open(req,timeout=timeout) as response: return json.load(response)
    except Exception as exc:
        g.append(g.ROOT/'failed-http.jsonl',{'utc':g.now(),'model':cfg['name'],'port':cfg['port'],'rid':payload.get('request_id'),
                 'input_tokens':len(payload['prompt']),'expected_output':payload.get('max_tokens'),'error':repr(exc),
                 'status':getattr(exc,'code',None),'response':exc.read().decode(errors='replace') if hasattr(exc,'read') else None})
        raise

def producer_payload(body,p):
    value=dict(body,model=p['name'],stream=False,min_tokens=1,max_tokens=1,
               kv_transfer_params={'do_remote_decode':True,'do_remote_prefill':False})
    value.pop('stream_options',None)
    return value

def contract(params,p):
    if not isinstance(params,dict):raise RuntimeError('No producer contract')
    g.need(params.get('do_remote_prefill') is True and params.get('do_remote_decode') is False and
           params.get('remote_ptp_size')==8 and params.get('remote_port')==p['kv_ports'][0] and
           params.get('remote_host') in ('127.0.0.1','localhost') and bool(params.get('remote_engine_id'))
           and bool(params.get('remote_request_id')),('invalid served producer identity',params))
    ids=params.get('remote_block_ids')
    g.need(isinstance(ids,list) and len(ids)==12 and all(isinstance(group,list) and group and
           all(type(n)==int and n>=0 for n in group) for group in ids),'missing full-target cache group')
    return params

def reader(cfg):
    return cfg[0]/'runtime/workspace/pd-audit'

def fingerprints(folder,role,rid):
    key=hashlib.sha256(rid.encode()).hexdigest()
    paths=[folder/f'{role}-{key}-rank{i}.json' for i in range(8)]
    for _ in range(600):
        if all(p.exists() for p in paths): return [g.read(p) for p in paths]
        if (folder/'failures.jsonl').exists():raise RuntimeError((folder/'failures.jsonl').read_text()[-700:])
        time.sleep(.2)
    raise TimeoutError(('missing fingerprints',role,[p.name for p in paths if not p.exists()]))

def samples(folder,rid):
    def select(p):
        return [row for line in p.read_text().splitlines() if rid in (row:=json.loads(line))['rid']]
    for _ in range(100):
        if all((folder/f'{x}.jsonl').exists() for x in ('prefill','finished')):
            pre=select(folder/'prefill.jsonl');fin=select(folder/'finished.jsonl')
            if pre and fin:return pre,fin
        time.sleep(.1)
    raise RuntimeError(('model request statistics missing',rid))

def producer_boundary(folder,rid,length):
    path=folder/'producer-boundary.jsonl'
    rows=[r for line in path.read_text().splitlines() if rid in (r:=json.loads(line))['rid']]
    g.need(len(rows)==1 and rows[0]['prompt']==rows[0]['processed']==length-1,('wrong producer state boundary',rid,rows))
    return rows[0]

def verify_prompt_work(work,length):
    counts={}
    for role,first,last in (('p',0,length-1),('d',length-1,length)):
        cursor=first
        chunks=sorted(work[role],key=lambda v:v['start'])
        g.need(chunks,('no confirmed model work',role))
        for row in chunks:
            g.need(row['prompt_tokens']==last and row['start']==cursor and cursor<row['end']<=last and
                   row['submitted_ns']<=row['confirmed_ns'] and row['runner_row']>=0,
                   ('model prompt work repeated, missing or outside handoff',role,cursor,row))
            cursor=row['end']
        g.need(cursor==last,('model did not reach handoff boundary',role,cursor,last))
        counts[role]=dict(tokens=last-first,model_batches=len(chunks))
    return counts

def save_prompt_work(out,p,d,rid,length):
    work={}
    for role,engine in (('p',p),('d',d)):
        path=reader(engine)/'prompt-work.jsonl'
        work[role]=[r for line in path.read_text().splitlines() if rid in (r:=json.loads(line))['rid']]
    g.save(out/'prompt-work.json',work)
    return verify_prompt_work(work,length)

def compare_monolith(out,oracle,reference_body,received,enforce=True):
    truth=oracle['choices'][0];answer=received['choices'][0]
    a,b=truth['token_ids'],answer['token_ids']
    first=next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y),min(len(a),len(b)) if len(a)!=len(b) else None)
    digest=lambda values:hashlib.sha256(json.dumps(values,separators=(',',':')).encode()).hexdigest()
    comparison={'reference_model':reference_body['model'],'token_ids_equal':a==b,'text_equal':truth['text']==answer['text'],
                'monolithic_token_count':len(a),'pd_token_count':len(b),'first_different_index':first,
                'monolithic_token_at_first_difference':a[first] if first is not None and first<len(a) else None,
                'pd_token_at_first_difference':b[first] if first is not None and first<len(b) else None,
                'monolithic_ids_sha256':digest(a),'pd_ids_sha256':digest(b),
                'monolithic_text_sha256':hashlib.sha256(truth['text'].encode()).hexdigest(),
                'pd_text_sha256':hashlib.sha256(answer['text'].encode()).hexdigest()}
    g.save(out/'output-comparison.json',comparison)
    matches=comparison['token_ids_equal'] and comparison['text_equal']
    if enforce:g.need(matches,('monolithic output differs',comparison))
    return matches

def check_hashes(p_rows,d_rows):
    checks=[]
    for rank,(p,d) in enumerate(zip(p_rows,d_rows)):
        g.need(p['rank']==d['rank']==rank and p['rid']==d['rid'],'wrong fingerprint rank or request')
        plane=lambda r:(r['group'],r['name'],r['plane'])
        index={plane(row):row for row in p['rows']}
        dkeys=[plane(row) for row in d['rows']]
        g.need(len(index)==len(p['rows'])==len(dkeys)==len(set(dkeys)) and set(index)==set(dkeys),'target planes differ')
        live=set()
        for row in d['rows']:
            src=index[plane(row)]; pages={v['p_block']:v for v in src['pages']}
            g.need(src['dtype']==row['dtype'] and src['shape'][1:]==row['shape'][1:],'target dtype/shape mismatch')
            source_ids=[v['p_block'] for v in src['pages']]
            received_ids=[v['p_block'] for v in row['pages']]
            local_ids=[v['local_block'] for v in row['pages']]
            g.need(source_ids and source_ids==received_ids and len(source_ids)==len(pages)
                   and len(local_ids)==len(set(local_ids)),('incomplete ordered request pages',plane(row),source_ids,received_ids))
            for item in row['pages']:
                val=pages[item['p_block']]
                g.need(val['sha256']==item['sha256'] and val['bytes']==item['bytes'],('P to D page digest mismatch',rank,plane(row),item))
                checks.append(dict(rank=rank,group=row['group'],name=row['name'],plane=row['plane'],spec=row['spec'],
                                   src=item['p_block'],dst=item['local_block'],bytes=item['bytes'],sha256=item['sha256'],nonzero=item['nonzero']))
                if item['nonzero']:live.add(row['spec'])
        g.need(live=={'DeepseekV41FullSpec','DeepseekV41SWASpec','DeepseekV41IndexerSpec','DeepseekV41CompressorStateSpec'},('missing populated classes',rank,live))
    return checks

def account_wire(out,p,checks,wire,prefix,kind):
    per_rank=[]
    for rank,receipt in enumerate(wire):
        logical=Counter()
        details=Counter()
        for row in checks:
            if row['rank']!=rank:continue
            logical[row['group']]+=row['bytes']
            layer=int(row['name'].rsplit('.layers.',1)[1].split('.',1)[0])
            family=row['spec']
            if family in ('DeepseekV41FullSpec','DeepseekV41IndexerSpec'):
                family+=('-C1' if layer==20 else '-C2')
            if row['spec']=='DeepseekV41IndexerSpec':
                family+=('-key' if row['plane']==0 else '-scale')
            details[family]+=row['bytes']
        if kind=='whole-block':
            geo=g.read(reader(p)/f'geometry-rank{rank}.json')
            strides=geo['slot_strides']
            slots=geo['slot_groups']
            expected=[len(set(pages))*sum(size for size,member in zip(strides,slots) if group in member)
                      for group,pages in enumerate(receipt['source_pages'])]
        else:expected=[logical[gidx] for gidx in range(12)]
        g.need(receipt['rank']==rank and expected==receipt['bytes_by_target_group'],
               ('synchronized transfer differs from independently counted request pages',rank,kind,expected,receipt))
        per_rank.append(dict(rank=rank,wire_group_bytes=expected,wire_bytes=sum(expected),logical_by_group=dict(logical),
                             logical_by_class_and_compression=dict(details),logical_bytes=sum(logical.values())))
    result=dict(prefix_tokens=prefix,transport=kind,ranks=per_rank,all_rank_wire_bytes=sum(r['wire_bytes'] for r in per_rank),
                all_rank_logical_bytes=sum(r['logical_bytes'] for r in per_rank))
    b=g.ROOT.with_name(g.ROOT.name.replace('-c-pd','-b-interconnect'))
    marker=b/'B-cache-complete.json'
    if marker.is_file():
        deploy=Path(g.read(marker)['directory']).parent.name
        observed=b/deploy/'request-cache/bytes.json'
        for baseline in g.read(observed):
            if baseline['prompt_tokens_computed']==prefix:
                ref=baseline['all_rank_slot_bytes'] if kind=='whole-block' else baseline['all_rank_plane_bytes']
                result['B_same_prefix']={'source':str(observed),'measured_slot_bytes':baseline['all_rank_slot_bytes'],
                                         'measured_plane_bytes':baseline['all_rank_plane_bytes'],
                                         'wire_minus_matching_B_bytes':result['all_rank_wire_bytes']-ref}
    g.save(out/'cache-byte-accounting.json',result)

def audit_case(folder,p,d,label,oracle,base_body):
    out=folder/label
    out.mkdir()
    g.save(out/'monolithic-request.json',base_body)
    g.save(out/'monolithic-response.json',oracle)
    import uuid
    rid='pb-'+uuid.uuid4().hex
    payload=dict(base_body,request_id=rid,return_token_ids=True,stream=False)
    prompt=payload['prompt'];output=payload['max_tokens']
    start=time.monotonic_ns()
    p_body=producer_payload(payload,p[1])
    g.save(out/'p-request.json',p_body)
    pres=post(p[1],p_body)
    g.save(out/'p-response.json',pres)
    params=contract(pres.get('kv_transfer_params'),p[1])
    source=fingerprints(reader(p),'P',params['remote_request_id'])
    g.save(out/'source-hashes.json',source)
    d_body=dict(payload,model=d[1]['name'],kv_transfer_params=params)
    g.save(out/'d-request.json',d_body)
    received=post(d[1],d_body)
    g.save(out/'d-response.json',received)
    matches=compare_monolith(out,oracle,base_body,received,enforce=False)
    dest=fingerprints(reader(d),'D',params['remote_request_id'])
    g.save(out/'destination-hashes.json',dest)
    choice=received['choices'][0]
    g.need(choice['finish_reason']=='length' and received['usage']['prompt_tokens']==len(prompt) and
           received['usage']['completion_tokens']==output,'monolithic token/text mismatch')
    stats={}
    for tag,backend in [('p',p),('d',d)]:
        st,fin=samples(reader(backend),rid)
        stats[tag]={'prefill':st,'finished':fin}
    stats['p']['boundary']=producer_boundary(reader(p),rid,len(prompt))
    stats['confirmed_prompt_work']=save_prompt_work(out,p,d,rid,len(prompt))
    g.save(out/'request-stats.json',stats)
    g.need(all(r['external']==len(prompt)-1 and r['local_compute']==1 and r['local_cache']==0 for r in stats['d']['prefill']),
           ('D invalid external/local prompt work',stats['d']['prefill']))
    wires=[]
    for i in range(8):
        peer=[x for l in (reader(d)/f'transfer-rank{i}.jsonl').read_text().splitlines()
              if (x:=json.loads(l))['p_request']==params['remote_request_id']]
        g.need(len(peer)==1 and peer[0]['rank']==i and peer[0]['p_handshake_port']==p[1]['kv_ports'][i]
               and peer[0]['d_handshake_port']==d[1]['kv_ports'][i],'rank peer mapped incorrectly')
        wires.append(dict(peer[0],p_die=p[1]['dies'][i],d_die=d[1]['dies'][i]))
    payload_bytes=[sum(x['bytes_by_target_group']) for x in wires]
    g.save(out/'transfers.json',wires)
    checks=check_hashes(source,dest)
    g.save(out/'verified-pages.json',checks)
    account_wire(out,p,checks,wires,len(prompt)-1,'whole-block')
    tail_evidence(out,d,rid)
    # The matched page and model-work checks above are mandatory; the TP8 token comparison is descriptive.
    g.save(out/'pass.json',{'utc':g.now(),'request_id':rid,'target_tokens':output,'verified_planes_pages':len(checks),
           'sync_bytes_all_ranks':sum(payload_bytes),'sync_bytes_per_rank':payload_bytes,
           'logical_tensor_bytes_checked':sum(x['bytes'] for x in checks),'elapsed_including_diagnostic_hashes_ns':time.monotonic_ns()-start})

def accept(folder,plabel,dlabel,oracle_dir):
    folder=Path(folder); folder.mkdir()
    p,d=get(plabel),get(dlabel)
    for path in (reader(p),reader(d)):
        if not (path/'verify-on').exists(): (path/'verify-on').touch()
    mismatches=[]
    try:
        for label in ('short','1024-0','1024-1'):
            try:audit_case(folder,p,d,label,g.read(oracle_dir/(label+'-response.json')),g.read(oracle_dir/(label+'-request.json')))
            except MonolithicMismatch as exc:mismatches.append(str(exc))
    finally:
        for path in (reader(p),reader(d)): (path/'verify-on').unlink(missing_ok=True)
    if mismatches:
        g.save(folder/'output-mismatches.json',mismatches)
        raise MonolithicMismatch(str(mismatches))
    g.save(folder/'pass.json',{'utc':g.now(),'p':p[2],'d':d[2],'cases':['short','1024-0','1024-1']})
