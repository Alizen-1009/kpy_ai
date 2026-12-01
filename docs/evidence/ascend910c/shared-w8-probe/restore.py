import json,subprocess as s,time,urllib.request
from pathlib import Path
P=Path(__file__).parent
a=json.loads((P/'original.inspect.json').read_text()); cid=a['Id']
b=json.loads(s.check_output(['docker','inspect',cid]))[0]
def norm(x):
 if isinstance(x,dict): return {k:norm(v) for k,v in x.items()}
 if isinstance(x,list): return sorted([norm(v) for v in x],key=lambda v:json.dumps(v,sort_keys=True))
 return x
for k in ('Id','Image','Config','HostConfig','Mounts'):
 assert norm(a[k])==norm(b[k]), k+' changed'
t=s.check_output(['npu-smi','info'],text=True)
assert all('No running processes found in NPU '+str(n) in t for n in range(4,8))
(P/'restore-resource.txt').write_text(t)
s.check_call(['docker','start',cid])
def api(p,data=None):
 req=urllib.request.Request('http://127.0.0.1:18550'+p,data=json.dumps(data).encode() if data else None,headers={'Content-Type':'application/json'})
 return urllib.request.urlopen(req,timeout=120).read().decode()
for i in range(120):
 try:
  api('/health'); m=json.loads(api('/v1/models')); assert m['data'][0]['id']=='dspark-fix-20261122T012300Z'; break
 except Exception: time.sleep(15)
else: raise RuntimeError('RESTORE FAILED health timeout')
r=json.loads(api('/v1/completions',{'model':m['data'][0]['id'],'prompt':'Reply with OK.','max_tokens':8,'temperature':0})); assert r['choices']
result={'restored':True,'config_verified':'recursive list order normalized','models':m,'completion':r}
(P/'restore.json').write_text(json.dumps(result,indent=2)); print(json.dumps(result))
