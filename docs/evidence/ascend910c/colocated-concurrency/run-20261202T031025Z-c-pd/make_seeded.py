"""Build separately pinned generation-four candidate overlays without changing prior measured deployments."""
import ast,difflib,hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
def build(source,target,digest,replacements):
    src=root/source
    assert hashlib.sha256(src.read_bytes()).hexdigest()==digest
    original=code=src.read_text()
    for old,new in replacements:
        assert code.count(old)==1,(target,old)
        code=code.replace(old,new)
    ast.parse(code)
    (root/target).write_text(code)
    (root/(target+'.diff')).write_text(''.join(difflib.unified_diff(original.splitlines(True),code.splitlines(True),fromfile=source,tofile=target)))
build('mooncake_hybrid_connector.py','mooncake_seeded.py','9fe2c56ecf5620ee839ec70c77a7895f9e1e52166d16b4e0bc2053ca294b7870',[
    ('            actual = self._state_prefill_token_count(len(token_ids))','''            if "bench_seed_output" in params:
                import bench_seeded_handoff
                actual=bench_seeded_handoff.seed(request,params)
            else:
                actual = self._state_prefill_token_count(len(token_ids))'''),
    ('and params.get("do_remote_decode") and self.need_truncate:', 'and params.get("do_remote_decode") and self.need_truncate and not params.get("bench_full_prompt"):')])
build('pd_audit.py','pd_seed_audit.py','d8b79a3efdab7ec67c999f05f073f9f8b1547e7d099fb1a20d76e2f387023b11',[
    ('_prompt_submissions={}','_prompt_submissions={}\n_seed_submissions={}'),
    ('    end=min(start+count,request.num_prompt_tokens)','''    end=min(start+count,request.num_prompt_tokens)
    conf=request.kv_transfer_params or {}
    if 'bench_seed_output' in conf and count>0 and start==request.num_prompt_tokens:
        _seed_submissions.setdefault(id(batch),[]).append(dict(rid=request.request_id,position=start,scheduled=count,
                prompt_tokens=request.num_prompt_tokens,seed=conf['bench_seed_output'],submitted_ns=time.monotonic_ns(),
                output_tokens_at_submit=request.num_output_tokens,preemptions=request.num_preemptions))'''),
    ('    for row in _prompt_submissions.pop(id(batch),()):','''    for row in _seed_submissions.pop(id(batch),()):
        rid=row['rid']
        if rid not in runner.req_id_to_index or batch.num_scheduled_tokens.get(rid)!=row['scheduled']:raise RuntimeError('seeded decode absent from runner result')
        record('forwarded-work',dict(row,confirmed_ns=finished,runner_row=runner.req_id_to_index[rid]))
    for row in _prompt_submissions.pop(id(batch),()):'''),
    ('    length=request.num_prompt_tokens-1','    length=request.num_prompt_tokens-(0 if "bench_seed_output" in (request.kv_transfer_params or {}) else 1)')])
build('image/vllm/vllm/v1/worker/gpu_model_runner.py','gpu_seed_runner.py','993f2c926012241bcb8cc7f568c8e82968e4d81ca125641c831ecf501aac02ac',[
    ('                output_token_ids=[],\n                lora_request=new_req_data.lora_request,','                output_token_ids=__import__("bench_seeded_handoff").initial_output(new_req_data),\n                lora_request=new_req_data.lora_request,')])
build('scheduler_control.py','scheduler_seed.py','229b3535b55abe9038e316a21da0d92d0f9c495a7555345fb1a937d25572d249',[
    ('            if request.num_computed_tokens < request.num_prompt_tokens and num_scheduled_token > 0:',
     '''            is_seed_step=(request.num_computed_tokens==request.num_prompt_tokens and
                          'bench_seed_output' in (request.kv_transfer_params or {}))
            if (request.num_computed_tokens < request.num_prompt_tokens or is_seed_step) and num_scheduled_token > 0:''')])
build('model_runner_history.py','model_runner_seed.py','9ea4fb6de70b2b1085b54527ee0ab7bd6688e880e53f5cff95879b0f4237bb45',[
    ('with bench_ngram_boundary.batch(self.input_batch):','with bench_ngram_boundary.batch(self.input_batch,self.requests):'),
    ('                if not getattr(self,"_bench_decode_graph_proved",False):','                __import__("bench_seeded_handoff").graph(self,req_ids,num_reqs,cudagraph_mode)\n                if not getattr(self,"_bench_decode_graph_proved",False):')])
build('engram_history.py','engram_seed_hash.py','904ceddefe416db4206cf1246e97b2ac51b275724f7752ae866f088d4f64695e',[
    ('restore(self,history,positions,request_ids,block_table,block_size)','restore(self,history,positions,request_ids,block_table,block_size,input_ids)')])
build('ngram_boundary.py','ngram_seed_boundary.py','a17ad0347701627892e5220e27cc81e71082e79b4eaf3769604a1131db565698',[
    ('def batch(input_batch):','def batch(input_batch,requests):'),
    ('            if n>1 and n-1<=start<n-1+16:limits[row]=(rid,n-1)','''            conf=__import__("bench_seeded_handoff").params(requests[rid].sampling_params)
            boundary=n if 'bench_seed_output' in conf else n-1
            if n>1 and boundary<=start<boundary+16:limits[row]=(rid,boundary)'''),
    ('def restore(hist,history,positions,request_ids,table,block_size):','def restore(hist,history,positions,request_ids,table,block_size,input_ids):'),
    ('            audit.record(\'engram-boundary\',dict(rid=rid,rank=torch.distributed.get_rank(),position=pos,boundary=boundary,','''            audit.record('engram-boundary',dict(rid=rid,rank=torch.distributed.get_rank(),position=pos,boundary=boundary,
                         actual_model_input_id=int(input_ids[index]),runner_token_at_position=int(tokens[row,pos]),
                         last_four_runner_ids=[int(v) for v in tokens[row,max(0,pos-3):pos+1]],''')])
