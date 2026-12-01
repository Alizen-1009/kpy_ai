import json
from pathlib import Path
import torch
from published_shared_weights import load_published_shared

torch.set_num_threads(1)
root=Path('/model')
result=load_published_shared(root,30)
report={'layer':30,'requantized':False,'device':'cpu','torch':torch.__version__,
        'tensors':{k:{'shape':list(v.shape),'dtype':str(v.dtype),'device':str(v.device)} for k,v in result.items() if k!='manifest'},
        'manifest':result['manifest'],'model_quality_pass':None}
assert result['up_codes'].shape==(4608,5120)
assert result['down_codes'].shape==(5120,2304)
Path('/task/result.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
