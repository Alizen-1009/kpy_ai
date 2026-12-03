"""A full P prompt, an actual first output token and a real N-position KV handoff on the existing owned roles."""
import json,uuid
import site_guard as g
from pd_requests import account_wire,check_hashes,compare_monolith,contract,fingerprints,post,producer_boundary,producer_payload,reader,samples,save_prompt_work,tail_evidence

def capture(folder,p,d,oracle):
    folder.mkdir()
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
            preq=producer_payload(dict(body,prompt=prompt+[prompt[-1]]),p[1])
            g.save(out/'p-request.json',preq)
            pre=post(p[1],preq)
            g.save(out/'p-response.json',pre)
            params=contract(pre.get('kv_transfer_params'),p[1])
            first=pre['choices'][0]['token_ids']
            g.need(len(first)==1 and first[0]==params['last_token_id'],'full P first token is not the contracted token')
            src=fingerprints(reader(p),'P',params['remote_request_id'])
            g.save(out/'source-hashes.json',src)
            dreq=dict(body,prompt=prompt+first,model=d[1]['name'],max_tokens=m-1,min_tokens=m-1,kv_transfer_params=params)
            g.save(out/'d-request.json',dreq)
            answer=post(d[1],dreq)
            g.save(out/'d-response.json',answer)
            dst=fingerprints(reader(d),'D',params['remote_request_id'])
            g.save(out/'destination-hashes.json',dst)
            dec=answer['choices'][0]
            g.need(dec['finish_reason']=='length' and answer['usage']['completion_tokens']==len(dec['token_ids'])==m-1 and
                   answer['usage']['prompt_tokens']==n+1,'D did not process the forwarded first result')
            merged=[{'token_ids':first+dec['token_ids'],'text':pre['choices'][0]['text']+dec['text']}]
            g.save(out/'user-visible-response.json',dict(choices=merged))
            g.save(out/'monolithic-response.json',truth)
            equal=compare_monolith(out,truth,ref,dict(choices=merged),enforce=False)
            checked=check_hashes(src,dst)
            g.save(out/'verified-pages.json',checked)
            work=save_prompt_work(out,p,d,rid,n+1)
            bound=producer_boundary(reader(p),rid,n+1)
            counters={k:dict(zip(('prefill','finished'),samples(reader(v),rid))) for k,v in (('p',p),('d',d))}
            g.need(all(v['external']==n and v['local_compute']==1 and v['local_cache']==0 for v in counters['d']['prefill']),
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
            tail_evidence(out,d,rid)
            g.save(out/'diagnostic-outcome.json',dict(utc=g.now(),user_prompt_tokens=n,user_target_tokens=m,
                   p_model_prompt=n,p_emitted=first[0],oracle_first=truth['choices'][0]['token_ids'][0],d_input_position=n,
                   d_target_tokens=m-1,model_work=work,producer_boundary=bound,stats=counters,merged_output_matches=equal))
    finally:
        for engine in (p,d):(reader(engine)/'verify-on').unlink(missing_ok=True)
