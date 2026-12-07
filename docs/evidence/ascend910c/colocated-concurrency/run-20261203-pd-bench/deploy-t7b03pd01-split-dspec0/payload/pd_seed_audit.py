"""In-process evidence for actual model-owned target KV tensors in isolated PD replicas."""
import hashlib
import json
import os
import threading
import time
import traceback
from pathlib import Path

BASE=Path('/workspace/pd-audit')
BASE.mkdir(exist_ok=True)
MARK=BASE/'verify-on'
_prompt_submissions={}
_seed_submissions={}

def record(name,value):
    row=(json.dumps(value,default=str,separators=(',',':'))+'\n').encode()
    fd=os.open(BASE/(name+'.jsonl'),os.O_APPEND|os.O_WRONLY|os.O_CREAT,0o600)
    try: os.write(fd,row)
    finally: os.close(fd)

def submitted_prompt(batch,request,count):
    start=request.num_computed_tokens
    end=min(start+count,request.num_prompt_tokens)
    conf=request.kv_transfer_params or {}
    if 'bench_seed_output' in conf and count>0 and start==request.num_prompt_tokens:
        _seed_submissions.setdefault(id(batch),[]).append(dict(rid=request.request_id,position=start,scheduled=count,
                prompt_tokens=request.num_prompt_tokens,seed=conf['bench_seed_output'],submitted_ns=time.monotonic_ns(),
                output_tokens_at_submit=request.num_output_tokens,preemptions=request.num_preemptions))
    if count>0 and start<end:
        _prompt_submissions.setdefault(id(batch),[]).append(
            dict(rid=request.request_id,start=start,end=end,prompt_tokens=request.num_prompt_tokens,
                 scheduled_tokens=count,submitted_ns=time.monotonic_ns(),preemptions=request.num_preemptions))

def confirmed_prompt(batch,runner):
    connector=runner.kv_connector_output
    if connector is not None and connector.invalid_block_ids:
        record('failures',{'kind':'invalid external KV before scheduler retry',
                           'blocks':list(connector.invalid_block_ids),'rids':list(batch.num_scheduled_tokens)})
        raise RuntimeError('received invalid external KV blocks')
    finished=time.monotonic_ns()
    for row in _seed_submissions.pop(id(batch),()):
        rid=row['rid']
        if rid not in runner.req_id_to_index or batch.num_scheduled_tokens.get(rid)!=row['scheduled']:raise RuntimeError('seeded decode absent from runner result')
        record('forwarded-work',dict(row,confirmed_ns=finished,runner_row=runner.req_id_to_index[rid]))
    for row in _prompt_submissions.pop(id(batch),()):
        rid=row['rid']
        if rid not in runner.req_id_to_index or batch.num_scheduled_tokens.get(rid)!=row['scheduled_tokens']:
            record('failures',dict(row,kind='scheduled prompt missing from model result'))
            raise RuntimeError('model result omitted submitted prompt work')
        record('prompt-work',dict(row,confirmed_ns=finished,runner_row=runner.req_id_to_index[rid]))

def transport_event(operation,rc,**details):
    import torch
    rank=torch.distributed.get_rank() if torch.distributed.is_initialized() else None
    record('transport-backend',dict(event=operation,return_code=rc,worker_pid=os.getpid(),rank=rank,
           logical_device=torch.npu.current_device(),monotonic_ns=time.monotonic_ns(),**details))

def key(request_id):
    return hashlib.sha256(request_id.encode()).hexdigest()

def write_once(path,obj):
    temp=path.with_name(path.name+f'.{os.getpid()}.tmp')
    temp.write_text(json.dumps(obj,default=str))
    os.replace(temp,path)

def compressed_model(config):
    outer=config.model_config.hf_config
    text=getattr(config.model_config,'hf_text_config',getattr(outer,'text_config',outer))
    ratios=getattr(text,'compress_ratios',getattr(outer,'compress_ratios',None))
    return ratios is not None

def members(group):
    spec=group.kv_cache_spec
    by_name=getattr(spec,'kv_cache_specs',None)
    return tuple(by_name.values()) if by_name is not None else (spec,)

def layer_spec(group,name):
    spec=group.kv_cache_spec
    by_name=getattr(spec,'kv_cache_specs',None)
    return by_name[name] if by_name is not None else spec

def emit_planes(worker):
    scopes=[]
    for group in worker.kv_cache_config.kv_cache_groups:
        rows=[]
        for name in group.layer_names:
            spec=layer_spec(group,name)
            values=worker.kv_caches[name]
            for ix,tensor in enumerate(values if isinstance(values,(tuple,list)) else (values,)):
                rows.append({'name':name,'plane':ix,'spec':type(spec).__name__,
                             'ratio':getattr(spec,'compress_ratio',None),'dtype':str(tensor.dtype),
                             'shape':list(tensor.shape),'stride':list(tensor.stride()),'element_bytes':tensor.element_size(),
                             'device':str(tensor.device)})
        scopes.append(rows)
    return scopes

def verify_target_inventory(groups):
    table={}
    for group_idx,rows in enumerate(groups):
        for row in rows:
            spec=row['spec']
            if spec=='DeepseekV41DraftSWASpec':
                if group_idx!=12:raise ValueError('draft in a target group')
                continue
            layer=int(row['name'].rsplit('.layers.',1)[1].split('.',1)[0])
            key=(spec,layer)
            plane=row['plane']
            if plane in table.setdefault(key,set()):raise ValueError(('duplicate physical target plane',key,plane))
            table[key].add(plane)
            if spec in ('DeepseekV41FullSpec','DeepseekV41IndexerSpec'):
                if group_idx!=0 or row['ratio']!=(1 if layer==20 else 2):raise ValueError(('wrong long-KV source geometry',row))
            elif spec=='DeepseekV41CompressorStateSpec':
                if group_idx!=1:raise ValueError(('wrong state group',row))
            elif spec=='DeepseekV41SWASpec':
                if group_idx!=2+layer//4:raise ValueError(('wrong SWA group',row))
            else:raise ValueError(('unknown target plane',row))
    expects={'DeepseekV41FullSpec':[2,8,14,20],'DeepseekV41IndexerSpec':[2,8,14,20],
             'DeepseekV41CompressorStateSpec':[2,8,14],'DeepseekV41SWASpec':list(range(40))}
    expected={(spec,layer):({0,1} if spec=='DeepseekV41IndexerSpec' else {0})
              for spec,layers in expects.items() for layer in layers}
    if table!=expected:raise ValueError(('incomplete 40-layer target inventory',table))
    return expects

def hash_pages(worker,block_lists,remote_ids):
    from torch import uint8
    evidence=[]
    plane_groups=emit_planes(worker)
    if len(plane_groups)<len(block_lists): raise ValueError('cache group count')
    for group_id,(ids,source_ids) in enumerate(zip(block_lists,remote_ids)):
        if len(ids)!=len(source_ids): raise ValueError('distinct source/destination page count')
        for plane in plane_groups[group_id]:
            if plane['spec']=='DeepseekV41DraftSWASpec': continue
            values=worker.kv_caches[plane['name']]
            tensor=values[plane['plane']] if isinstance(values,(tuple,list)) else values
            hashes=[]
            for idx,source_id in zip(ids,source_ids):
                if type(idx)!=int or not 0<=idx<tensor.shape[0]: raise ValueError('invalid private KV page index')
                # A zero/null placeholder is recorded separately; it carries no request state.
                if idx==0 or source_id==0:
                    if idx!=source_id:raise ValueError('asymmetric null block')
                    continue
                buf=tensor[idx].detach().contiguous().view(uint8).cpu().numpy().tobytes()
                hashes.append({'p_block':source_id,'local_block':idx,'bytes':len(buf),
                               'nonzero':bool(buf.strip(b'\0')),'sha256':hashlib.sha256(buf).hexdigest()})
            evidence.append(dict(plane,group=group_id,pages=hashes))
    return evidence

def producer_thread(worker,device):
    import torch
    torch.npu.set_device(device)
    seen=set()
    while not (BASE/'verify-closed').exists():
        for path in BASE.glob('source-job-*.json'):
            if path in seen:continue
            seen.add(path)
            item=json.loads(path.read_text())
            rid=item['rid']; rank=worker.tp_rank
            try:
                rows=hash_pages(worker,item['blocks'],item['blocks'])
                write_once(BASE/f'P-{key(rid)}-rank{rank}.json',{'rid':rid,'rank':rank,'rows':rows})
            except BaseException:
                record('failures',{'rid':rid,'rank':rank,'error':traceback.format_exc()})
                return
        time.sleep(0.075)

def registration(worker,ptrs,lengths):
    if max(worker.block_stride_per_addr)*worker.num_blocks>2**32:
        raise ValueError('model cache operator exceeds the reference 32-bit page-end bound')
    rows=emit_planes(worker)
    if len(ptrs)!=4 or len(lengths)!=4 or tuple(ptrs)!=tuple(worker.kv_caches_base_addr):
        raise ValueError('expected four registered physical slots')
    layouts=[[] for _ in ptrs]
    for group_idx,planes in enumerate(rows):
        for row in planes:
            if row['spec']=='DeepseekV41DraftSWASpec':continue
            tensors=worker.kv_caches[row['name']]
            tensor=tensors[row['plane']] if isinstance(tensors,(tuple,list)) else tensors
            first=tensor.data_ptr()
            stride=tensor.stride(0)*tensor.element_size()
            page=tensor[0].numel()*tensor.element_size()
            end=first+(worker.num_blocks-1)*stride+page
            slots=[i for i,(base,size) in enumerate(zip(ptrs,lengths)) if base<=first and end<=base+size]
            if len(slots)!=1 or not tensor[0].is_contiguous() or stride!=worker.block_stride_per_addr[slots[0]]:
                raise ValueError(('invalid registered page geometry',row['name'],row['plane'],slots))
            slot=slots[0]
            layouts[slot].append((group_idx,row['name'],row['plane'],first-ptrs[slot],stride,page,row['dtype'],row['shape'][1:]))
    for slot,planes in enumerate(layouts):
        if {r[0] for r in planes}!={i for i in worker.addr_group_idx[slot] if i<12}:
            raise ValueError(('slot membership does not match physical target planes',slot))
    worker.bench_slot_digests=[hashlib.sha256(json.dumps(sorted(v),separators=(',',':')).encode()).hexdigest() for v in layouts]
    write_once(BASE/f'geometry-rank{worker.tp_rank}.json',{'rank':worker.tp_rank,'role':worker.kv_role,
        'num_blocks':worker.num_blocks,'slot_strides':worker.block_stride_per_addr,
        'slot_bytes':lengths,'target_pool_capacity_bytes':sum(x.size for x in worker.kv_cache_config.kv_cache_tensors),
        'slot_groups':worker.addr_group_idx,'target_slot_layouts':layouts,'target_slot_digests':worker.bench_slot_digests,'groups':rows})
    verify_target_inventory(rows)
    if worker.kv_role=='kv_producer':
        t=next(iter(worker.kv_caches.values()))
        device=t[0].device if isinstance(t,(list,tuple)) else t.device
        threading.Thread(target=producer_thread,args=(worker,device),daemon=True).start()

def source_contract(req,blocks):
    record('producer-boundary',{'rid':req.request_id,'prompt':req.num_prompt_tokens,'computed':req.num_computed_tokens,
           'in_flight':req.num_in_flight_tokens,'processed':req.num_computed_tokens-req.num_in_flight_tokens})
    if MARK.exists():
        write_once(BASE/f'source-job-{key(req.request_id)}.json',{'rid':req.request_id,'blocks':blocks,
                   'num_prompt_tokens_p':req.num_prompt_tokens,'created_ns':time.monotonic_ns()})

def prepare_draft(worker,meta):
    if len(meta.local_block_ids)!=13: return
    import torch
    group=worker.kv_cache_config.kv_cache_groups[12]
    if len(meta.remote_block_ids)!=12 or not all(type(v).__name__=='DeepseekV41DraftSWASpec' for v in members(group)):
        raise RuntimeError('unexpected target/draft allocation')
    local_ids=[int(i) for i in meta.local_block_ids[12] if i]
    for name in group.layer_names:
        values=worker.kv_caches[name]
        for tensor in values if isinstance(values,(tuple,list)) else (values,):
            for idx in local_ids:
                if not 0<idx<tensor.shape[0]: raise ValueError('bad draft block')
                tensor.narrow(0,idx,1).zero_()
    torch.npu.synchronize()

def destination_tables(scheduler,request,blocks,num_external):
    length=request.num_prompt_tokens-(0 if "bench_seed_output" in (request.kv_transfer_params or {}) else 1)
    if num_external!=length or length<=0:
        raise ValueError(('unexpected external prefix coverage',num_external,length))
    allocated=blocks.get_block_ids()
    selected=list(scheduler.get_sw_clipped_blocks(scheduler._compute_transfer_block_ids(allocated,length)))
    if len(selected)==13:
        selected[12]=allocated[12]
    return selected

def check_pair(receiver,rid,local,remote):
    if len(remote)==12 and len(local)==13:
        group=receiver.kv_cache_config.kv_cache_groups[-1]
        if not all(type(s).__name__=='DeepseekV41DraftSWASpec' for s in members(group)):
            raise ValueError('unexpected D-only group')
        # Pure decoder-side draft buffers have no producer counterpart. Correctness is gated separately.
        remote=(*remote,[])
    if len(remote)!=len(local) or len(local)!=receiver.hma_group_size: raise ValueError('mismatched source/target groups')
    for tables in (local,remote):
        active=[n for group in tables for n in group if n]
        if any(type(n)!=int or n<=0 for n in active) or len(set(active))!=len(active):
            raise ValueError(('duplicate or invalid request-owned page',rid))
    return remote

def align_pages(source,dest):
    if len(source)!=len(dest) or any((a==0)!=(b==0) for a,b in zip(source,dest)):
        raise ValueError(('source/destination logical page positions differ',source,dest))
    return [n for n in source if n],[n for n in dest if n]

def completed(receiver,meta,groups_local,groups_remote,byte_counts,start,finish,descriptors):
    rid=meta['remote_request_id']
    if len(byte_counts)!=12 or any(x<=0 for x in byte_counts[:12]):raise RuntimeError('missing target group transfer')
    record(f'transfer-rank{receiver.tp_rank}',{'d_request':meta['request_id'],'p_request':rid,
          'rank':receiver.tp_rank,'p_handshake_port':meta['remote_handshake_port'],'d_handshake_port':receiver.local_handshake_port,
          'bytes_by_target_group':byte_counts,'descriptors':descriptors,'sync_start_ns':start,'sync_end_ns':finish,
          'source_pages':groups_remote,'local_pages':groups_local})
    if MARK.exists():
        rows=hash_pages(receiver,groups_local,groups_remote)
        write_once(BASE/f'D-{key(rid)}-rank{receiver.tp_rank}.json',{'rid':rid,'rank':receiver.tp_rank,'rows':rows})

def prefill(output):
    st=output.prefill_stats
    record('prefill',{'rid':output.request_id,'prompt':st.num_prompt_tokens,'local_compute':st.num_computed_tokens,
           'external':st.num_external_cached_tokens,'local_cache':st.num_local_cached_tokens})

def finished(rid,st,done):
    record('finished',{'rid':rid,'arrival_wall_s':st.arrival_time,'queued_s':st.queued_ts,'scheduled_s':st.scheduled_ts,
        'first_token_s':st.first_token_ts,'last_token_s':st.last_token_ts,'queue_s':done.queued_time,
        'prefill_s':done.prefill_time,'decode_s':done.decode_time,'n_prompt':done.num_prompt_tokens,
        'n_output':done.num_generation_tokens,'cached':done.num_cached_tokens,'tpot_s':done.mean_time_per_output_token})
