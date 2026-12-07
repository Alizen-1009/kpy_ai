"""Count rank-zero target graph observations strictly inside each common inner window."""
import ast
from collections import Counter
from datetime import datetime
import gzip
import json


def observed(point,summary):
    path=point/'graph-window.json'
    if path.is_file():return json.loads(path.read_text())
    logs=list(point.parent.glob(point.name+'-D.log.gz'))
    if not logs:logs=sorted(point.parent.glob(point.name+'-deploy-*.log.gz'))
    marker='RUN_GRAPH_COUNTS role=target '
    totals=Counter()
    items=[]
    for log in logs:
        series=[]
        with gzip.open(log,'rt',errors='replace') as stream:
            for line in stream:
                if marker not in line or 'Worker_TP0_EP0' not in line:continue
                stamp=datetime.fromisoformat(line.split()[0][:26]+'+00:00').timestamp()
                counts=ast.literal_eval(line.split(marker,1)[1].strip())
                series.append((stamp,counts))
        for rep in summary['repeats']:
            st=rep['steady']
            lo=summary['client_origin_unix_s']+max(s['end_s'] for s in st['start_samples'])
            hi=summary['client_origin_unix_s']+min(s['start_s'] for s in st['end_samples'])
            inside=[x for x in series if lo<=x[0]<=hi]
            if len(inside)<2:continue
            a,b=inside[0],inside[-1]
            counts=Counter()
            for (operation,mode,bucket),value in b[1].items():
                diff=value-a[1].get((operation,mode,bucket),0)
                if diff<0:raise ValueError('graph counter reset')
                counts[operation+'_'+mode]+=diff
            items.append(dict(log=log.name,repeat=rep['repeat'],observations=len(inside),first_unix=a[0],last_unix=b[0],deltas=dict(counts)))
            totals.update(counts)
    result=dict(observed_intervals=items,total=dict(totals),scope='rank 0 target counters; first and last observation wholly inside each inner window')
    if logs:
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(result,indent=2)+'\n')
        tmp.replace(path)
    return result
