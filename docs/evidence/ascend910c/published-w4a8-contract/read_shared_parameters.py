"""Read only layer30 shared F32 scales/offsets, never weight payloads."""
import hashlib
import json
import math
import struct
from pathlib import Path

root=Path('/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model')
index=json.loads((root/'quant_model_weights.safetensors.index.json').read_text())['weight_map']
results=[]
for projection,rows in [('w1',2304),('w3',2304),('w2',5120)]:
    for suffix in ('weight_scale','weight_offset'):
        name=f'layers.30.ffn.shared_experts.{projection}.{suffix}'
        path=(root/index[name]).resolve()
        assert path.is_relative_to(root.resolve())
        with path.open('rb') as f:
            header_length=struct.unpack('<Q',f.read(8))[0]
            assert header_length<=16*1024*1024
            header=json.loads(f.read(header_length))
            entry=header[name]
            assert entry['dtype']=='F32' and entry['shape']==[rows,1]
            start,end=entry['data_offsets']
            assert end-start==4*rows and start>=0
            f.seek(8+header_length+start)
            raw=f.read(end-start)
            assert len(raw)==end-start
        values=struct.unpack('<'+'f'*rows,raw)
        results.append(dict(name=name,path=str(path),shape=entry['shape'],payload_bytes=len(raw),
                            sha256=hashlib.sha256(raw).hexdigest(),finite=all(math.isfinite(v) for v in values),
                            all_zero=all(v==0 for v in values),all_positive=all(v>0 for v in values),minimum=min(values),maximum=max(values)))
print(json.dumps({'scope':'layer30 shared scales/offsets only','parameters':results},indent=2,allow_nan=False))
