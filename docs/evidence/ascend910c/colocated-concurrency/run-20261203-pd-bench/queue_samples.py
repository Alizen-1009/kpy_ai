"""Time-bracket queue/KV observations while the client owns the endpoints."""
import contextlib
import json
import threading
import time
from pathlib import Path
import site_guard as g

GAUGES=('num_requests_running','num_requests_waiting','kv_cache_usage_perc')


@contextlib.contextmanager
def during(path,rows):
    path=Path(path)
    stop=threading.Event()
    def collect():
        with path.open('x',buffering=1) as stream:
            while not stop.is_set():
                for slot,(_,cfg,cid) in enumerate(rows):
                    event=dict(cid=cid,role=cfg.get('role',str(slot)),start=time.monotonic())
                    try:
                        text=g.http(cfg['port'],'/metrics',timeout=4)
                        values={}
                        for key in GAUGES:
                            matches=[float(l.split()[-1]) for l in text.splitlines() if l.startswith('vllm:'+key+'{')]
                            if len(matches)==1:values[key]=matches[0]
                        event['gauges']=values
                    except OSError as exc:event['error']=repr(exc)
                    event['end']=time.monotonic()
                    print(json.dumps(event),file=stream)
                stop.wait(2)
    thread=threading.Thread(target=collect,daemon=True)
    thread.start()
    try:yield
    finally:
        stop.set()
        thread.join()


def inner_peaks(point,summary):
    lines=point.with_suffix('.queue-samples.jsonl').read_text().splitlines()
    clock=summary['client_origin_monotonic_s']
    by_round=[]
    for rep in summary['repeats']:
        st=rep['steady']
        lo=clock+max(s['end_s'] for s in st['start_samples'])
        hi=clock+min(s['start_s'] for s in st['end_samples'])
        peaks={}
        for line in lines:
            rec=json.loads(line)
            if not lo<=rec['start']<=rec['end']<=hi or 'gauges' not in rec:continue
            entry=peaks.setdefault(rec['role'],{'samples':0})
            entry['samples']+=1
            for key,val in rec['gauges'].items():entry[key]=max(entry.get(key,0),val)
        g.need(len(peaks)==2 and all(set(GAUGES)<=v.keys() for v in peaks.values()),'missing paired steady resource samples')
        by_round.append(dict(repeat=rep['repeat'],first_s=lo,last_s=hi,peaks=peaks))
    return by_round
