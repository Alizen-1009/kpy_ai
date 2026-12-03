"""Recover already recorded worker, transfer and finished-request data after a host validation failure."""
import json,sys
from pathlib import Path
import site_guard as g
from engine_watch import get
from pd_requests import account_wire,check_hashes,reader,samples
def main():
    scenario,label=sys.argv[1:]
    base=g.ROOT/scenario/'seeded-diagnostics'/label
    g.volume(base);out=base/'postrun-reconciliation'
    if (out/'coverage.json').exists():return
    out.mkdir()
    mapping=g.read(g.ROOT/scenario/'rank-links.json')
    roles={}
    for role in ('P','D'):
        matches=[p for p in g.ROOT.glob('deploy-*/runtime/container.cid') if p.read_text().strip()==mapping[role]]
        g.need(len(matches)==1,'deployment lookup')
        row=get(matches[0].parents[1].name.removeprefix('deploy-'))
        g.need(not g.inspect(row[2])['State']['Running'] and row[1]['role']==role,'source still active')
        roles[role]=row
    p,d=roles['P'],roles['D']
    req=g.read(base/'d-request.json');rid=req['request_id'];params=req['kv_transfer_params'];n=len(req['prompt'])
    wires=[]
    for i in range(8):
        path=reader(d)/f'transfer-rank{i}.jsonl'
        vals=[v for s in path.read_text().splitlines() if (v:=json.loads(s))['p_request']==params['remote_request_id']]
        g.need(len(vals)==1 and vals[0]['rank']==i and vals[0]['p_handshake_port']==p[1]['kv_ports'][i] and vals[0]['d_handshake_port']==d[1]['kv_ports'][i],'peer mismatch')
        wires.append(vals[0])
    g.save(out/'transfers.json',wires)
    verified=check_hashes(g.read(base/'source-hashes.json'),g.read(base/'destination-hashes.json'))
    g.need(verified==g.read(base/'verified-pages.json'),'original per-page evidence differs')
    account_wire(out,p,verified,wires,n,'whole-block')
    st={key:dict(zip(('prefill','finished'),samples(reader(row),rid))) for key,row in roles.items()}
    g.save(out/'request-stats.json',st)
    hs=g.read(base/'engram-boundary.json');gs=g.read(base/'seed-graph.json');seed=params['bench_seed_output']
    rank_set={v['rank'] for v in hs if v['position']==n and v['actual_model_input_id']==v['runner_token_at_position']==seed}
    g.need(rank_set=={v['rank'] for v in gs if v['position']==n and v['token_id']==seed and not v['is_prefilling']}==set(range(8)),'worker seed evidence incomplete')
    g.save(out/'coverage.json',dict(utc=g.now(),source='previously recorded request telemetry',n_prompt=n,seed=seed,
               workers_verified=sorted(rank_set),verified_pages=len(verified),worker_consumed_as_generated=True,
               scheduler_confirmations=len(g.read(base/'forwarded-work.json')),d_external=st['D']['prefill'][0]['external'],
               d_computed_prompt=st['D']['prefill'][0]['local_compute']))
if __name__=='__main__':main()
