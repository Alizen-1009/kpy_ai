"""Post-measurement, eight-rank HCCL trace of a matched real 1024/256 PD request."""
import csv
import gzip
import json
import os
import re
import shutil
import subprocess
import tarfile
import time
import traceback
import urllib.error
import urllib.request
import uuid
from pathlib import Path
import site_guard as g
from collective_tasks import summarize
from engine_watch import log,save_gzip
from pd_requests import compare_monolith,contract,post,producer_boundary,producer_payload,reader,samples


def control(out,role,engine,action):
    url=f"http://127.0.0.1:{engine[1]['port']}/{action}_profile"
    start=time.monotonic_ns()
    record={'role':role,'cid':engine[2],'url':url,'start_ns':start}
    try:
        with g.HTTP.open(urllib.request.Request(url,data=b'',method='POST'),timeout=180) as res:
            record.update(http_status=res.status,response=res.read().decode(errors='replace'))
        return record['http_status']==200
    except OSError as exc:
        record.update(error=repr(exc),http_status=getattr(exc,'code',None))
        if isinstance(exc,urllib.error.HTTPError):record['body']=exc.read().decode(errors='replace')
        return False
    finally:
        g.append(out/'controls.jsonl',dict(record,end_ns=time.monotonic_ns()))


def csvfile(path,items):
    if items:
        with path.open('x',newline='') as out:
            writer=csv.DictWriter(out,fieldnames=list(items[0]))
            writer.writeheader()
            writer.writerows(items)


def get_table(path):
    for name in ('task_time.csv','kernel_details.csv'):
        candidates=sorted(path.rglob(name))
        if len(candidates)==1:return candidates[0]
        if len(candidates)>1:raise RuntimeError(('ambiguous per-rank native task table',path.name,name))
    return None


def archive_rank(source,target):
    with tarfile.open(target,'x:gz',compresslevel=1) as out:
        out.add(source,arcname=source.name,recursive=True)


def collect_rank(folder,engine,path,rank,die):
    g.volume(folder)
    dest=folder/f'rank-{rank}'
    dest.mkdir()
    archive_rank(path,dest/'native-trace.tgz')
    table=get_table(path)
    if table is None:
        inner='/workspace/collective-profiles/'+path.name
        cmd=['docker','exec','-w','/workspace/collective-profiles','-e','PYTHONDONTWRITEBYTECODE=1',
             '-e','OMP_NUM_THREADS=2',engine[2],'timeout','-k','15','420','python3','-B','-c',
             'from torch_npu.profiler.profiler import analyse; import sys; analyse(sys.argv[1],max_process_number=1)',inner]
        g.save(dest/'offline-analysis-argv.json',cmd)
        with (dest/'offline-analysis.log').open('x') as f:
            try:
                proc=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=465)
                g.save(dest/'offline-analysis-exit.json',{'code':proc.returncode})
            except subprocess.TimeoutExpired:
                g.save(dest/'offline-analysis-exit.json',{'timeout_s':465})
        table=get_table(path)
    if table is None:
        return [],[],dict(rank=rank,physical_die=die,status='native collection exists, no device task table',profile_directory=path.name)
    gz=dest/(table.name+'.gz')
    with table.open('rb') as src,gzip.open(gz,'wb',compresslevel=3) as dst:shutil.copyfileobj(src,dst)
    rows,names,obs=summarize(gz,table.name,rank,die)
    obs.update(profile_directory=path.name,source_table=str(table.relative_to(path)),
               status='measured' if rows else 'no recognizable communication device tasks')
    return rows,names,obs


def role_trace(out,engine):
    role=engine[1]['role']
    folder=out/role
    folder.mkdir()
    root=engine[0]/'runtime/workspace/collective-profiles'
    roles={}
    for path in sorted(root.glob('*_ascend_pt')):
        if not path.is_dir():continue
        match=re.search(r'(?:^|_)tp(\d+)_dcp0_ep(\d+)_rank(\d+)(?:_|$)',path.name)
        if match and len(set(match.groups()))==1:
            rank=int(match[1])
            g.need(rank in range(8) and rank not in roles,('ambiguous native rank',path.name))
            roles[rank]=path
        else:
            archive_rank(path,folder/(path.name+'.tgz'))
    observations=[];all_rows=[];names=[]
    for rank,die in enumerate(engine[1]['dies']):
        if rank not in roles:
            observations.append(dict(rank=rank,physical_die=die,status='missing native rank trace'))
            continue
        rows,detail,obs=collect_rank(folder,engine,roles[rank],rank,die)
        all_rows.extend(rows);names.extend(detail);observations.append(obs)
    csvfile(folder/'communication-families.csv',all_rows)
    csvfile(folder/'communication-kernels.csv',names)
    g.save(folder/'coverage.json',observations)
    return sum(o['status']=='measured' for o in observations)


def capture(out,p,d,oracle,include_p,diagnostic=False):
    if (out/'status.json').is_file():return
    out.mkdir()
    start=g.now()
    g.snapshot(out/'before.jsonl',expected_original=False)
    selected=([p] if include_p else [])+[d]
    body=g.read(oracle/'1024-0-request.json')
    truth=g.read(oracle/'1024-0-response.json')
    rid='pb-'+uuid.uuid4().hex
    base=dict(body,request_id=rid,return_token_ids=True,stream=False)
    g.save(out/'configuration.json',dict(utc=start,rid=rid,layout=p[1]['layout'],decode_mode=d[1]['mode'],
           input_tokens=len(body['prompt']),output_tokens=body['max_tokens'],P=p[2],D=d[2],
           profile_roles=[r[1]['role'] for r in selected],worker_iteration_limit=8,formal_points_completed=not diagnostic,
           purpose='native communication during a correctness-diagnostic request' if diagnostic else 'native communication after formal sweeps'))
    enabled=[];blocked=[];measured={}
    try:
        for engine in selected:
            role=engine[1]['role']
            if control(out,role,engine,'start'):enabled.append(engine)
            else:blocked.append(role)
        if not blocked:
            prec=producer_payload(base,p[1]);g.save(out/'p-request.json',prec)
            pres=post(p[1],prec);g.save(out/'p-response.json',pres)
            params=contract(pres.get('kv_transfer_params'),p[1])
            dreq=dict(base,model=d[1]['name'],kv_transfer_params=params)
            g.save(out/'d-request.json',dreq)
            response=post(d[1],dreq);g.save(out/'d-response.json',response)
            g.save(out/'monolithic-request.json',body);g.save(out/'monolithic-response.json',truth)
            compare_monolith(out,truth,body,response,enforce=not diagnostic)
            g.need(response['usage']['prompt_tokens']==1024 and response['usage']['completion_tokens']==256,'profile request usage')
            evidence={row[1]['role']:samples(reader(row),rid) for row in (p,d)}
            evidence['producer_boundary']=producer_boundary(reader(p),rid,1024)
            ds=evidence['D'][0]
            g.need(len(ds)==1 and ds[0]['external']==1023 and ds[0]['local_compute']==1 and ds[0]['local_cache']==0,'profile decoder fell back')
            trace=[]
            for rank in range(8):
                lookup=[r for line in (reader(d)/f'transfer-rank{rank}.jsonl').read_text().splitlines()
                        if (r:=json.loads(line))['p_request']==params['remote_request_id']]
                g.need(len(lookup)==1 and lookup[0]['rank']==rank and min(lookup[0]['bytes_by_target_group'])>0,'profile handoff incomplete')
                trace.extend(lookup)
            g.save(out/'request-evidence.json',evidence)
            g.save(out/'real-transfers.json',trace)
    except BaseException:
        g.save(out/'capture-request-error.txt',traceback.format_exc())
        raise
    finally:
        for engine in reversed(enabled):
            ok=control(out,engine[1]['role'],engine,'stop')
            if not ok:blocked.append(engine[1]['role']+' stop')
        for engine in selected:
            save_gzip(out/(engine[1]['role']+'-engine.log.gz'),log(engine[2],'--since',start))
    for engine in enabled:
        g.idle(engine[1]['port'],engine[1]['name'])
        try:measured[engine[1]['role']]=role_trace(out,engine)
        except (OSError,RuntimeError,ValueError) as exc:
            g.volume(out)
            g.append(out/'analysis-errors.jsonl',{'role':engine[1]['role'],'error':repr(exc),'traceback':traceback.format_exc()})
            measured[engine[1]['role']]=0
    g.snapshot(out/'after.jsonl',expected_original=False)
    full=not blocked and all(measured.get(e[1]['role'])==8 for e in selected)
    g.save(out/'status.json',dict(utc=g.now(),all_selected_ranks_measured=full,native_control_failures=blocked,
                                 measured_ranks=measured,rid=rid))
