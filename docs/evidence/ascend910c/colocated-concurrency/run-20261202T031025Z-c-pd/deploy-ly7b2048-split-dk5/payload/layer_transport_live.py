"""V4.1 target-plane transfers for the fixed image's D-first layerwise connector.

A request's source and destination page tables come from their respective engine
schedulers. The producer transfers the final prefill chunk a layer at a time.
"""
import copy
import math
import os
import re
import threading
import time
from collections import Counter
from pathlib import Path

import bench_pd_audit as audit

TARGET_TYPES = {"DeepseekV41FullSpec", "DeepseekV41IndexerSpec", "DeepseekV41SWASpec", "DeepseekV41CompressorStateSpec"}
DRAFT = "DeepseekV41DraftSWASpec"
P_BASE = 18780
D_BASE = 18800

def require(condition, message):
    if not condition:
        raise RuntimeError(str(message))

def core_id(rid):
    found = re.findall(r"pb-[a-f0-9]{32}", rid)
    require(len(found) == 1, ("unknown request", rid))
    return found[0]

def group_spec(group, name):
    return audit.layer_spec(group,name)

def layer_number(name):
    return int(name.rsplit(".layers.", 1)[1].split(".", 1)[0])

def register_slots(worker, caches, region_type):
    """Use the compressed-model physical arenas, retaining the real per-plane offsets."""
    ptrs, lengths = [], []
    layouts = []
    n = worker.kv_cache_config.num_blocks
    for slot in worker.kv_cache_config.kv_cache_tensors:
        planes = []
        for name in slot.shared_by:
            values = caches[name]
            for tensor in (values if isinstance(values, (list, tuple)) else [values]):
                stride = tensor.stride(0) * tensor.element_size()
                page = tensor[0].numel() * tensor.element_size()
                require(tensor.shape[0] == n and tensor[0].is_contiguous() and 0 < page <= stride,
                        ("invalid arena plane", name, list(tensor.shape), page, stride))
                planes.append((name, tensor.data_ptr(), stride, page))
        require(planes, "native slot has no tensor views")
        base = min(p[1] for p in planes)
        strides = {p[2] for p in planes}
        require(len(strides)==1, ("different physical page strides within one arena", strides))
        span = n * next(iter(strides))
        require(span == slot.size and span <= 2**32, ("registered size differs from allocator", span, slot.size))
        require(all(base <= offset and offset + (n-1)*stride + page <= base+span
                    for _,offset,stride,page in planes), "plane extends beyond its allocated arena")
        ptrs.append(base)
        lengths.append(span)
        layouts.append(dict(base=base, length=span, members=sorted(slot.shared_by), plane_count=len(planes)))
    require(len(ptrs)==4 and len(set(ptrs))==4, "expected four distinct V4.1 allocator arenas")
    addresses=sorted(zip(ptrs,lengths))
    require(all(a+l<=b for (a,l),(b,_) in zip(addresses,addresses[1:])), "model allocator arenas overlap")
    audit.write_once(audit.BASE/f"registration-arenas-rank{worker.tp_rank}.json",dict(rank=worker.tp_rank, slots=layouts))
    return region_type(ptrs=ptrs,lengths=lengths)


def check_geometry(worker, caches, regions):
    groups = worker.kv_cache_config.kv_cache_groups
    worker.kv_caches = caches
    worker.num_blocks = worker.kv_cache_config.num_blocks
    worker.target_names = set()
    require(len(groups) in (12, 13) and worker.tp_size == 8 and worker.pcp_size == worker.dcp_size == 1, "unsupported partition")
    require(worker.pd_head_ratio == 1 and not worker.enable_kv_quant and not worker.enable_c8_quant, "only equal-TP original cache dtype supported")
    counts = Counter()
    for group_id, group in enumerate(groups):
        for name in group.layer_names:
            spec = type(group_spec(group, name)).__name__
            if spec == DRAFT:
                require(group_id == 12, ("unexpected draft group", group_id))
                continue
            require(spec in TARGET_TYPES and group_id < 12, ("unexpected target class", name, spec))
            meta = worker.layer_metadata[name]
            values = caches[name]
            planes = values if isinstance(values, (tuple, list)) else [values]
            meta.stride_bytes = []
            meta.page_capacity = worker.num_blocks
            for plane in planes:
                require(plane.shape[0] == worker.num_blocks and plane[0].is_contiguous(), ("plane layout", name))
                page = plane[0].numel() * plane.element_size()
                stride = plane.stride(0) * plane.element_size()
                first = plane.data_ptr()
                last = first + (worker.num_blocks-1)*stride + page
                require(0 < page <= stride and worker.num_blocks>1 and stride*worker.num_blocks<=2**32,
                        ("model cache page outside the reference 32-bit page-end bound",name,page,stride))
                require(any(base <= first and last <= base+length for base,length in zip(regions.ptrs,regions.lengths)), ("unregistered plane", name))
                meta.stride_bytes.append(stride)
            require(meta.block_len == [p[0].numel()*p.element_size() for p in planes] and all(s==1 for s in meta.block_size_scale), name)
            worker.target_names.add(name)
            counts[spec] += 1
    require(counts == {"DeepseekV41SWASpec":40, "DeepseekV41FullSpec":4, "DeepseekV41IndexerSpec":4,
                       "DeepseekV41CompressorStateSpec":3}, ("unexpected layer set",counts))
    require(worker.total_layers == 40, ("target layer count",worker.total_layers))
    worker._layer_evidence = {}
    role = "P" if worker.vllm_config.kv_transfer_config.is_kv_producer else "D"
    groups=audit.emit_planes(worker)
    audit.write_once(audit.BASE / f"geometry-rank{worker.tp_rank}.json", {
        "role":role,"rank":worker.tp_rank,"num_blocks":worker.num_blocks,
        "regions_bytes":regions.lengths,"target_pool_capacity_bytes":sum(x.size for x in worker.kv_cache_config.kv_cache_tensors),
        "groups":groups})
    audit.verify_target_inventory(groups)

def live_tables(groups, ids, length, request_id=None, origin=None):
    """Keep logical page position. Never copy padding or an unowned null page."""
    require(length>0 and len(groups)==len(ids) and len(groups) in (12,13), "cache table mismatch")
    selected = []
    audited = []
    for gi,row in enumerate(ids[:12]):
        group = groups[gi]
        values = list(row)
        require(all(type(i) is int and i>=0 for i in values), ("bad allocation",gi))
        if gi == 1:
            # The circular manager allocates a fixed ring, independent of prompt length.
            picked = [v for v in values if v]
        else:
            page_size = group.kv_cache_spec.block_size
            count = math.ceil(length/page_size)
            values = values[:count]
            if gi >= 2:
                specs = audit.members(group)
                windows = {spec.sliding_window for spec in specs}
                require(len(windows)==1, ("mixed SWA window", gi))
                window = windows.pop()
                # Native SlidingWindowManager skips this many already-computed tokens
                # for the next query at absolute position length.
                skipped_tokens = max(0,length-window+1)
                first_page = skipped_tokens//page_size
                require(len(values)==count and first_page<count, ("SWA logical table length",gi,length,len(values),count))
                retained = values[first_page:count]
                require(all(v>0 for v in retained),("required SWA page is missing",gi,length,first_page,count,retained))
                audited.append(dict(group=gi,prefix=length,window=window,block_tokens=page_size,
                                    first_required_token=skipped_tokens,required_page_indices=list(range(first_page,count)),
                                    required_blocks=retained,all_allocated_blocks=list(row)))
                values = retained
            picked = values
        require(any(picked) and len([i for i in picked if i])==len(set(picked)-{0}), ("empty or duplicate owned page",gi))
        selected.append(picked)
    owned = [i for table in selected for i in table if i]
    require(len(owned)==len(set(owned)), "cache group block ownership overlaps")
    if request_id is not None and audit.MARK.exists():
        audit.record('logical-page-selection',dict(rid=request_id,origin=origin,groups=audited))
    return selected

def align(worker, req_id, req, dest_groups):
    require(req.remote_host in ("127.0.0.1","localhost") and req.remote_port==D_BASE and
            req.remote_tp_size==8 and req.remote_pcp_size==req.remote_dcp_size==1 and req.remote_cache_tokens==0,
            ("wrong destination or prefix reuse",req_id))
    require(req.chunk_finish and req.local_computed_tokens == req.prompt_len, ("prefill incomplete", req_id))
    local_sizes=[g.kv_cache_spec.block_size for g in worker.kv_cache_config.kv_cache_groups]
    require(len(local_sizes)==12 and list(req.remote_block_size[:12])==local_sizes,("target logical block sizes differ",req_id))
    src=live_tables(worker.kv_cache_config.kv_cache_groups,req.local_block_ids,req.prompt_len,req_id,f"P-rank{worker.tp_rank}")
    # Destination tables were trimmed by the destination scheduler before the callback.
    require(len(dest_groups)==12, "missing decoder group")
    dst=[]
    for g,(a,b) in enumerate(zip(src,dest_groups)):
        require(len(a)==len(b) and all((aa==0)==(bb==0) for aa,bb in zip(a,b)), ("page position mismatch",g,a,b))
        dst.append([b0 for a0,b0 in zip(a,b) if a0])
    obj=copy.copy(req)
    obj.local_block_ids=[[v for v in group if v] for group in src]
    obj.remote_block_ids=dst
    obj.remote_port=D_BASE+worker.tp_rank
    obj.trans_count=[1]*12
    return obj

def zero_draft(worker,meta):
    groups=worker.kv_cache_config.kv_cache_groups
    if len(groups)!=13:return
    require(len(meta.local_block_ids)==13 and all(type(group_spec(groups[12],n)).__name__==DRAFT for n in groups[12].layer_names), "D-only draft layout")
    import torch
    for name in groups[12].layer_names:
        values=worker.kv_caches[name]
        for plane in values if isinstance(values,(tuple,list)) else [values]:
            for idx in meta.local_block_ids[12]:
                if idx:
                    require(0<idx<plane.shape[0],"draft page out of range")
                    plane.narrow(0,idx,1).zero_()
    torch.npu.synchronize()

def prepare_step(worker, metadata):
    """Use all four groups of the complete prefix on the last prefill chunk."""
    worker.current_layer=0
    worker._cache_write_events=[None]*worker.total_layers
    worker._active_layer_tasks=False
    if worker.vllm_config.kv_transfer_config.is_kv_consumer:
        for rid,m in metadata.requests.items():
            require(not m.do_virtual and m.local_block_ids, ("missing destination pages",rid))
            external=rid[:-9]
            worker.request_map[external]=rid
            worker._recving_metadata[rid]=m
            zero_draft(worker,m)
    else:
        metadata.requests={rid:align(worker,rid,req,req.remote_block_ids) for rid,req in metadata.requests.items() if req.chunk_finish}
        worker._active_layer_tasks=bool(metadata.requests)

def after_attention(name):
    from vllm.distributed.kv_transfer import has_kv_transfer_group, get_kv_transfer_group
    if not has_kv_transfer_group():return
    connector=get_kv_transfer_group()
    if not getattr(connector,"_is_kv_producer",False) or not connector.has_connector_metadata():return
    worker=connector.connector_worker
    if not getattr(worker,"_active_layer_tasks",False):return
    idx=layer_number(name)
    require(idx==worker.current_layer, ("missing or repeated physical attention hook",idx,worker.current_layer))
    connector.on_kv_cache_written()
    connector.save_kv_layer("",[],None)
    if idx==39:
        wait_for_data(connector)

def wait_for_data(connector):
    worker=connector.connector_worker
    if worker is None or not getattr(worker,"_active_layer_tasks",False):return
    require(worker.current_layer==40, ("unobserved physical cache writes",worker.current_layer))
    send=worker.kv_send_layer_thread
    until=time.monotonic()+150
    while send.send_queue.unfinished_tasks:
        require(send.is_alive() and time.monotonic()<until, "producer did not complete layer transfers before release")
        time.sleep(.0005)
    require(not getattr(send,"bench_failed",None), ("failed layer transfer",getattr(send,"bench_failed",None)))
    worker._active_layer_tasks=False

def plane_digest(worker,name,gi,local,source):
    import torch
    values=worker.kv_caches[name]
    planes=values if isinstance(values,(tuple,list)) else [values]
    geometry=worker.kv_cache_config.kv_cache_groups[gi]
    result=[]
    import hashlib
    for ix,p in enumerate(planes):
        pages=[]
        for a,b in zip(local,source):
            require(0<a<p.shape[0],"cannot hash unowned page")
            buf=p[a].detach().contiguous().view(torch.uint8).cpu().numpy().tobytes()
            pages.append(dict(p_block=b,local_block=a,bytes=len(buf),sha256=hashlib.sha256(buf).hexdigest(),nonzero=bool(buf.strip(b"\0"))))
        result.append(dict(group=gi,name=name,plane=ix,spec=type(group_spec(geometry,name)).__name__,
                           dtype=str(p.dtype),shape=list(p.shape),pages=pages))
    return result

def transfer(sender,task):
    """Wait for this layer's real device event and write its logical tensor planes."""
    worker=sender.bench_worker
    task.wait_event.synchronize()
    for rid,meta in task.send_request.items():
        info=sender.history.setdefault(rid,dict(bytes=[0]*12,layers=[],requests=[],src_hashes=[],start=None,end=None))
        require(task.layer_idx==len(info["layers"]),("out of order layer",rid,task.layer_idx))
        src_ptrs=[];dst_ptrs=[];lengths=[];group_bytes=[0]*12
        for name in task.layer_names:
            require(name in worker.target_names and layer_number(name)==task.layer_idx, ("wrong target layer",name,task.layer_idx))
            a=worker.layer_metadata[name]; b=meta.remote_layer_metadata[name]
            gi=a.tensor_group_idx[0]
            require(a.block_len==b.block_len and a.stride_bytes==b.stride_bytes and a.tensor_group_idx==b.tensor_group_idx and gi<12,
                    ("incompatible remote geometry",name))
            local,remote=meta.local_block_ids[gi],meta.remote_block_ids[gi]
            for sp,dp,sz,stride in zip(a.kv_caches_base_addr,b.kv_caches_base_addr,a.block_len,a.stride_bytes):
                for li,ri in zip(local,remote):
                    require(0<li<a.page_capacity and 0<ri<b.page_capacity and 0<sz<=stride,"unowned transfer range")
                    src_ptrs.append(sp+li*stride);dst_ptrs.append(dp+ri*stride);lengths.append(sz);group_bytes[gi]+=sz
            if audit.MARK.exists():
                info["src_hashes"].extend(plane_digest(worker,name,gi,local,local))
        require(lengths and meta.remote_port==D_BASE+worker.tp_rank,"empty or wrong rank transfer")
        begin=time.monotonic_ns()
        ret=sender.engine.batch_transfer_sync_write(f"{meta.remote_host}:{meta.remote_te_rpc_port}",src_ptrs,dst_ptrs,lengths)
        end=time.monotonic_ns()
        require(ret==0, ("Mooncake layer sync failed",rid,task.layer_idx,ret))
        info["bytes"]=[a+b for a,b in zip(info["bytes"],group_bytes)]
        info["layers"].append((task.layer_idx,task.bench_submit_ns,begin,end,len(lengths),sum(lengths)))
        if info["start"] is None:info["start"]=begin
        info["end"]=end
        if task.layer_idx==39:
            require(len(info["layers"])==40 and min(info["bytes"])>0,"partial layer transport")
            if worker.tp_rank==0:
                audit.record('producer-boundary',{'rid':rid,'prompt':meta.prompt_len,'computed':meta.local_computed_tokens,
                             'processed':meta.local_computed_tokens,'measurement':'scheduled final prefix after 40 NPU write events and completed transfers'})
            if audit.MARK.exists():
                audit.write_once(audit.BASE/f"P-{audit.key(core_id(rid))}-rank{worker.tp_rank}.json",
                                 {"rid":core_id(rid),"rank":worker.tp_rank,"rows":info["src_hashes"]})
            info["contract"]=dict(p_request=rid,rank=worker.tp_rank,p_handshake_port=P_BASE+worker.tp_rank,
                d_handshake_port=meta.remote_port,bytes_by_target_group=info["bytes"],sync_start_ns=info["start"],
                sync_end_ns=end,source_pages=meta.local_block_ids,local_pages=meta.remote_block_ids,layers=info["layers"])
            audit.record(f"layers-rank{worker.tp_rank}",info["contract"])

def consumer_finished(worker, ready):
    """Validate the receipt in every destination rank before releasing that request."""
    for rid in ready:
        meta=worker._recving_metadata[rid]; external=rid[:-9]
        thread=worker.kv_recv_layer_thread
        with thread.lock:
            report=thread.bench_receipts.pop(external)
        require(report["rank"]==worker.tp_rank and report["d_handshake_port"]==D_BASE+worker.tp_rank and
                core_id(report["p_request"])==core_id(rid),("different source rank/request",rid))
        groups=worker.kv_cache_config.kv_cache_groups
        for gi,(local,source) in enumerate(zip(report["local_pages"],report["source_pages"])):
            allowed=set(meta.local_block_ids[gi])-{0}
            require(local and len(local)==len(source) and set(local)<=allowed, ("unexpected destination page",gi))
        if audit.MARK.exists():
            hashes=[]
            for name in sorted(worker.target_names):
                gi=worker.layer_metadata[name].tensor_group_idx[0]
                hashes.extend(plane_digest(worker,name,gi,report["local_pages"][gi],report["source_pages"][gi]))
            audit.write_once(audit.BASE/f"D-{audit.key(core_id(rid))}-rank{worker.tp_rank}.json",
                             {"rid":core_id(rid),"rank":worker.tp_rank,"rows":hashes})
        audit.record(f"transfer-rank{worker.tp_rank}",dict(report,d_request=rid,consumer_ready_ns=time.monotonic_ns()))
