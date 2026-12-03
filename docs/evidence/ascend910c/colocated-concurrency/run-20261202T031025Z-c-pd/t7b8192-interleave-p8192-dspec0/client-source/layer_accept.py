"""Correctness and physical-layer timing gates for native D-first Mooncake transport."""
import json
import uuid
from pathlib import Path
import site_guard as g
from layer_broker import Broker
from pd_requests import MonolithicMismatch,tail_evidence
from pd_requests import account_wire,check_hashes,compare_monolith,fingerprints,get,post,reader,samples,producer_boundary,save_prompt_work

def case(folder,p,d,label,oracle,body,broker):
    out=folder/label
    out.mkdir()
    g.save(out/"monolithic-request.json",body)
    g.save(out/"monolithic-response.json",oracle)
    rid="pb-"+uuid.uuid4().hex
    base=dict(body,request_id=rid,return_token_ids=True,stream=False)
    dbody=broker.decoder(rid,base)
    g.save(out/"d-request.json",dbody)
    response=post(d[1],dbody)
    g.save(out/"d-response.json",response)
    matches=compare_monolith(out,oracle,body,response,enforce=False)
    rec=broker.finish(rid)
    g.save(out/"d-allocation.json",rec.allocated)
    g.save(out/"p-response.json",rec.response)
    g.save(out/"handshake.json",rec.log)
    src=fingerprints(reader(p),"P",rid)
    dst=fingerprints(reader(d),"D",rid)
    g.save(out/"source-hashes.json",src)
    g.save(out/"destination-hashes.json",dst)
    a=response["choices"][0]
    n,m=len(base["prompt"]),base["max_tokens"]
    g.need(a["finish_reason"]=="length" and
           response["usage"]["prompt_tokens"]==n and response["usage"]["completion_tokens"]==m,"monolithic token or text mismatch")
    stats={}
    for tag,backend in [("p",p),("d",d)]:
        initial,final=samples(reader(backend),rid)
        g.need(len(initial)==len(final)==1,"duplicate engine requests")
        stats[tag]=dict(prefill=initial,finished=final)
    stats["p"]["boundary"]=producer_boundary(reader(p),rid,n)
    stats["confirmed_prompt_work"]=save_prompt_work(out,p,d,rid,n)
    g.save(out/"request-stats.json",stats)
    ps=stats["p"]["prefill"][0];ds=stats["d"]["prefill"][0]
    g.need(ps["external"]==0 and ds["external"]==n-1 and ds["local_compute"]==1 and ds["local_cache"]==0,
           ("consumer recompute or wrong producer boundary",ps,ds))
    receipts=[]
    for rank in range(8):
        wires=[v for line in (reader(d)/f"transfer-rank{rank}.jsonl").read_text().splitlines()
               if rid in (v:=json.loads(line))["p_request"]]
        g.need(len(wires)==1,("missing unique received layerwise contract",rank))
        w=wires[0]
        layers=w["layers"]
        g.need(w["rank"]==rank and w["p_handshake_port"]==p[1]["kv_ports"][rank] and w["d_handshake_port"]==d[1]["kv_ports"][rank] and
               [l[0] for l in layers]==list(range(40)) and len(w["bytes_by_target_group"])==12 and min(w["bytes_by_target_group"])>0,
               ("missing layer or rank",rank))
        g.need(all(sub<=begin<end and descriptors>0 and length>0 for _,sub,begin,end,descriptors,length in layers) and
               w["consumer_ready_ns"]>=layers[-1][3],"invalid completion timeline")
        w["completed_before_final_layer_submission_bytes"]=sum(v[5] for v in layers if v[3]<layers[-1][1])
        w.update(p_die=p[1]["dies"][rank],d_die=d[1]["dies"][rank])
        receipts.append(w)
    g.save(out/"transfers.json",receipts)
    checks=check_hashes(src,dst)
    g.save(out/"verified-pages.json",checks)
    account_wire(out,p,checks,receipts,n-1,'layerwise')
    early=sum(w["completed_before_final_layer_submission_bytes"] for w in receipts)
    g.save(out/'physical-overlap.json',dict(completed_before_final_layer_submission_bytes=early,
            ranks_with_early_completions=sum(w['completed_before_final_layer_submission_bytes']>0 for w in receipts),
            real_per_rank_layer_completions=[len(w['layers']) for w in receipts]))
    bytes_by_rank=[sum(w["bytes_by_target_group"]) for w in receipts]
    tail_evidence(out,d,rid)
    if not matches:raise MonolithicMismatch(str(out/'output-comparison.json'))
    g.save(out/"pass.json",dict(utc=g.now(),rid=rid,target_tokens=m,verified_plane_pages=len(checks),
           sync_bytes_all_ranks=sum(bytes_by_rank),sync_bytes_per_rank=bytes_by_rank,
           logical_tensor_bytes_checked=sum(x["bytes"] for x in checks),completed_before_final_layer_submission_bytes=early))

def accepted(folder,p,d,oracle_dir,labels):
    folder=Path(folder)
    folder.mkdir()
    for row in (p,d):(reader(row)/"verify-on").touch()
    mismatches=[]
    try:
        with Broker(p[1],d[1]) as broker:
            for label in labels:
                try:
                    case(folder,p,d,label,g.read(oracle_dir/(label+"-response.json")),
                         g.read(oracle_dir/(label+"-request.json")),broker)
                except MonolithicMismatch as exc:mismatches.append(str(exc))
    finally:
        for row in (p,d):(reader(row)/"verify-on").unlink(missing_ok=True)
    if mismatches:
        g.save(folder/"output-mismatches.json",mismatches)
        raise MonolithicMismatch(str(mismatches))
    g.save(folder/"pass.json",{"utc":g.now(),"p":p[2],"d":d[2],"cases":labels})
