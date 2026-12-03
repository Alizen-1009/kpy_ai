"""Join isolated K5 counter deltas to their actual acceptance and control request."""
import csv
import json
from pathlib import Path


def summarize(root):
    request_lookup = {}
    for pattern in ("*/accept/*/d-request.json","*/*x256/oracle/*/d-request.json",
                    "*/direct-controls/D*/request.json","*/diagnostic-collective-profile/d-request.json"):
        for file in root.glob(pattern):
            req=json.loads(file.read_text())
            if req.get('request_id'):
                request_lookup[(req.get('model'),req['request_id'])]=str(file.parent.relative_to(root))
    out=[]
    for file in sorted(root.glob('deploy-*/diagnostic-per-request-counters.jsonl')):
        model=json.loads((file.parent/'plan.json').read_text())['name']
        for line in file.read_text().splitlines():
            r=json.loads(line)
            d=r.get('delta',{})
            n=d.get('spec_decode_num_drafts_total')
            k=d.get('spec_decode_num_draft_tokens_total')
            a=d.get('spec_decode_num_accepted_tokens_total')
            ok=bool(r.get('valid'))
            out.append(dict(deployment=model,cid=r['cid'],request_id=r['request_id'],
                            request_evidence=request_lookup.get((model,r['request_id'])),
                            remote_prefill=r['remote_prefill'],requested_target=r['expected_output'],
                            completed_target=r.get('completed_target_tokens'),delta_target=d.get('generation_tokens_total'),
                            valid_isolated_counter=ok,draft_rounds=n,proposed_tokens=k,accepted_tokens=a,
                            accepted_over_proposed=a/k if ok and k else None,
                            accepted_length=1+a/n if ok and n else None,
                            request_error=r.get('request_error')))
    if out:
        with (root/'k5-diagnostic-acceptance.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=out[0]);w.writeheader();w.writerows(out)
    return len(out),sum(r['valid_isolated_counter'] for r in out)
