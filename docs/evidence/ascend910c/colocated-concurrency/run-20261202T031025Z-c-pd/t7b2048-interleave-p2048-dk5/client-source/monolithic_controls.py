"""Use the two owned full-model processes for direct same-input controls after a PD output divergence."""
import json,uuid
from pd_requests import compare_monolith,post,reader,samples
import site_guard as g

def capture(out,p,d):
    out.mkdir()
    a=g.ROOT.with_name(g.ROOT.name.replace('-c-pd','-a-patched'))
    for engine in (p,d):
        cfg=engine[1]
        started=g.inspect(engine[2])['State']['StartedAt']
        ids=g.read(a/('single-'+cfg['mode'])/'complete.json')['replicas']
        found=[f.parents[1]/'monolithic-oracle' for f in a.glob('deploy-*/runtime/container.cid') if f.read_text().strip() in ids]
        g.need(len(found)==1,'missing exact same-mode monolith')
        oracle=found[0]
        role=cfg['role']
        controls=[(label,False,repeat) for repeat in (1,2,3) for label in ('short','1024-0')]
        if cfg.get('canonical_engram_boundary'):controls.extend([('short',True,1),('1024-0',True,1)])
        for label,split,repeat in controls:
            path=out/(role+('-local-split-' if split else '-')+label+(f'-repeat{repeat}' if repeat>1 else ''))
            path.mkdir()
            ref=g.read(oracle/(label+'-request.json'))
            truth=g.read(oracle/(label+'-response.json'))
            rid=('local-split-control-' if split else 'local-control-')+uuid.uuid4().hex
            req=dict(ref,model=cfg['name'],request_id=rid)
            g.save(path/'request.json',req)
            g.save(path/'identity.json',dict(cid=engine[2],started_at=started,role=role,mode=cfg['mode'],repeat=repeat,split=split,
                                            oracle=label,source=g.sha(__file__)))
            g.save(path/'monolithic-response.json',truth)
            response=post(cfg,req)
            g.save(path/'response.json',response)
            pre,fin=samples(reader(engine),rid)
            g.need(len(pre)==len(fin)==1 and pre[0]['external']==pre[0]['local_cache']==0,
                   ('direct full prompt not confirmed',pre))
            g.save(path/'actual-compute.json',dict(prefill=pre,finished=fin))
            events=[event for ln in (reader(engine)/'prompt-work.jsonl').read_text().splitlines() if rid in (event:=json.loads(ln))['rid']]
            g.save(path/'prompt-work.json',events)
            n=len(req['prompt'])
            actual=sorted((v['start'],v['end']) for v in events)
            expected=[(0,n-1),(n-1,n)] if split else [(0,n)]
            g.save(path/'observed-shape.json',dict(expected=expected,actual=actual,matched=actual==expected))
            compare_monolith(path,truth,ref,response,enforce=False)
