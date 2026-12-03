"""Actual full-model PD correctness gate followed by paired closed-loop measurements."""
import csv
import gzip
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import time
import traceback
from collections import Counter,defaultdict
from pathlib import Path
import site_guard as g
from engine_watch import attest,compile_proof,get,stop,watch,FATAL,log,save_gzip
from launch_pd import launch
from pd_requests import MonolithicMismatch,accept,audit_case,reader,verify_prompt_work
from colocated_load import delta
from guard_requests import monitored

A=g.ROOT.with_name(g.ROOT.name.replace('-c-pd','-a-patched'))
B=g.ROOT.with_name(g.ROOT.name.replace('-c-pd','-b-interconnect'))

def scenario_sources(folder,p,d):
    sources={'frontend':folder/'frontend.jsonl'}
    sources['p-boundary']=reader(p)/'producer-boundary.jsonl'
    for tag,row in [('p',p),('d',d)]:
        for name in ('prefill','finished','failures','prompt-work'):
            sources[tag+'-'+name]=reader(row)/(name+'.jsonl')
    for rank in range(8):sources[f'x{rank}']=reader(d)/f'transfer-rank{rank}.jsonl'
    return sources

def collect(out,paths,starts):
    data={}
    for key,path in paths.items():
        if not path.exists():
            data[key]=[]
            continue
        with path.open('rb') as src:
            src.seek(starts[key])
            buf=src.read()
            (out/(key+'.jsonl.gz')).write_bytes(gzip.compress(buf,compresslevel=3,mtime=0))
        data[key]=[json.loads(l) for l in buf.splitlines() if l]
    return data

def wire_active_seconds(intervals):
    ordered=sorted(intervals)
    if not ordered:return 0.0
    start,end=ordered[0]
    total=0
    for a,b in ordered[1:]:
        if a>end:
            total+=end-start
            start=a
        end=max(end,b)
    return (total+end-start)*1e-9

def overlap_seconds(intervals,first_s,last_s):
    low,high=round(first_s*1e9),round(last_s*1e9)
    return wire_active_seconds([(max(start,low),min(end,high)) for start,end in intervals if min(end,high)>max(start,low)])

def joined(out,data,rows,length):
    p,d=rows
    reqs=[json.loads(l) for l in (out/'requests.jsonl').read_text().splitlines()]
    front={r['seq']:r for r in data['frontend']}
    g.need(len(front)==len(reqs) and len(data['frontend'])==len(reqs),'HTTP frontend request count mismatch')
    def core_id(rid):
        import re
        keys=re.findall(r'pb-[0-9a-f]{32}',rid)
        g.need(len(keys)==1,('unbound core request',rid))
        return keys[0]
    by={}
    for field in ('p-prefill','p-finished','d-prefill','d-finished','p-boundary'):
        by[field]={core_id(r['rid']):r for r in data[field]}
        g.need(len(by[field])==len(reqs) and len(data[field])==len(reqs),('engine evidence count',field,len(by[field]),len(reqs)))
    executed={}
    for role in ('p','d'):
        events=defaultdict(list)
        for observation in data[role+'-prompt-work']:
            events[core_id(observation['rid'])].append(observation)
        g.need(set(events)==set(by['p-boundary']),('model work request IDs',role))
        executed[role]=events
    transfers=defaultdict(list)
    for i in range(8):
        for row in data[f'x{i}']:
            g.need(row['rank']==i and row['p_handshake_port']==p[1]['kv_ports'][i] and
                   row['d_handshake_port']==d[1]['kv_ports'][i],'peer mapping drift')
            transfers[core_id(row['p_request'])].append(row)
    s=g.read(out/'summary.json')
    g.need(s['status']=='complete' and len(s['repeats'])==3 and s['median']['source']=='generation_counter','invalid closed-loop result')
    window={f"repeat-{r['repeat']}":r['steady'] for r in s['repeats']}
    clock=s['client_origin_monotonic_s']
    wire_windows={}
    for name,w in window.items():
        lo=round((clock+max(v['end_s'] for v in w['start_samples']))*1e9)
        hi=round((clock+min(v['start_s'] for v in w['end_samples']))*1e9)
        g.need(hi>lo,'empty shared counter window')
        wire_windows[name]=dict(first_ns=lo,last_ns=hi,completed_payload_bytes=0,completed_rank_operations=0)
    factors=[]
    with (out/'request-breakdown.jsonl').open('x') as f:
        for req in reqs:
            fr=front[req['seq']];rid=fr['rid']
            g.need(fr['ok'] and req['error'] is None,('request failed',rid))
            work=verify_prompt_work({role:events[rid] for role,events in executed.items()},length)
            ds=by['d-prefill'][rid]; ps=by['p-prefill'][rid]
            g.need(ds['external']==length-1 and ds['local_compute']==1 and ds['local_cache']==0,('D recomputation/invalid handoff',ds))
            boundary=by['p-boundary'][rid]
            g.need(boundary['prompt']==boundary['processed']==length-1 and ps['external']==0,('P prefill boundary',boundary,ps))
            dw,pw=by['d-finished'][rid],by['p-finished'][rid]
            wire=transfers[rid]
            g.need(len(wire)==8 and {x['rank'] for x in wire}==set(range(8)) and all(len(x['bytes_by_target_group'])==12 and min(x['bytes_by_target_group'])>0 for x in wire),('incomplete four-cache transfer',rid))
            first=min(x['sync_start_ns'] for x in wire)*1e-9
            last=max(x['sync_end_ns'] for x in wire)*1e-9
            payload=sum(sum(x['bytes_by_target_group']) for x in wire)
            if d[1].get('transfer')=='layerwise':
                g.need(all([l[0] for l in x['layers']]==list(range(40)) and x['d_handshake_port']==d[1]['kv_ports'][x['rank']] for x in wire),'incomplete per-layer receipt')
                intervals=[(l[2],l[3]) for x in wire for l in x['layers']]
                early=sum(l[5] for x in wire for l in x['layers'] if l[3]<x['layers'][-1][1])
                completions=((l[3],l[5]) for x in wire for l in x['layers'])
            else:
                intervals=[(x['sync_start_ns'],x['sync_end_ns']) for x in wire]
                early=0
                completions=((x['sync_end_ns'],sum(x['bytes_by_target_group'])) for x in wire)
            win=wire_windows.get(req['run'])
            if win:
                for completion,nbytes in completions:
                    if win['first_ns']<=completion<win['last_ns']:
                        win['completed_payload_bytes']+=nbytes
                        win['completed_rank_operations']+=1
            active=wire_active_seconds(intervals)
            overlap=overlap_seconds(intervals,dw['queued_s'],dw['scheduled_s'])
            span_overlap=max(0,min(last,dw['scheduled_s'])-max(first,dw['queued_s']))
            producer_window=[(round(pw['queued_s']*1e9),round(pw['first_token_s']*1e9))]
            d_wait_for_p_and_wire=overlap_seconds(intervals+producer_window,dw['queued_s'],dw['scheduled_s'])
            p_wire_overlap=overlap_seconds(intervals,pw['scheduled_s'],pw['first_token_s'])
            st=window.get(req['run'])
            if st and not st['start_s']<=req['end_s']<=st['end_s']:st=None
            row=dict(rid=rid,seq=req['seq'],run=req['run'],steady=bool(st),p_prompt_computed=boundary['processed'],p_prefill_stats_computed=ps['local_compute'],
                     p_model_confirmed_prompt_tokens=work['p']['tokens'],p_model_prompt_batches=work['p']['model_batches'],
                     d_model_confirmed_prompt_tokens=work['d']['tokens'],d_model_prompt_batches=work['d']['model_batches'],
                     d_prompt_computed=ds['local_compute'],external_tokens=ds['external'],xfer_bytes=payload,xfer_wall_s=last-first,
                     xfer_GBs=payload/(last-first)/1e9,xfer_active_union_s=active,xfer_active_GBs=payload/active/1e9,
                     bytes_completed_before_final_layer_submit=early,p_queue_s=pw['queue_s'],p_prefill_s=pw['prefill_s'],
                     d_queue_inclusive_s=dw['queue_s'],d_queue_minus_xfer_overlap_s=max(0,dw['queue_s']-overlap),
                     d_queue_minus_p_and_xfer_s=max(0,dw['queue_s']-d_wait_for_p_and_wire),
                     queue_xfer_overlap_s=overlap,queue_xfer_span_overlap_s=span_overlap,p_xfer_active_overlap_s=p_wire_overlap,
                     d_tail_s=dw['prefill_s'],d_decode_s=dw['decode_s'],d_tpot_s=dw['tpot_s'],
                     e2e_s=req['elapsed_s'],ttft_s=req['ttft_s'],prompt_id=req['prompt_id'])
            f.write(json.dumps(row)+'\n')
            if st:factors.append(row)
    def qp(v):return {'p50':sorted(v)[math.ceil(.5*len(v))-1],'p95':sorted(v)[math.ceil(.95*len(v))-1]}
    stats={}
    for field in ('xfer_wall_s','xfer_GBs','xfer_active_union_s','xfer_active_GBs','bytes_completed_before_final_layer_submit','p_queue_s','p_prefill_s','p_xfer_active_overlap_s','d_queue_inclusive_s','d_queue_minus_xfer_overlap_s','d_queue_minus_p_and_xfer_s','d_tail_s','d_decode_s','d_tpot_s','ttft_s','e2e_s','xfer_bytes'):
        stats[field]=qp([r[field] for r in factors])
    counts=[0,0,0]
    for r in s['repeats']:
        st=r['steady'];before,after=st['start_samples'][0],st['end_samples'][0]
        for i,k in enumerate(('drafts','draft_tokens','accepted_tokens')):
            counts[i]+=delta(before,after,'spec_decode_num_'+k+'_total') or 0
    g.need((d[1]['mode']=='spec0' and counts==[0,0,0]) or
           (d[1]['mode']=='k5' and counts[0]>0 and 0<counts[2]<=counts[1]<=5*counts[0]),('spec counters',counts))
    for win in wire_windows.values():
        elapsed=win['last_ns']-win['first_ns']
        win['aggregate_GBs']=win['completed_payload_bytes']/elapsed
    return {'utc':g.now(),'target_tok_s':s['median']['steady_tok_s'],'steady_quantiles_pooled_requests':stats,
            'steady_wire_GBs':statistics.median(w['aggregate_GBs'] for w in wire_windows.values()),'steady_wire_by_round':wire_windows,
            'client_median_across_rounds':s['median'],'draft_rounds_proposed_accepted':counts,'successful':len(reqs),'failed':0}

def point(folder,p,d,c,length):
    out=folder/f'C{c}'
    if (out/'valid.json').exists():return
    g.need(not out.exists(),('preserve previous incomplete run',out))
    for row in (p,d):g.idle(row[1]['port'],row[1]['name'])
    sources=scenario_sources(folder,p,d)
    starts={k:(path.stat().st_size if path.exists() else 0) for k,path in sources.items()}
    corpus=(g.ROOT if length==1024 else g.ROOT/'long-corpus')/'prompts.jsonl.gz'
    argv=[sys.executable,'-B',str(g.ROOT/'pd_load.py'),'--endpoint','http://127.0.0.1:18675','pd-bench','--mode','measure','-c',str(c),
          '--corpus',str(corpus),'--out',str(out),'--seconds','60','--round-timeout','3600','--request-timeout','1200','--drain-timeout','1200']
    g.save(out.with_suffix('.argv.json'),{'argv':argv,'input':length})
    start=g.now()
    print(start,folder.name,c,'START',flush=True)
    with out.with_suffix('.client.log').open('x') as f:
        proc=subprocess.Popen(argv,env=dict(os.environ,PD_INPUT_TOKENS=str(length)),stdout=f,stderr=subprocess.STDOUT)
        try:
            while proc.poll() is None:
                watch([p,d],out.with_suffix('.host.jsonl'),False)
                for row in (p,d):
                    fail=reader(row)/'failures.jsonl'
                    g.need(not fail.exists(),'KV transport or integrity error')
                    tail=log(row[2],'--since',start,'--tail','80')
                    g.need(not FATAL.search(tail),'engine error')
                    active=g.service(row[1]['port'],row[1]['name'])['metrics']
                    raw=g.http(row[1]['port'],'/metrics')
                    for key in ('kv_cache_usage_perc','num_preemptions_total'):
                        values=[float(line.split()[-1]) for line in raw.splitlines() if line.startswith('vllm:'+key+'{')]
                        if len(values)==1:active[key]=values[0]
                    g.append(out.with_suffix('.queues.jsonl'),{'utc':g.now(),'role':row[1]['role'],'metrics':active})
                try:proc.wait(timeout=12)
                except subprocess.TimeoutExpired:pass
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:proc.wait(timeout=10)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
            g.save(out.with_suffix('.exit.json'),{'start':start,'end':g.now(),'returncode':proc.returncode})
            for row in (p,d):save_gzip(folder/f'C{c}-{row[1]["role"]}.log.gz',log(row[2],'--since',start))
    time.sleep(2)
    data=collect(out,sources,starts)
    g.need(proc.returncode==0,('PD client failure',c,proc.returncode))
    vals=joined(out,data,(p,d),length)
    import re
    peaks={key:{'max_die_hbm_mib':0,'kv_fraction_max':None,'running_peak':0,'waiting_peak':0} for key in ('P','D')}
    min_available=None
    for line in out.with_suffix('.host.jsonl').read_text().splitlines():
        host=json.loads(line)
        if 'npu' not in host:continue
        mem=host['mem_kib']['MemAvailable']/1024**2
        min_available=mem if min_available is None else min(min_available,mem)
        for die,used in re.findall(r'^\|\s*[01]\s+(\d+)\s*\|\s*[a-fA-F0-9:.]+\s*\|\s*\d+\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*65536',host['npu'],re.M):
            which='P' if int(die) in p[1]['dies'] else 'D'
            peaks[which]['max_die_hbm_mib']=max(peaks[which]['max_die_hbm_mib'],int(used))
    for line in out.with_suffix('.queues.jsonl').read_text().splitlines():
        q=json.loads(line);which=q['role'];gauges=q['metrics']
        kv=gauges.get('kv_cache_usage_perc')
        if kv is not None:peaks[which]['kv_fraction_max']=max(peaks[which]['kv_fraction_max'] or 0,kv)
        for k,fam in [('running_peak','num_requests_running'),('waiting_peak','num_requests_waiting')]:
            peaks[which][k]=max(peaks[which][k],gauges[fam])
    for engine in (p,d):
        role=engine[1]['role']
        geometry=[g.read(reader(engine)/f'geometry-rank{i}.json') for i in range(8)]
        capacity=sum(r['target_pool_capacity_bytes'] for r in geometry)
        peaks[role]['registered_pool_capacity_bytes_all_ranks']=capacity
        frac=peaks[role]['kv_fraction_max']
        peaks[role]['allocated_kv_bytes_estimated_from_peak_fraction']=int(capacity*frac) if frac is not None else None
    vals.update(host_available_gib_min=min_available,peak_by_role=peaks)
    g.save(out/'valid.json',vals)
    print(g.now(),folder.name,c,vals['target_tok_s'],'target tok/s',flush=True)

def run(layout,budget,mode,sequence,tag,transfer='whole-block'):
    plabel=f'{tag}-{layout}-p{budget}'
    dlabel=f'{tag}-{layout}-d{mode}'
    g.volume()
    folder=g.ROOT/f'{tag}-{layout}-p{budget}-d{mode}'
    folder.mkdir(exist_ok=True)
    if not (folder/'client-source-manifest.json').exists():
        dest=folder/'client-source'
        dest.mkdir(exist_ok=True)
        pinned={}
        for name in ('launch_pd.py','run_pd.py','pd_requests.py','layer_accept.py','layer_broker.py','pd_relay.py','pd_load.py',
                     'monolithic_controls.py','p_first_control.py','site_guard.py','engine_watch.py','guard_requests.py','collective_probe.py',
                     'k5_diagnostic_counters.py','diagnostic_long_oracle.py','serial_retry.py'):
            src=g.ROOT/name
            shutil.copyfile(src,dest/name)
            pinned[name]=g.sha(dest/name)
        g.save(folder/'client-source-manifest.json',dict(utc=g.now(),sha256=pinned))
    # A/B hardware measurements precede both PD role launches.
    g.need((A/'A-measurement-complete.json').is_file() and bool(list(B.glob('trial*/complete.json'))),'prior-stage result missing')
    single=g.read(A/('single-'+mode)/'complete.json')['replicas']
    g.need(len(single)==1,'one monolithic oracle replica required')
    oracles=[cid.parents[1]/'monolithic-oracle' for cid in A.glob('deploy-*/runtime/container.cid') if cid.read_text().strip()==single[0]]
    g.need(len(oracles)==1 and (oracles[0]/'complete.json').is_file(),'matching monolithic oracle missing')
    oracle=oracles[0]
    ppath=g.ROOT/('deploy-'+plabel)
    if not ppath.exists():launch(plabel,'spec0',layout,'P',budget,transfer)
    p=get(plabel)
    dpath=g.ROOT/('deploy-'+dlabel)
    if not dpath.exists():
        attest(p,[],False)
        launch(dlabel,mode,layout,'D',8192,transfer)
    d=get(dlabel)
    g.need(p[1].get('transfer','whole-block')==d[1].get('transfer','whole-block')==transfer,'transport configuration changed')
    attest(d,[p],False)
    attest(p,[d],False)
    if not (folder/'transport-backends.json').is_file():
        backends={}
        for row in (p,d):
            events=[json.loads(line) for line in (reader(row)/'transport-backend.jsonl').read_text().splitlines()]
            rank_workers={x['rank']:x for x in g.read(row[0]/'ready.json')['rank_overlay']}
            rank_map=[]
            for rank in range(8):
                hw=rank_workers[rank]
                nspid=next(line for line in (Path('/proc')/str(hw['pid'])/'status').read_text().splitlines() if line.startswith('NSpid:'))
                pid=int(nspid.split()[-1])
                calls=[e for e in events if e['rank']==rank]
                init=[e for e in calls if e['event']=='initialize']
                regs=[e for e in calls if e['event']=='register']
                g.need(len(init)==1 and init[0]['protocol']=='ascend' and init[0]['handshake']=='P2PHANDSHAKE' and
                       regs and all(e['return_code']==0 and e['worker_pid']==pid and e['logical_device']==init[0]['logical_device'] for e in calls) and
                       all(e['buffer_bytes']>0 for e in regs),('Mooncake device transport attestation',row[1]['role'],rank,calls))
                g.need(hw['die']==row[1]['dies'][rank],'transport physical placement differs')
                rank_map.append(dict(rank=rank,die=hw['die'],logical_device=init[0]['logical_device'],host_pid=hw['pid'],NSpid=nspid))
            backends[row[1]['role']]=dict(rank_map=rank_map,events=events)
        g.save(folder/'transport-backends.json',backends)
    if not (folder/'rank-links.json').is_file():
        measured=g.read(folder/'transport-backends.json')
        selected=g.read(B/'attempt-counts.json')['measurement_trial']
        g.need(selected and (B/selected/'complete.json').is_file(),'paired hardware trial missing')
        topo_path=B/selected/'pci-numa.json'
        topo=g.read(topo_path)
        npu=g.run('npu-smi','info')
        live,owners=g.topology(npu)
        g.save(folder/'rank-links-site.txt',npu)
        pairs=[]
        for rank,(pr,dr) in enumerate(zip(measured['P']['rank_map'],measured['D']['rank_map'])):
            src,dst=pr['die'],dr['die']
            g.need(pr['rank']==dr['rank']==rank and
                   ((layout=='split' and src==rank and dst==rank+8) or
                    (layout=='interleave' and src==2*rank and dst==src+1)),('unexpected physical peer',rank,src,dst))
            s,t=topo[str(src)],topo[str(dst)]
            for di,old,cid,pid in ((src,s,p[2],pr['host_pid']),(dst,t,d[2],dr['host_pid'])):
                numa=(Path('/sys/bus/pci/devices')/live[di]['bus'].lower()/'numa_node').read_text().strip()
                g.need(old['bus']==live[di]['bus'] and str(old['numa_node'])==numa and
                       [(w['cid'],w['pid']) for w in owners[di]]==[(cid,pid)],('rank PCI/NUMA or active worker changed',di))
            pairs.append(dict(rank=rank,p_die=src,d_die=dst,p_card=s['card'],d_card=t['card'],p_bdf=s['bus'],d_bdf=t['bus'],
                              p_numa=s['numa_node'],d_numa=t['numa_node'],p_pid=pr['host_pid'],d_pid=dr['host_pid'],
                              p_handshake_port=p[1]['kv_ports'][rank],d_handshake_port=d[1]['kv_ports'][rank]))
        g.need(len(pairs)==8,'incomplete physical P/D pairs')
        g.save(folder/'rank-links.json',dict(layout=layout,topology_source=str(topo_path),P=p[2],D=d[2],pairs=pairs))
    if not (folder/'accept/pass.json').exists():
        with monitored([p,d],folder/'accept-host.jsonl'):
            if d[1].get('seeded_handoff') and mode=='spec0' and budget==8192 and not (folder/'direct-controls').exists():
                from monolithic_controls import capture
                capture(folder/'direct-controls',p,d)
            try:
                if transfer=='layerwise':
                    from layer_accept import accepted
                    accepted(folder/'accept',p,d,oracle,['short','1024-0','1024-1'])
                else:accept(folder/'accept',plabel,dlabel,oracle)
            except MonolithicMismatch as exc:
                g.save(folder/'gate-rejected.json',dict(utc=g.now(),cause='monolithic-output-divergence',case=str(exc),p=p[2],d=d[2]))
                from diagnostic_long_oracle import measure as long_diagnostic
                long_diagnostic(folder,p,d,oracle,transfer)
                from monolithic_controls import capture
                if not (folder/'direct-controls').exists():capture(folder/'direct-controls',p,d)
                if transfer=='whole-block' and mode=='spec0' and budget==8192 and d[1].get('canonical_engram_boundary'):
                    from p_first_control import capture as first_token_control
                    first_token_control(folder/'p-first-diagnostics',p,d,oracle)
                    if d[1].get('seeded_handoff'):first_token_control(folder/'seeded-diagnostics',p,d,oracle,seeded=True)
                if transfer=='whole-block' and budget==8192:
                    from collective_probe import capture as profile_diagnostic
                    profile_diagnostic(folder/'diagnostic-collective-profile',p,d,oracle,include_p=mode=='k5',diagnostic=True)
                raise
        for row in (p,d):compile_proof(row)
    for length,levels in sequence:
        case=folder/f'{length}x256';case.mkdir(exist_ok=True)
        if length==4096 and not (case/'oracle/4096-0/pass.json').exists():
            with monitored([p,d],case/'oracle-host.jsonl'):
                if transfer=='layerwise':
                    from layer_accept import accepted
                    accepted(case/'oracle',p,d,oracle,['4096-0'])
                else:
                    (case/'oracle').mkdir(exist_ok=True)
                    for row in (p,d):(reader(row)/'verify-on').touch()
                    try:audit_case(case/'oracle',p,d,'4096-0',g.read(oracle/'4096-0-response.json'),g.read(oracle/'4096-0-request.json'))
                    finally:
                        for row in (p,d):(reader(row)/'verify-on').unlink(missing_ok=True)
        g.need(not g.run('ss','-Hlnt','sport','=',':18675'),'PD frontend port occupied')
        with (case/'relay.log').open('a') as logf:
            relay=subprocess.Popen([sys.executable,'-Bu',str(g.ROOT/'pd_relay.py'),str(case),plabel,dlabel],stdout=logf,stderr=subprocess.STDOUT)
            try:
                for _ in range(50):
                    try:g.http(18675,'/health');break
                    except OSError:time.sleep(.2)
                else:raise RuntimeError('real PD frontend not ready')
                for c in levels:point(case,p,d,c,length)
            finally:
                relay.terminate();relay.wait(timeout=20)
        g.save(case/'complete.json',{'utc':g.now(),'points':levels})
    full_levels=[1,2,4,8,16,32,64,128,256]
    completed_profiles_shape=all((folder/f'{n}x256/complete.json').is_file() and
                                 g.read(folder/f'{n}x256/complete.json')['points']==full_levels for n in (1024,4096))
    if transfer=='whole-block' and budget==8192 and completed_profiles_shape:
        from collective_probe import capture
        with monitored([p,d],folder/'profile-host.jsonl'):
            capture(folder/'collective-profile',p,d,oracle,include_p=mode=='k5')
    for row in (p,d):
        dest=row[0]/'telemetry'
        shutil.copytree(reader(row),dest,dirs_exist_ok=True)
    g.save(folder/'complete.json',{'utc':g.now(),'p_cid':p[2],'d_cid':d[2]})

if __name__=='__main__':
    os.umask(0o077)
    layout,budget,mode,tag,*extra=sys.argv[1:]
    from serial_retry import maybe as retry_interrupted_configuration
    retry_interrupted_configuration(layout,budget,mode,tag)
    levels=[1,2,4,8,16,32,64,128,256]
    run(layout,int(budget),mode,[(1024,levels),(4096,levels)],tag,*extra)
