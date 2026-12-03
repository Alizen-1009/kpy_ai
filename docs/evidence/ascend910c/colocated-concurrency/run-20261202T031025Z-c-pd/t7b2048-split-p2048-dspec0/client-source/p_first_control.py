"""A full P prompt, an actual first output token and a real N-position KV handoff on the existing owned roles."""
import json,uuid
import site_guard as g
from pd_requests import account_wire,check_hashes,compare_monolith,contract,fingerprints,post,producer_boundary,producer_payload,reader,samples,save_prompt_work,tail_evidence

def rows(engine,name,rid):
    path=reader(engine)/(name+'.jsonl')
    return [v for ln in (path.read_text().splitlines() if path.is_file() else []) if rid in (v:=json.loads(ln))['rid']]

def confirm_seed(out,p,d,rid,n,first):
    work={k:rows(v,'prompt-work',rid) for k,v in (('p',p),('d',d))}
    g.save(out/'prompt-work.json',work)
    cursor=0
    for row in sorted(work['p'],key=lambda r:r['start']):
        g.need(row['start']==cursor<row['end']<=n and row['prompt_tokens']==n and row['preemptions']==0,'incomplete P model prefix')
        cursor=row['end']
    g.need(cursor==n and not work['d'],'D recomputed user prompt')
    forwarded=rows(d,'forwarded-work',rid);graph=rows(d,'seed-graph',rid);history=rows(d,'engram-boundary',rid)
    for name,data in [('forwarded-work',forwarded),('seed-graph',graph),('engram-boundary',history)]:g.save(out/(name+'.json'),data)
    g.need(len(forwarded)==1 and forwarded[0]['position']==forwarded[0]['prompt_tokens']==n and
           forwarded[0]['seed']==first and forwarded[0]['output_tokens_at_submit']==1 and forwarded[0]['preemptions']==0,
           ('missing first generated continuation batch',forwarded))
    g.need({v['rank'] for v in graph if not v['is_prefilling'] and v['position']==n and v['token_id']==v['runner_history_first']==first}==set(range(8)),
           ('worker missing seed in generated history',graph))
    observed={v['rank'] for v in history if v['position']==n and v['actual_model_input_id']==v['runner_token_at_position']==first}
    g.need(observed==set(range(8)),('actual model input differs from P sampled seed',sorted(observed)))
    return dict(p=dict(tokens=n,model_batches=len(work['p'])),d=dict(tokens=0,model_batches=0),generated_seed_batches=len(forwarded))

def capture(folder,p,d,oracle,seeded=False):
    folder.mkdir()
    verdicts={}
    for engine in (p,d):(reader(engine)/'verify-on').touch()
    try:
        for label in ('short','1024-0','1024-1'):
            out=folder/label
            out.mkdir()
            ref=g.read(oracle/(label+'-request.json'))
            truth=g.read(oracle/(label+'-response.json'))
            prompt=ref['prompt']
            n=len(prompt)
            m=ref['max_tokens']
            rid='pb-'+uuid.uuid4().hex
            body=dict(ref,request_id=rid,return_token_ids=True,stream=False)
            # This stock producer removes its final protocol input before model scheduling.
            preq=producer_payload(dict(body,prompt=prompt if seeded else prompt+[prompt[-1]]),p[1])
            if seeded:preq['kv_transfer_params']['bench_full_prompt']=True
            g.save(out/'p-request.json',preq)
            pre=post(p[1],preq)
            g.save(out/'p-response.json',pre)
            params=contract(pre.get('kv_transfer_params'),p[1])
            first=pre['choices'][0]['token_ids']
            g.need(len(first)==1 and first[0]==params['last_token_id'],'full P first token is not the contracted token')
            src=fingerprints(reader(p),'P',params['remote_request_id'])
            g.save(out/'source-hashes.json',src)
            if seeded:params=dict(params,bench_seed_output=first[0])
            dreq=dict(body,prompt=prompt if seeded else prompt+first,model=d[1]['name'],max_tokens=m-1,min_tokens=m-1,kv_transfer_params=params)
            g.save(out/'d-request.json',dreq)
            answer=post(d[1],dreq)
            g.save(out/'d-response.json',answer)
            dst=fingerprints(reader(d),'D',params['remote_request_id'])
            g.save(out/'destination-hashes.json',dst)
            dec=answer['choices'][0]
            g.need(dec['finish_reason']=='length' and answer['usage']['completion_tokens']==len(dec['token_ids'])==m-1 and
                   answer['usage']['prompt_tokens']==len(dreq['prompt']),'D did not process the forwarded first result')
            merged=[{'token_ids':first+dec['token_ids'],'text':pre['choices'][0]['text']+dec['text']}]
            g.save(out/'user-visible-response.json',dict(choices=merged))
            g.save(out/'monolithic-response.json',truth)
            g.save(out/'monolithic-request.json',ref)
            equal=compare_monolith(out,truth,ref,dict(choices=merged),enforce=False)
            checked=check_hashes(src,dst)
            g.save(out/'verified-pages.json',checked)
            work=confirm_seed(out,p,d,rid,n,first[0]) if seeded else save_prompt_work(out,p,d,rid,n+1)
            bound=producer_boundary(reader(p),rid,n+1)
            counters={k:dict(zip(('prefill','finished'),samples(reader(v),rid))) for k,v in (('p',p),('d',d))}
            g.save(out/'request-stats.json',counters)
            g.need(all(v['external']==n and v['local_compute']==(0 if seeded else 1) and v['local_cache']==0 for v in counters['d']['prefill']),
                   'D failed to load all submitted original prompt tokens')
            wires=[]
            for rank in range(8):
                path=reader(d)/f'transfer-rank{rank}.jsonl'
                lines=[event for line in path.read_text().splitlines() if (event:=json.loads(line))['p_request']==params['remote_request_id']]
                g.need(len(lines)==1 and lines[0]['rank']==rank and lines[0]['p_handshake_port']==p[1]['kv_ports'][rank] and
                       lines[0]['d_handshake_port']==d[1]['kv_ports'][rank],'P-first rank contract failed')
                wires.append(lines[0])
            g.save(out/'transfers.json',wires)
            account_wire(out,p,checked,wires,n,'whole-block')
            if not seeded:tail_evidence(out,d,rid)
            g.save(out/'diagnostic-outcome.json',dict(utc=g.now(),user_prompt_tokens=n,user_target_tokens=m,
                   p_model_prompt=n,p_emitted=first[0],oracle_first=truth['choices'][0]['token_ids'][0],d_input_position=n,
                   d_target_tokens=m-1,model_work=work,producer_boundary=bound,stats=counters,merged_output_matches=equal,
                   forwarded_as='already_generated_output' if seeded else 'prompt_tail'))
            verdicts[label]=equal
    finally:
        for engine in (p,d):(reader(engine)/'verify-on').unlink(missing_ok=True)
    g.save(folder/'verdicts.json',dict(utc=g.now(),cases=verdicts,all_exact=all(verdicts.values()) and len(verdicts)==3))
    return verdicts
