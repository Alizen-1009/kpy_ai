"""Reference vLLM-Ascend HBM read / write definitions; raw synchronized samples."""
import json
import time
import ctypes
import torch
import torch_npu

with open('/work/hbm.jsonl','x',buffering=1) as out:
    asc=ctypes.CDLL('libascendcl.so')
    lookup=asc.aclrtGetPhyDevIdByLogicDevId
    lookup.argtypes=[ctypes.c_int32,ctypes.POINTER(ctypes.c_int32)]
    lookup.restype=ctypes.c_int32
    seen=set()
    assert torch.npu.device_count()==16
    for logical in range(torch.npu.device_count()):
        torch.npu.set_device(logical)
        physical=ctypes.c_int32(-1)
        if lookup(logical,ctypes.byref(physical))!=0 or not 0<=physical.value<16 or physical.value in seen:
            raise RuntimeError(('unverified physical die mapping',logical,physical.value))
        di=physical.value;seen.add(di)
        for size in (64<<20,256<<20,1<<30):
            source=torch.ones(size//2,dtype=torch.bfloat16,device=f'npu:{logical}')
            target=torch.empty_like(source)
            for name,call,reads,writes in (
                ('copy',lambda:target.copy_(source),size,size),
                ('add',lambda:torch.add(source,1.0,out=target),size,size),
                ('sum',lambda:source.sum(dtype=torch.float32),size,4),
            ):
                for _ in range(3): result=call()
                torch.npu.synchronize(logical)
                rows=[]
                for rep in range(21):
                    start=time.perf_counter_ns()
                    result=call()
                    torch.npu.synchronize(logical)
                    end=time.perf_counter_ns()
                    rows.append(dict(die=di,logical_device=logical,op=name,repeat=rep+1,input_bytes=size,read_bytes=reads,
                                     write_bytes=writes,wall_ns=end-start))
                if name=='sum': correct=result.item()==size//2
                else: correct=bool(torch.all(target==(1 if name=='copy' else 2)).item())
                if not correct:raise RuntimeError(('HBM output mismatch',di,name,size))
                for row in rows:
                    row['validated_elements']=size//2
                    print(json.dumps(row),file=out)
            del source,target,result
