"""Resolve only Engram lookbacks crossing a real external-KV handoff from the caller's actual prompt."""
import contextlib
import hashlib
import torch
import bench_pd_audit as audit

_active=None

@contextlib.contextmanager
def batch(input_batch,requests):
    global _active
    previous=_active
    _active=None
    if input_batch is not None:
        limits={}
        for row,rid in enumerate(input_batch.req_ids):
            if not rid or 'pb-' not in rid:continue
            n=int(input_batch.num_prompt_tokens_cpu_tensor[row])
            start=int(input_batch.num_computed_tokens_cpu_tensor[row])
            conf=__import__("bench_seeded_handoff").params(requests[rid].sampling_params)
            boundary=n if 'bench_seed_output' in conf else n-1
            if n>1 and boundary<=start<boundary+16:limits[row]=(rid,boundary)
        if limits:_active=(input_batch.token_ids_cpu,limits)
    try:yield
    finally:_active=previous

def digest(value):
    return hashlib.sha256(value.contiguous().numpy().tobytes()).hexdigest()

def lookup(hist,entry):
    products=entry[None,:]*hist.multipliers
    rolling=products[:,0]
    hashes=[]
    for shift in range(1,hist.lookback):
        rolling=torch.bitwise_xor(rolling,products[:,shift])
        hashes.append(rolling[:,None]%hist.primes[:,shift-1])
    return torch.cat(hashes,-1)+hist.offsets

def restore(hist,history,positions,request_ids,table,block_size,input_ids):
    if _active is None:return
    if hist._jit_ok or hist.lookback>16:raise RuntimeError('unexpected Engram runtime path or lookback')
    tokens,limits=_active
    for index,(row,pos) in enumerate(zip(request_ids.tolist(),positions.tolist())):
        if row not in limits:continue
        rid,boundary=limits[row]
        if not boundary<=pos<boundary+hist.lookback-1:continue
        old=history[index].clone()
        corrected=torch.full_like(old,hist.pad_id)
        trace=[]
        for shift in range(hist.lookback):
            previous=pos-shift
            if previous<0:break
            page=int(table[row,previous//block_size])
            content=hist.pages.get(page)
            mirror=int(content[previous%block_size]) if content is not None else -1
            if previous<boundary:
                true_id=int(tokens[row,previous])
                if not 0<=true_id<len(hist.token_map):raise RuntimeError(('invalid runner prompt token',rid,previous))
                val=-1 if true_id in (hist.image_token_id,hist.image_pad_token_id) else int(hist.token_map[true_id])
            else:val=mirror
            if audit.MARK.exists():
                trace.append(dict(absolute=previous,shift=shift,page=page,page_offset=previous%block_size,
                                  from_external_prefix=previous<boundary,page_present=content is not None,mirror=mirror,used=val))
            if val<0:break
            corrected[shift]=val
        history[index].copy_(corrected)
        if trace:
            before,after=lookup(hist,old),lookup(hist,corrected)
            audit.record('engram-boundary',dict(rid=rid,rank=torch.distributed.get_rank(),position=pos,boundary=boundary,
                         actual_model_input_id=int(input_ids[index]),runner_token_at_position=int(tokens[row,pos]),
                         last_four_runner_ids=[int(v) for v in tokens[row,max(0,pos-3):pos+1]],
                         lookback=hist.lookback,source='runner.token_ids_cpu',rows=trace,
                         previous_history=old.tolist(),consumed_history=corrected.tolist(),
                         previous_lookup_sha256=digest(before),consumed_lookup_sha256=digest(after),
                         changed_buckets=int((before!=after).sum()),total_buckets=after.numel()))
