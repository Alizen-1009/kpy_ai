from pathlib import Path
import ast
root=Path(__file__).resolve().parent
p=root/'image/model_runner_v1.py';s=p.read_text();anchor='                        block_stride=block_stride,\n                    )\n                    continue'
assert s.count(anchor)==1
s=s.replace(anchor,anchor[:-len('                    continue')]+'                    import bench_cache_observe\n                    bench_cache_observe.plane(kv_cache_config,layer_name,current_kv_cache_spec,kv_caches[layer_name],offset,block_stride)\n                    continue')
ast.parse(s);(root/p.name).write_text(s)
p=root/'image/scheduler.py';s=p.read_text();anchor='        connector_delay_free_blocks, kv_xfer_params = self._connector_finished(request)'
assert s.count(anchor)==1
s=s.replace(anchor,'        import bench_cache_observe\n        bench_cache_observe.pages(self,request)\n'+anchor)
ast.parse(s);(root/p.name).write_text(s)
