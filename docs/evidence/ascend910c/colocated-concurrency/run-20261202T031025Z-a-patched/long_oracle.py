"""Independent long-input monolithic oracle for the 4096/256 PD comparison."""
import gzip,json
import urllib.request
from run_sweep import get
import site_guard as g
def collect(label):
    d,cfg,cid=get(label)
    folder=d/'monolithic-oracle'
    if (folder/'4096-0-response.json').exists(): return
    with gzip.open(g.ROOT/'prompts.jsonl.gz','rt') as f:
        prompt=sum((json.loads(next(f))['prompt'] for _ in range(4)),[])
    g.need(len(prompt)==4096,'long oracle input')
    body=dict(model=cfg['name'],prompt=prompt,max_tokens=256,min_tokens=256,temperature=0,ignore_eos=True,
              add_special_tokens=False,return_token_ids=True,stream=False)
    g.idle(cfg['port'],cfg['name'])
    g.save(folder/'4096-0-request.json',body)
    rq=urllib.request.Request(f"http://127.0.0.1:{cfg['port']}/v1/completions",json.dumps(body).encode(),{'Content-Type':'application/json'})
    with g.HTTP.open(rq,timeout=1200) as response: res=json.load(response)
    g.need(len(res['choices'][0]['token_ids'])==256 and res['usage']['prompt_tokens']==4096 and res['usage']['completion_tokens']==256
           and res['choices'][0]['finish_reason']=='length' and res['choices'][0]['text'],'long oracle output')
    g.save(folder/'4096-0-response.json',res)
    g.save(folder/'4096-0-idle.json',g.idle(cfg['port'],cfg['name']))
