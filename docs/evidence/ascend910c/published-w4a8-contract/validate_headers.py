"""Validate captured header excerpts; does not certify payload integrity."""
import json
import math
from pathlib import Path


def validate(data):
    sizes={'I8':1,'U8':1,'BF16':2,'F16':2,'F32':4,'I32':4,'I64':8}
    checked=0
    for filename, info in data['files'].items():
        intervals=[]
        assert info['bytes_read']==8+info['header_length'],filename
        for name,tensor in info['entries'].items():
            if name=='__metadata__':continue
            shape=tensor['shape']
            assert all(isinstance(n,int) and n>=0 for n in shape),name
            start,end=tensor['data_offsets']
            assert 0<=start<=end,name
            assert end-start==math.prod(shape)*sizes[tensor['dtype']],name
            intervals.append((start,end,name));checked+=1
        intervals.sort()
        for previous,current in zip(intervals,intervals[1:]):
            assert previous[1]<=current[0],(filename,previous[2],current[2])
    for name,filename in data['index_excerpt'].items():
        assert name in data['files'][filename]['entries'],(name,filename)
    for projection,n,k in [('w1',2304,5120),('w3',2304,5120),('w2',5120,2304)]:
        prefix='layers.30.ffn.shared_experts.'+projection
        for suffix,dtype,shape in [('weight','I8',[n,k]),('weight_scale','F32',[n,1]),('weight_offset','F32',[n,1])]:
            name=prefix+'.'+suffix
            entry=data['files'][data['index_excerpt'][name]]['entries'][name]
            assert entry['dtype']==dtype and entry['shape']==shape,name
    return {'header_entries_checked':checked,'indexed_entries_checked':len(data['index_excerpt']),
            'shared_geometry_checked':True,'payload_validated':False,'runtime_semantics_validated':False}


if __name__=='__main__':
    root=Path(__file__).parent
    print(json.dumps(validate(json.loads((root/'headers.json').read_text())),indent=2))
