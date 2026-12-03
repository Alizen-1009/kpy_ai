"""Collect native DSpark counters without attributing a diagnostic request to a formal window."""
import time

import site_guard as g

NAMES = ('generation_tokens_total','prompt_tokens_total','num_requests_running','num_requests_waiting',
         'spec_decode_num_drafts_total','spec_decode_num_draft_tokens_total','spec_decode_num_accepted_tokens_total',
         'spec_decode_num_accepted_tokens_per_pos_total')


def snapshot(cfg):
    start=time.monotonic_ns()
    raw=g.http(cfg['port'],'/metrics',timeout=4)
    lines=[s for s in raw.splitlines() if s.startswith(tuple('vllm:'+n+'{' for n in NAMES))]
    end=time.monotonic_ns()
    data={}
    for n in NAMES:
        values=[s for s in lines if s.startswith('vllm:'+n+'{')]
        if n.endswith('_per_pos_total'):
            data[n]=values
        elif len(values)==1:
            data[n]=float(values[0].split()[-1])
    return dict(start_ns=start,end_ns=end,values=data,raw=lines)

def with_request(cfg, payload, request):
    from engine_watch import get
    label=cfg['name'].removeprefix('v41-031025-')
    folder,identity,cid=get(label)
    g.need(identity['role']=='D' and identity['mode']=='k5' and identity['port']==cfg['port'],'K5 counter endpoint differs')
    entry=dict(utc=g.now(),cid=cid,source_sha256=g.sha(__file__),request_id=payload.get('request_id'),prompt_tokens=len(payload['prompt']),
               expected_output=payload['max_tokens'],remote_prefill=bool((payload.get('kv_transfer_params') or {}).get('do_remote_prefill')))
    try:
        entry['before']=snapshot(cfg)
    except OSError as error:
        entry['before_error']=repr(error)
    try:
        answer=request()
    except BaseException as error:
        entry['request_error']=repr(error)
        g.append(folder/'diagnostic-per-request-counters.jsonl',entry)
        raise
    entry['completed_target_tokens']=answer['usage']['completion_tokens']
    entry['receipt_ns']=time.monotonic_ns()
    entry['valid']=False
    entry['after']=[]
    before=entry.get('before',{}).get('values',{})
    until=time.monotonic()+5
    try:
        while True:
            observation=snapshot(cfg)
            entry['after'].append(observation)
            after=observation['values']
            names=NAMES[:7]
            if all(k in before and k in after for k in names):
                diff={k:after[k]-before[k] for k in names if k not in ('num_requests_running','num_requests_waiting')}
                entry['delta']=diff
                entry['valid']=(all(v[m]==0 for v in (before,after) for m in ('num_requests_running','num_requests_waiting'))
                                and diff['generation_tokens_total']==entry['completed_target_tokens']
                                and min(diff.values())>=0 and diff['spec_decode_num_draft_tokens_total']>0
                                and diff['spec_decode_num_accepted_tokens_total']<=diff['spec_decode_num_draft_tokens_total'])
            if entry['valid'] or time.monotonic()>=until:break
            time.sleep(.2)
    except OSError as error:entry['after_error']=repr(error)
    g.append(folder/'diagnostic-per-request-counters.jsonl',entry)
    return answer
