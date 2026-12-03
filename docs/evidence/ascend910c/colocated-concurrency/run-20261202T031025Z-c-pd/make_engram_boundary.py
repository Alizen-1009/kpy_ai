"""Generate D-only overlays on the same frozen CPU Engram path and prompt-tail runner."""
import ast,difflib,hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
hist=root/'deploy-t1b8192-split-p8192/payload/patches/files/engram_hash.py'
runner=root/'model_runner_tail.py'
def change(src,name,digest,old,new):
    assert hashlib.sha256(src.read_bytes()).hexdigest()==digest
    original=src.read_text()
    assert original.count(old)==1
    code=original.replace(old,new)
    ast.parse(code)
    (root/name).write_text(code)
    (root/(name+'.diff')).write_text(''.join(difflib.unified_diff(original.splitlines(True),code.splitlines(True),fromfile=src.name,tofile=name)))
anchor='        products = history[:, None] * self.multipliers'
change(hist,'engram_history.py','acf1aa4a9a75eef5ebe6dbf69bbeb8dd9195797c739ecc46751e3a79776ff4a8',anchor,
       '        import bench_ngram_boundary\n        bench_ngram_boundary.restore(self,history,positions,request_ids,block_table,block_size)\n'+anchor)
anchor='            model_inputs.update(prepare_engram(input_ids, positions, num_tokens_padded))'
change(runner,'model_runner_history.py','b0774dae3f1f3566f0bde08670948d33788a600b0be930e555e14ead551a4098',anchor,
       '            import bench_ngram_boundary\n            with bench_ngram_boundary.batch(self.input_batch):\n    '+anchor)
