"""Carry a real sampled P output into scheduler and target-worker output history exactly once."""
import torch
import bench_pd_audit as audit

def params(sampling):
    return ((getattr(sampling,'extra_args',None) or {}).get('kv_transfer_params') or {})

def seed(request,contract):
    value=contract['bench_seed_output']
    if type(value) is not int or value<0 or value!=contract['last_token_id']:raise ValueError('P seed mismatch')
    if not request.num_output_tokens:
        request.append_output_token_ids(value)
        request.max_tokens+=1
    if len(request.output_token_ids)!=1 or request.output_token_ids[0]!=value:raise ValueError('D already has unrelated output')
    return request.num_prompt_tokens

def initial_output(data):
    contract=params(data.sampling_params)
    if 'bench_seed_output' not in contract:return []
    value=contract['bench_seed_output']
    if not data.prompt_token_ids or data.num_computed_tokens!=len(data.prompt_token_ids) or value!=contract['last_token_id']:
        raise RuntimeError('seeded target worker not at end of the complete external prompt')
    return [value]

def graph(runner,rids,n,mode):
    if not audit.MARK.exists():return
    batch=runner.input_batch
    for row,rid in enumerate(rids[:n]):
        req=runner.requests[rid]
        contract=params(req.sampling_params)
        if 'bench_seed_output' not in contract:continue
        pos=int(batch.num_computed_tokens_cpu_tensor[row])
        prompt=int(batch.num_prompt_tokens_cpu_tensor[row])
        if pos!=prompt:continue
        seed=contract['bench_seed_output']
        history=req.output_token_ids
        if not history or history[0]!=seed or int(batch.token_ids_cpu[row,pos])!=seed:
            raise RuntimeError('D seed missing from output history or target input slot')
        audit.record('seed-graph',dict(rank=torch.distributed.get_rank(),rid=rid,position=pos,prompt_tokens=prompt,
                     is_prefilling=pos<prompt,mode=str(mode),runner_history_first=history[0],
                     runner_history_length=len(history),token_id=int(batch.token_ids_cpu[row,pos])))
