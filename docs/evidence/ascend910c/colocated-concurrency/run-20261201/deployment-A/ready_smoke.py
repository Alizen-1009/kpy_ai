"""A-only bounded wait + one one-token request + one 1024/256 request. No restarts or matrix."""
import datetime, gzip, hashlib, json, re, subprocess, sys, time, urllib.request
from pathlib import Path
R=Path(__file__).resolve().parent; CID=(R/'container.cid').read_text().strip(); assert re.fullmatch('[0-9a-f]{64}',CID)
OLD='7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db'; base='http://127.0.0.1:18561'; MODEL='colocated-a'; O=urllib.request.build_opener(urllib.request.ProxyHandler({})); clock=lambda:datetime.datetime.now(datetime.timezone.utc).isoformat(); sha=lambda b:hashlib.sha256(b).hexdigest()
def run(*a): return subprocess.check_output(a,text=True,stderr=subprocess.STDOUT)
def save(n,x): (R/n).write_text(x if isinstance(x,str) else json.dumps(x,indent=2,ensure_ascii=False)+'\n')
def live():
    d=json.loads(run('docker','inspect',CID))[0]; assert d['Id']==CID and d['Image']=='sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef' and d['Config']['Labels']['run_id']=='colocated-a-20261201' and d['Config']['Labels']['replica']=='A'; return d
def capture(state):
    h=state['HostConfig']; save('inspect-selected.json',dict(Id=CID,Name=state['Name'],Image=state['Image'],State=state['State'],Labels=state['Config']['Labels'],Isolation={k:h.get(k) for k in ('Privileged','Devices','IpcMode','NetworkMode','PidMode','CapAdd','SecurityOpt','ShmSize','Memory','MemorySwap','NanoCpus','PidsLimit','Ulimits','CpusetCpus','CpusetMems')},Mounts=[{k:m[k] for k in ('Type','Source','Destination','RW')} for m in state['Mounts']]))
def hoststats(d):
    host={k:int(v) for k,v in re.findall(r'^(MemTotal|MemAvailable|MemFree|Cached|Shmem|Mlocked|Unevictable|SwapFree):\s+(\d+)',Path('/proc/meminfo').read_text(),re.M)}; row=dict(utc=clock(),host_kib=host)
    if d['State']['Running']:
        pid=d['State']['Pid']; cg=re.search(r'^\d+:memory:(/.*)$',Path(f'/proc/{pid}/cgroup').read_text(),re.M)[1]; assert CID in cg; c=Path('/sys/fs/cgroup/memory')/cg[1:]; row['cgroup_path']=cg
        row['cgroup']={k:int((c/k).read_text()) for k in ['memory.usage_in_bytes','memory.max_usage_in_bytes','memory.limit_in_bytes','memory.failcnt']}; row['stat_bytes']={k:int(v) for k,v in re.findall(r'^(total_rss|total_cache|total_unevictable|total_shmem|total_swap) (\d+)$',(c/'memory.stat').read_text(),re.M)}
        row['numa_kib']={p.parent.name:{k:int(v) for k,v in re.findall(r'(MemFree|MemUsed|Mlocked):\s+(\d+)',p.read_text())} for p in sorted(Path('/sys/devices/system/node').glob('node*/meminfo'))}
    with (R/'memory-samples.jsonl').open('a') as f: print(json.dumps(row),file=f)
def http(path,data=None,timeout=5):
    req=urllib.request.Request(base+path,None if data is None else json.dumps(data,ensure_ascii=False).encode(),{'Content-Type':'application/json'}); 
    with O.open(req,timeout=timeout) as res: return res.read().decode()
def logs():
    p=subprocess.run(['docker','logs',CID],stdout=subprocess.PIPE,stderr=subprocess.STDOUT); s=p.stdout.decode(errors='replace'); s=re.sub(r'\b(?:hf_[a-zA-Z\d]{18,}|sk-[a-zA-Z\d_-]{20,})\b','[redacted]',s); save('container.log',s); return s
def post(name,prompt,n,want=None):
    req=dict(model=MODEL,prompt=prompt,temperature=0,min_tokens=n,max_tokens=n,ignore_eos=True,add_special_tokens=False,stream=False); t=time.monotonic(); response=json.loads(http('/v1/completions',req,300)); save(name+'.json',dict(request=req,response=response,elapsed_s=time.monotonic()-t,utc=clock())); choice=response['choices'][0]; u=response['usage']; assert response['model']==MODEL and len(response['choices'])==1 and choice['text'] and choice['finish_reason']=='length' and u['completion_tokens']==n and u['total_tokens']==u['prompt_tokens']+n and (want is None or u['prompt_tokens']==want); return {'usage':u,'text_preview':choice['text'][:160]}
def metrics(): return ''.join(l+'\n' for l in http('/metrics').splitlines() if l.startswith(('vllm:prompt_tokens_total{','vllm:generation_tokens_total{','vllm:num_requests_running{','vllm:num_requests_waiting{','vllm:kv_cache_usage_perc{','vllm:num_preemptions_total{')))
def main():
    assert not (R/'smoke-short.json').exists() and not (R/'smoke-usage.json').exists(), 'one-shot checks already submitted'; t=time.monotonic(); last=-1e6
    while time.monotonic()-t < 2400:
        d=live(); assert d['State']['Running'],d['State']; now=time.monotonic()
        if now-last>=20: hoststats(d); last=now
        try: identity=json.loads(http('/v1/models')); break
        except OSError: time.sleep(5)
    else: raise TimeoutError('no /v1/models within 2400s')
    assert [i['id'] for i in identity['data']]==[MODEL] and identity['data'][0]['max_model_len']==8192; save('models.json',identity)
    listener=run('ss','-ltnpH','sport','=',':18561'); assert all('127.0.0.1:18561' in row for row in listener.splitlines()) and listener.strip(); pids=set(re.findall(r'pid=(\d+)',listener)); assert pids and all(CID in Path('/proc/'+pid+'/cgroup').read_text() for pid in pids); save('listener.txt',listener)
    assert http('/health').strip() in ('','{}','null'); save('metrics-before.txt',metrics()); s=logs(); assert 'FULL_DECODE_ONLY' in s
    corpus=gzip.decompress((R/'prompts.jsonl.gz').read_bytes()); assert sha(corpus)=='fc9c2e990af07c4dc64f2a35805a8af8db82a3e032df4b2c70f4512e65354643'; row=json.loads(corpus.splitlines()[0]); ids=row['prompt']; assert len(ids)==1024 and all(type(i)==int for i in ids) and sha(json.dumps(ids,separators=(',',':')).encode())==row['token_sha256']
    small=post('smoke-short','The capital city of France is',1); fixed=post('smoke-usage',ids,256,1024); time.sleep(6); save('metrics-after.txt',metrics()); hoststats(live()); save('ready-npu.txt',clock()+'\n'+run('npu-smi','info'))
    result=dict(utc=clock(),CID=CID,endpoint=base,served_model_name=MODEL,smoke=small,fixed=fixed,corpus_id=row['id'],prompt_sha256=row['token_sha256'],historical_container=run('docker','inspect','-f','{{.Id}} {{.State.Status}}',OLD).strip(),final_health=http('/health'),retained_running=live()['State']['Running']); assert result['historical_container']==OLD+' exited' and result['retained_running']; save('checks.json',result); print(json.dumps(result,ensure_ascii=False),flush=True)
try: main()
finally: capture(live()); logs()
