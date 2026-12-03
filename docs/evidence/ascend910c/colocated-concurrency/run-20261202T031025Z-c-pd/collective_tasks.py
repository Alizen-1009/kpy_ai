"""Summarize timestamped native Ascend tasks for one real PD request, per physical rank."""
import csv
import gzip
import math
import re
import statistics
from collections import defaultdict


def operation(name):
    compact=re.sub('[^a-z0-9]','',name.lower())
    for key,family in (
        ('moedistributedispatch','expert_dispatch'),('moedistributecombine','expert_combine'),
        ('dispatchffncombine','fused_expert_compute_and_communication'),
        ('matmulallreduce','fused_matmul_allreduce'),('matmulreducescatter','fused_matmul_reducescatter'),
        ('alltoall','all_to_all'),('all2all','all_to_all'),('allreduce','all_reduce'),
        ('reducescatter','reduce_scatter'),('allgather','all_gather'),('hcom','other_collective'),
        ('hccl','other_collective'),('lccl','other_collective')):
        if key in compact:return family
    return None


def union(intervals):
    out=[]
    for lo,hi in sorted(intervals):
        if out and lo<=out[-1][1]:out[-1][1]=max(out[-1][1],hi)
        else:out.append([lo,hi])
    return out


def span(intervals):
    return sum(hi-lo for lo,hi in intervals)


def intersection(a,b):
    i=j=0
    overlap=0.
    while i<len(a) and j<len(b):
        overlap+=max(0.,min(a[i][1],b[j][1])-max(a[i][0],b[j][0]))
        if a[i][1]<b[j][1]:i+=1
        else:j+=1
    return overlap


def number(value):
    try:
        result=float(str(value).strip())
        return result if math.isfinite(result) else None
    except (ValueError,TypeError):return None


def summarize(path,source,rank,die):
    groups=defaultdict(list)
    names=defaultdict(list)
    compute=[]
    total=0
    timestamped=0
    with gzip.open(path,'rt',encoding='utf-8-sig',errors='replace',newline='') as f:
        for row in csv.DictReader(f):
            if source=='task_time.csv':
                name=row.get('kernel_name','')
                kind=row.get('kernel_type','')
                duration=number(row.get('task_time(us)'))
                start=number(row.get('task_start(us)'))
                stream=row.get('stream_id','')
            else:
                name=row.get('Name','')+' '+row.get('Type','')
                kind=row.get('Accelerator Core','') or row.get('Task Type','')
                duration=number(row.get('Duration(us)'))
                start=number(row.get('Start Time(us)') or row.get('Start Time (us)'))
                stream=row.get('Stream ID','')
            if duration is None or duration<=0:continue
            total+=1
            ts=(start,start+duration) if start is not None else None
            if ts is not None:timestamped+=1
            family=operation(name)
            if family:
                groups[family].append((duration,ts))
                names[(family,name,kind,stream)].append(duration)
            elif ts is not None and kind.upper().startswith(('AI_CORE','AI_VECTOR','MIX_','AICORE','AIV','AIC')):
                compute.append(ts)
    compute=union(compute)
    rows=[]
    for family,events in sorted(groups.items()):
        durations=[d for d,t in events]
        ranges=union(t for d,t in events if t is not None)
        complete=len([t for d,t in events if t is not None])==len(events)
        overlap=intersection(ranges,compute) if complete else None
        wall=span(ranges) if complete else None
        rows.append(dict(rank=rank,physical_die=die,family=family,tasks=len(events),sum_task_us=sum(durations),
                         task_p50_us=statistics.median(durations),task_p95_us=sorted(durations)[math.ceil(.95*len(durations))-1],
                         union_us=wall,compute_overlap_us=overlap,uncovered_us=(wall-overlap) if complete else None))
    detail=[dict(rank=rank,physical_die=die,family=k[0],name=k[1],kernel_type=k[2],stream=k[3],
                 count=len(ds),sum_task_us=sum(ds)) for k,ds in sorted(names.items())]
    return rows,detail,dict(rank=rank,physical_die=die,source=source,total_device_tasks=total,
                            timestamped_tasks=timestamped,recognized_communication_tasks=sum(len(v) for v in groups.values()))
