"""Single supervised run. Only the parent (supervise.py) stops B. No retries or reuse of partial levels."""
from guard import *
import gzip, sys, time
from launch_b import main as launch
HCLIENT='dd6d491277ef790e1fac85702111a35722b021cfe9f421717215ec724623de62'; HSTAGE='d3073bd31dae9c1fb64692662471ffe81dacfe975b0149f1ed622d9ba0a7ca3f'; HMAN='980139226397d523118a0dbb4f27bb408f95ecebd7065f10f8eaea117af041fc'; HCORP='fc9c2e990af07c4dc64f2a35805a8af8db82a3e032df4b2c70f4512e65354643'
def both():return {r:endpoint(r) for r in ('A','B')}
def main():
    need(not S.exists() and CLIENT.resolve()==CLIENT and run('findmnt','-n','-o','UUID','-T',CLIENT)==UUID,'foreign data or existing sweep');S.mkdir(mode=0o700)
    f=CLIENT/'formal-driver-01';need(load(f/'exit.json')['exit_code']==0 and sha(f/'run_colocated_stage.sh')==HSTAGE and sha(CLIENT/'colocated_load.py')==HCLIENT and sha(CLIENT/'manifest.json')==HMAN,'baseline drift');
    for n in ('colocated_load.py','prompts.jsonl.gz','manifest.json'):(S/n).symlink_to(CLIENT/n)
    stage=f/'run_colocated_stage.sh';shutil.copyfile(stage,S/stage.name);cor=gzip.decompress((S/'prompts.jsonl.gz').read_bytes());need(hashlib.sha256(cor).hexdigest()==HCORP,'corpus');first=json.loads(cor.splitlines()[0]);del cor
    write(S/'driver-config.json',dict(client_sha256=HCLIENT,stage_sha256=HSTAGE,corpus_uncompressed=HCORP,manifest=HMAN,baseline=str(f),formal=['bash',stage.name,'B','measure','B-measure-01'],concurrency='global, worker % 2, A first',seconds=60,min_completed='2*C',request_timeout=1200,drain_timeout=1200,round_timeout=3600));launch();cid=(R/'runtime/container.cid').read_text().strip();state(cid,'B');write(E/'container.cid',cid+'\n');deadline=time.monotonic()+2400
    while time.monotonic()<deadline:
        state(cid,'B');
        try:http(18562,'/v1/models');break
        except OSError:time.sleep(5)
    else:raise TimeoutError('B models not ready in 2400s')
    baseline=both();write(E/'ready.json',baseline);raw=run('npu-smi','info');write(E/'ready-npu.txt',raw+'\n');write(E/'ready-devices.json',devices(raw,cid));listeners=run('ss','-lntpH').splitlines();d=ins(cid,'B');bpid=d['State']['Pid'];owned=[]
    for l in listeners:
        pids=re.findall(r'pid=(\d+)',l)
        if any(own_pid(p,cid) for p in pids):owned.append(l)
    for port in [18562,28562]:
        ls=run('ss','-H','-lntp','sport','=',':'+str(port)).splitlines();need(ls and all(any(own_pid(p,cid) for p in re.findall(r'pid=(\d+)',l)) for l in ls),'wrong listener');
        if port==18562:need(all('127.0.0.1:18562' in l for l in ls),'not loopback')
    write(E/'owned-listeners.txt','\n'.join(owned)+'\n');fields=['Devices','Privileged','NetworkMode','IpcMode','SecurityOpt','OomKillDisable','NanoCpus','Memory','PidsLimit','ShmSize','CpusetMems','MemorySwap','Ulimits'];write(E/'inspect-selected.json',dict(id=cid,state=d['State'],image=d['Image'],labels=d['Config']['Labels'],host={k:d['HostConfig'].get(k) for k in fields},mounts=d['Mounts']))
    ns={r:{k:os.readlink(f'/proc/{p}/ns/{k}') for k in ['ipc','mnt','pid','net']} for r,p in [('A',253522),('B',bpid)]};need(all((ns['A'][k]==ns['B'][k])==(k=='net') for k in ns['A']),'namespace drift');write(E/'namespaces.json',ns)
    write(E/'inside.txt',run('docker','exec',cid,'bash','-lc','ls -d /dev/davinci*; df -B1 /dev/shm; ls -li /tmp/v41_engram_localowner /tmp/v41_hash_mode; ulimit -l; grep -E "^(Mems_allowed_list|Cpus_allowed_list|VmLck|VmPin):" /proc/1/status; python3 -B -c "import importlib.metadata as m;print({k:m.version(k) for k in (\x27vllm\x27,\x27vllm-ascend\x27,\x27torch_npu\x27)})"')+'\n');actual=run('docker','exec',cid,'bash','-c','printf "%s\\n" /dev/davinci[0-9]*').splitlines();need(set(actual)=={f'/dev/davinci{i}' for i in range(8)},'unexpected in-container visible dies')
    log=run('docker','logs',cid);init=set(re.findall(r'world_size=8 rank=(\d+) local_rank=(\d+) distributed_init_method=tcp://127\.0\.0\.1:28562 backend=hccl',log));need(init=={(str(i),str(i)) for i in range(8)} and 'FULL_DECODE_ONLY' in log and 'TP rank 0, EP rank 0' in log,'B HCCL ranks/graph');write(E/'startup-lines.txt','\n'.join(l for l in log.splitlines() if re.search('world_size=8|assigned as DP rank|KV cache|Graph capturing|Model loading took|FULL_DECODE_ONLY|Engram|engram',l,re.I))+'\n')
    ids=first['prompt'];need(len(ids)==1024 and hashlib.sha256(json.dumps(ids,separators=(',',':')).encode()).hexdigest()==first['token_sha256'],'prompt drift');req=dict(model='colocated-b',prompt=ids,min_tokens=256,max_tokens=256,ignore_eos=True,add_special_tokens=False,temperature=0,stream=False);t=time.monotonic()
    with O.open(urllib.request.Request('http://127.0.0.1:18562/v1/completions',json.dumps(req).encode(),{'Content-Type':'application/json'}),timeout=180) as res: resp=json.load(res)
    write(E/'smoke-usage.json',dict(request=req,response=resp,elapsed_s=time.monotonic()-t));u=resp['usage'];need(resp['model']=='colocated-b' and [u[k] for k in ('prompt_tokens','completion_tokens','total_tokens')]==[1024,256,1280] and resp['choices'][0]['text'].strip() and resp['choices'][0]['finish_reason']=='length','smoke oracle');time.sleep(6);post=both();write(E/'after-smoke.json',post);need(all(post['B']['metrics'][k]-baseline['B']['metrics'][k]==v and post['A']['metrics'][k]==baseline['A']['metrics'][k] for k,v in [('generation_tokens_total',256),('prompt_tokens_total',1024)]),'counter mismatch')
    ep=['--endpoint','http://127.0.0.1:18561','colocated-a','--endpoint','http://127.0.0.1:18562','colocated-b'];argv=['python3','-B','colocated_load.py',*ep,'--mode','pilot','-c','2','--seconds','10','--request-timeout','1200','--round-timeout','3600','--drain-timeout','1200','--corpus','prompts.jsonl.gz','--out','B-split-check'];write(S/'check-argv.json',argv)
    with (S/'B-split-check.log').open('x') as out: subprocess.run(argv,cwd=S,stdout=out,stderr=subprocess.STDOUT,check=True,timeout=450)
    summary=load(S/'B-split-check/summary.json');rep=summary['repeats'][0];need(summary['status']=='complete' and summary['calibration']['generation_deltas']==[512,512] and all(x>0 for x in rep['steady']['generation_deltas']) and rep['drained_generation_deltas']==[d['successful']*256 for d in rep['drained_by_endpoint']] and rep['peak_inflight']==2 and not rep['issues'],'split check');write(S/'start-formal.json',dict(utc=now(),endpoints=both()));
    with (S/'stage.log').open('x') as out:subprocess.run(['bash',stage.name,'B','measure','B-measure-01'],cwd=S,stdout=out,stderr=subprocess.STDOUT,check=True,timeout=8*3600)
    write(S/'end-formal.json',dict(utc=now(),endpoints=both()));need(all(load(S/f'B-measure-01/C{c}/summary.json')['status']=='complete' for c in (1,2,4,8,16,32,64,128,256)),'partial')
if __name__=='__main__':main()
