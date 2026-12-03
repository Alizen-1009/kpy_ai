"""Apply the audited CED prompt-tail fix to its exact fixed-image base for the full40 D."""
import ast,difflib,hashlib,shutil,subprocess,tempfile
from pathlib import Path
root=Path(__file__).resolve().parent
base=root.with_name(root.name.replace('-c-pd','-b-interconnect'))/'image/model_runner_v1.py'
patch=root/'reference-prompt-tail.patch'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(base)=='67035d97f1cea4ae2df31adcc33f1de952f4cab6d8421e76df512296e0e3185e'
assert sha(patch)=='c877a849b6895cdfaeac167513b771b7445506b25ae191e2ac013177cb06ff4e'
with tempfile.TemporaryDirectory() as tmp:
    target=Path(tmp)/'vllm_ascend/worker/model_runner_v1.py'
    target.parent.mkdir(parents=True)
    shutil.copyfile(base,target)
    subprocess.run(['patch','-s','-p1','-i',str(patch)],cwd=tmp,check=True)
    text=target.read_text()
old='os.environ.get("V41_CED_ROLE") == "decode"'
assert text.count(old)==1
text=text.replace(old,'os.environ.get("BENCH_PD_ROLE") == "D"')
anchor='                if logger.isEnabledFor(logging.DEBUG):\n                    logger.debug(\n                        "Running batch with cudagraph_mode: %s, batch_descriptor: %s, "'
assert text.count(anchor)==1
text=text.replace(anchor,
    '                if not getattr(self,"_bench_decode_graph_proved",False):\n'
    '                    import bench_pd_audit\n'
    '                    if ced_prompt_tail_eager or (getattr(self,"_bench_tail_proved",False) and cudagraph_mode==CUDAGraphMode.FULL):\n'
    '                        bench_pd_audit.record("tail-graph",dict(rank=torch.distributed.get_rank(),rids=list(req_ids),\n'
    '                           mode=str(cudagraph_mode),tail=ced_prompt_tail_eager,scheduled=max_num_scheduled_tokens,\n'
    '                           computed=[int(x) for x in self.input_batch.num_computed_tokens_cpu_tensor[:num_reqs]],\n'
    '                           prompts=[int(x) for x in self.input_batch.num_prompt_tokens_cpu_tensor[:num_reqs]]))\n'
    '                        if ced_prompt_tail_eager:self._bench_tail_proved=True\n'
    '                        else:self._bench_decode_graph_proved=True\n\n'+anchor)
ast.parse(text)
(root/'model_runner_tail.py').write_text(text)
(root/'model_runner_tail.py.diff').write_text(''.join(difflib.unified_diff(base.read_text().splitlines(True),text.splitlines(True),fromfile='fixed-image/model_runner_v1.py',tofile='readonly-overlay/model_runner_tail.py')))
