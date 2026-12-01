"""Run via ssh 910c python3 - < this_file; stdout is bounded header evidence."""
import os,json,struct,datetime
root='/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model'
def load(name):
    with open(root+'/'+name) as f: return json.load(f)
idx=load('quant_model_weights.safetensors.index.json'); w=idx['weight_map']
sel={k:v for k,v in w.items() if k.startswith('layers.30.') and any(x in k for x in ('.shared_experts.','.experts.124.','.experts.35.','.attn.','engram','rotation'))}
# Engram lives in layers 1 and 14; separate assets, not layer 30.
extra=['engram_extra.safetensors','optional/quarot.safetensors']+[f'engram_int8/layers_{i}_engram_embed.{kind}.safetensors' for i in (1,14) for kind in ('weight','scale')]
files={}
for name in sorted(set(sel.values())|set(extra)):
    with open(root+'/'+name,'rb') as f:
        length=struct.unpack('<Q',f.read(8))[0]
        if length>32*1024*1024: raise ValueError('header size guard')
        header=json.loads(f.read(length))
    entries={k:v for k,v in header.items() if k in sel or name in extra}
    files[name]={'asset_path':root+'/'+name,'header_length':length,'bytes_read':8+length,'entries':entries}
q=load('quant_model_description.json')
result={'captured_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'host':'910c','root':root,'method':'stdlib only; 8-byte length then JSON header; no tensor payload, no hashes, no container commands','index_path':root+'/quant_model_weights.safetensors.index.json','index_excerpt':sel,'quant_description_path':root+'/quant_model_description.json','quant_description_excerpt':{k:v for k,v in q.items() if k in sel or k in ('group_size','model_quant_type','version')},'config':load('config.json'),'files':files,'index_engram_rotation_names':{k:v for k,v in w.items() if 'engram' in k or 'rotation' in k},'engram_directory_entries':os.listdir(root+'/engram_int8')}
print(json.dumps(result,indent=2))
