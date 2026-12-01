"""Read-only A/host snapshot; no model request, process control, or NPU mutation."""
import datetime, json, pathlib, subprocess, sys, urllib.request

CID = 'ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3'
RUN = 'colocated-a-20261201'
LABELS = {'run_id':RUN, 'owner':'yuhao-vllm-repro','experiment':'colocated-concurrency','replica':'A'}

def cmd(*args): return subprocess.check_output(args, text=True, timeout=12)
def state():
    ns = datetime.datetime.now(datetime.timezone.utc).isoformat()
    d = json.loads(cmd('docker','inspect',CID))[0]
    if d['Id'] != CID or not all(d['Config']['Labels'].get(k)==v for k,v in LABELS.items()): raise ValueError('foreign A')
    result = dict(utc=ns,cid=CID,labels=d['Config']['Labels'],state=d['State'], image=d['Image'], restart_count=d['RestartCount'])
    m = pathlib.Path('/proc/meminfo').read_text().splitlines()
    result['host_memory'] = [l for l in m if l.startswith(('MemAvailable:', 'Shmem:', 'Mlocked:'))]
    if d['State']['Running']:
        pid=d['State']['Pid']; cg=pathlib.Path('/proc/%s/cgroup'%pid).read_text().splitlines()
        grp=next((l.split(':',2)[2] for l in cg if 'memory' in l.split(':')[1].split(',')),None)
        if grp:
            root=pathlib.Path('/sys/fs/cgroup/memory')/grp.lstrip('/')
            result['cgroup_memory_bytes'] = {n:(root/n).read_text().strip() for n in ('memory.usage_in_bytes','memory.max_usage_in_bytes','memory.failcnt') if (root/n).is_file()}
    client=urllib.request.build_opener(urllib.request.ProxyHandler({})); result['http']={}
    for name in ('/health','/v1/models','/metrics'):
        try:
            with client.open('http://127.0.0.1:18561'+name, timeout=10) as r:
                body=r.read().decode(); result['http'][name] = {'status':r.status,'body':body if name!='/metrics' else '\n'.join(l for l in body.splitlines() if l.startswith(('vllm:num_requests_running{','vllm:num_requests_waiting{','vllm:generation_tokens_total{','vllm:num_preemptions_total{','vllm:request_success_total{','vllm:kv_cache_usage_perc{')))}
        except Exception as e: result['http'][name]={'error':repr(e)}
    return result
if __name__=='__main__': print(json.dumps(state(),indent=2))
