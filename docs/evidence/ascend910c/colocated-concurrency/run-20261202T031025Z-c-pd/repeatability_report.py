"""Compare exact greedy token sequences within one CID and against real PD outputs."""
import csv,hashlib,itertools,json,re
from collections import defaultdict
from pathlib import Path
def load(p):return json.loads(p.read_text())
def semantic(body):
    opts={k:v for k,v in body.items() if k not in ('model','request_id','stream','return_token_ids','stream_options')}
    return hashlib.sha256(json.dumps(opts,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def choice(path):return load(path)['choices'][0]
def compare(a,b):
    x,y=a['token_ids'],b['token_ids']
    first=next((i for i,(l,r) in enumerate(zip(x,y)) if l!=r),min(len(x),len(y)) if len(x)!=len(y) else None)
    return dict(token_ids_equal=x==y,text_equal=a['text']==b['text'],first_diff_zero_based=first,
                left_token=x[first] if first is not None and first<len(x) else None,
                right_token=y[first] if first is not None and first<len(y) else None)
def report(root):
    groups=defaultdict(list);pd_cases=[];rows=[];histories=[]
    starts={}
    for f in root.glob('deploy-*/ready.json'):
        state=load(f)['container'];starts[state['Id']]=state['State']['StartedAt']
    for idfile in sorted(root.glob('*/rank-links.json')):
        folder=idfile.parent
        mapping=load(idfile)
        decode_mode='k5' if folder.name.endswith('dk5') else 'spec0'
        for resp in sorted(folder.glob('direct-controls/*/response.json')):
            base=resp.parent
            match=re.fullmatch(r'([PD])-(short|1024-[01])(?:-repeat(\d+))?',base.name)
            if match is None:continue
            role,label,repeat=match.groups();mode='spec0' if role=='P' else decode_mode
            identity=base/'identity.json'
            started=load(identity)['started_at'] if identity.exists() and 'started_at' in load(identity) else starts.get(mapping[role])
            key=(mapping[role],started,role,mode,label,semantic(load(base/'request.json')))
            groups[key].append((str(resp.relative_to(root)),choice(resp)))
        for kind,glob,resp in [('prefix N-1','accept/*','d-response.json'),('P first as prompt','p-first-diagnostics/*','user-visible-response.json'),
                               ('P first as generated','seeded-diagnostics/*','user-visible-response.json')]:
            for base in sorted(folder.glob(glob)):
                path=base/resp
                if not path.is_file():continue
                if (base/'monolithic-request.json').is_file():ref=load(base/'monolithic-request.json')
                else:
                    original=root.with_name(root.name.replace('-c-pd','-a-patched'))
                    frozen=[p for p in original.glob('deploy-*/monolithic-oracle/'+base.name+'-request.json') if ('k5' in p.parents[1].name)==(decode_mode=='k5')]
                    if not frozen:continue
                    ref=load(frozen[0])
                pd_cases.append((folder.name,mapping,decode_mode,base.name,semantic(ref),kind,str(path.relative_to(root)),choice(path)))
                if kind.startswith('P first') and ((base/'diagnostic-outcome.json').is_file() or (base/'seed-graph.json').is_file()):
                    result=load(base/'diagnostic-outcome.json') if (base/'diagnostic-outcome.json').is_file() else {}
                    req=load(base/'d-request.json')
                    pre=load(base/'p-response.json')
                    work=load(base/'prompt-work.json')
                    h=load(base/'engram-boundary.json') if (base/'engram-boundary.json').is_file() else []
                    seed=kind=='P first as generated'
                    n=result.get('user_prompt_tokens',len(req['prompt']) if seed else len(req['prompt'])-1)
                    d_token=req['kv_transfer_params']['bench_seed_output'] if seed else req['prompt'][n]
                    final_four=req['prompt'][-3:]+[d_token] if seed else req['prompt'][max(0,n-3):n+1]
                    histories.append(dict(path=str(base.relative_to(root)),prefix_tokens=n,first_output_id=pre['choices'][0]['token_ids'][0],
                         delivered_d_input_id=d_token,delivered_d_last_four_ids=final_four,
                         confirmed_model_positions={r:[[v['start'],v['end']] for v in work[r]] for r in ('p','d')},
                         received_as='existing generated token' if seed else 'one-token prompt tail',
                         integrity_and_work_gate_complete=bool(result),reconciled_record=(str((base/'postrun-reconciliation/coverage.json').relative_to(root)) if (base/'postrun-reconciliation/coverage.json').is_file() else None),
                         actual_generated_steps=load(base/'forwarded-work.json') if seed else [],
                         per_rank_actual_input=[dict(rank=v['rank'],id=v['actual_model_input_id']) for v in h if v['position']==n and 'actual_model_input_id' in v],
                         ranks_at_forwarded_position=sorted(v['rank'] for v in h if v['position']==n),
                         rank0_compressed_history=[v['consumed_history'] for v in h if v['position']==n and v['rank']==0]))
    minimum={}
    for key,items in groups.items():
        cid,started,role,mode,label,body_hash=key
        meta=dict(direct_cid=cid,started_at=started,direct_role=role,mode=mode,case=label,settings_sha256=body_hash,direct_runs=len(items))
        variations=[]
        for (l,lc),(r,rc) in itertools.combinations(items,2):
            diff=compare(lc,rc);idx=diff['first_diff_zero_based']
            if idx is not None:variations.append(idx)
            rows.append(dict(meta,comparison='same-CID monoliths',left=l,right=r,**diff))
        minimum[key]=min(variations) if variations else None
        for scenario,mapping,pdmode,pdlabel,hsh,kind,rel,ans in pd_cases:
            if not (mapping[role]==cid and pdmode==mode and pdlabel==label and hsh==body_hash):continue
            for local,lc in items:
                diff=compare(lc,ans);idx=diff['first_diff_zero_based'];lim=minimum[key]
                if len(items)<2:attribution='single direct control only'
                elif idx is None:attribution='this output matches direct control'
                elif lim is not None and idx>=lim:attribution='uncertain at or beyond observed monolithic divergence'
                else:attribution='PD diverges within common observed monolithic prefix'
                rows.append(dict(meta,comparison=kind+' vs same-mode monolith',left=local,right=rel,**diff,attribution=attribution))
    if rows:
        for row in rows:
            key=(row['direct_cid'],row['started_at'],row['direct_role'],row['mode'],row['case'],row['settings_sha256'])
            row['earliest_same_CID_monolithic_divergence']=minimum[key]
        fields=list(dict.fromkeys(k for row in rows for k in row))
        with (root/'monolithic-repeatability.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    if histories:(root/'forwarded-token-history.json').write_text(json.dumps(histories,indent=2)+'\n')
    return rows,histories
