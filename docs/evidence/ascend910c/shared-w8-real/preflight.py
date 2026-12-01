import ast,sys,importlib
from pathlib import Path
sys.path[:0]=['/src','/src/scripts/ascend910c']
for p in Path('/src').rglob('*.py'):
 if not p.name.startswith('._'): ast.parse(p.read_bytes(),filename=str(p))
import torch,torch_npu
print(torch.__version__,torch_npu.__version__,flush=True)
assert torch.__version__.startswith('2.10.') and torch_npu.__version__=='2.10.0.post4'
for name in ['native_shared_w8a8','deepinfer.hugging_face.official_payload','deepinfer.hugging_face.weights','deepinfer.hugging_face.config','deepinfer.model_executor.models.v4_modules.official_mhc','deepinfer.model_executor.models.v4_modules.official_norm','deepinfer.model_executor.models.v4_modules.official_backend','deepinfer.model_executor.models.v4_modules.official_moe','deepinfer.quantization.activation','deepinfer.quantization.linear','deepinfer.quantization.official','deepinfer.quantization.fp4']:
 print('IMPORT',name,flush=True);importlib.import_module(name)
print('PASS no NPU initialization requested')
