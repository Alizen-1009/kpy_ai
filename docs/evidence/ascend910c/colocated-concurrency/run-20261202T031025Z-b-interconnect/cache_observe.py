"""Measure actual KV tensor pages and request-owned block IDs on the audited runner."""
import json
from pathlib import Path
def record(name,row):
    with (Path('/workspace')/name).open('a') as f:
        print(json.dumps(row),file=f)

def plane(config,name,spec,tensors,offset,block_stride):
    import torch.distributed as dist
    rank=dist.get_rank()
    groups=[i for i,g in enumerate(config.kv_cache_groups) if name in g.layer_names]
    slots=[i for i,s in enumerate(config.kv_cache_tensors) if name in s.shared_by]
    if len(groups)!=1 or len(slots)!=1:raise ValueError((name,groups,slots))
    for i,t in enumerate(tensors if isinstance(tensors,(list,tuple)) else [tensors]):
        stride=t.stride(0)*t.element_size()
        if stride!=block_stride:raise RuntimeError('tensor stride deviation')
        record(f'cache-rank{rank}.jsonl',dict(rank=rank,name=name,group=groups[0],slot=slots[0],spec=type(spec).__name__,
            ratio=getattr(spec,'compress_ratio',None),num_blocks=config.num_blocks,plane=i,shape=list(t.shape),
            element_bytes=t.element_size(),stride_bytes=stride,page_content_bytes=t[0].numel()*t.element_size(),
            storage_offset_bytes=t.storage_offset()*t.element_size(),placement_offset=offset))

def pages(sched,request):
    if not request.request_id or 'kvprobe-' not in request.request_id:return
    from vllm.v1.kv_cache_interface import SlidingWindowSpec,UniformTypeKVCacheSpecs
    mgr=sched.kv_cache_manager
    before=mgr.get_block_ids(request.request_id)
    # Use the fixed scheduler's normal connector-release order. The request has finished.
    processed=max(0,request.num_computed_tokens-request.num_in_flight_tokens)
    mgr.remove_skipped_blocks(request_id=request.request_id,processed_computed_tokens=processed,num_prompt_tokens=request.num_prompt_tokens)
    groups=mgr.get_block_ids_for_computed_tokens(request.request_id,processed)
    table=[];group_types=[]
    for group,ids in zip(sched.kv_cache_config.kv_cache_groups,groups):
        spec=group.kv_cache_spec
        first=next(iter(spec.kv_cache_specs.values())) if isinstance(spec,UniformTypeKVCacheSpecs) else spec
        group_types.append(dict(scheduler_type=type(spec).__name__,representative_type=type(first).__name__))
        valid=list(ids)
        if isinstance(first,SlidingWindowSpec):
            n=(first.sliding_window+first.block_size-1)//first.block_size+1
            valid=valid[-n:]
        table.append(valid)
    record('cache-requests.jsonl',dict(rid=request.request_id,prompt=request.num_prompt_tokens,computed=request.num_computed_tokens,
           in_flight=request.num_in_flight_tokens,processed=processed,raw_blocks=before,computed_blocks=groups,retained_blocks=table,
           scheduler_group_types=group_types))
