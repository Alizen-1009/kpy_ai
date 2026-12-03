"""Collect native DSpark counters without attributing a diagnostic request to a formal window."""
import json
import sys
import time
from pathlib import Path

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


def passive(label):
    from engine_watch import get
    folder,cfg,cid=get(label)
    g.need(cfg['role']=='D' and cfg['mode']=='k5' and g.inspect(cid)['State']['Running'],'expected active D K5')
    out=folder/'diagnostic-counter-samples.jsonl'
    g.need(not out.exists(),'already sampled')
    g.volume()
    g.append(out,dict(utc=g.now(),cid=cid,name=cfg['name'],port=cfg['port'],source=g.sha(__file__)))
    seen=0
    while True:
        if seen%10==0:
            g.volume()
            if not g.inspect(cid)['State']['Running']:
                break
        try:
            item=snapshot(cfg)
        except (OSError,TimeoutError):
            time.sleep(1)
        else:
            g.append(out,item)
            time.sleep(.3)
        seen+=1
    g.append(out,dict(utc=g.now(),cid=cid,role_stopped=True))


if __name__=='__main__':passive(sys.argv[1])
