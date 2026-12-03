"""910c, run-specific identity, health, capacity and all-die gates. No mutating operations."""
import datetime, hashlib, json, os, re, shutil, socket, subprocess, urllib.request
from pathlib import Path
VOL=Path('/root/syf/data_yf'); BASE=VOL/'yuhao_vllm_ascend_repro_yh'; MODEL=BASE/'model'; A=BASE/'runs_yh/colocated-a-20261201'; R=BASE/'runs_yh/colocated-b-20261201'; E=R/'evidence'; CLIENT=VOL/'colocated-load-20261201-0xYLK5'; S=CLIENT/'dual-driver-01'; CID='ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3'; IMG='sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef'; UUID='3200034b-d91e-41a7-955c-a8382e4dd1b8'; G=1<<30
O=urllib.request.build_opener(urllib.request.ProxyHandler({})); now=lambda:datetime.datetime.now(datetime.timezone.utc).isoformat(); load=lambda p:json.loads(p.read_text()); sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def need(ok,msg):
    if not ok: raise RuntimeError(str(msg))
def run(*a,timeout=20):return subprocess.check_output([str(x) for x in a],text=True,stderr=subprocess.STDOUT,timeout=timeout).strip()
def write(p,obj):p.write_text(obj if isinstance(obj,str) else json.dumps(obj,indent=2,ensure_ascii=False)+'\n')
def append(p,obj):
    with p.open('a') as f: print(json.dumps(obj),file=f)
def http(port,path,timeout=5):
    with O.open(f'http://127.0.0.1:{port}'+path,timeout=timeout) as res: need(res.status==200,res.status);return res.read().decode()
def ins(cid,rep):
    need(re.fullmatch('[0-9a-f]{64}',cid) and ((cid==CID)==(rep=='A')),'CID');d=json.loads(run('docker','inspect','--type','container',cid))[0]; label=d['Config']['Labels'];rid='colocated-'+rep.lower()+'-20261201';need(d['Id']==cid and d['Name']=='/yuhao-'+rid and d['Image']==IMG and all(label.get(k)==v for k,v in {'owner':'yuhao-vllm-repro','experiment':'colocated-concurrency','run_id':rid,'replica':rep}.items()),'container identity');return d
def state(cid,rep):
    d=ins(cid,rep);s=d['State'];need(s['Running'] and not s['OOMKilled'] and not s['Paused'] and d['RestartCount']==0,(rep,s));
    if rep=='A':need(s['Pid']==253522 and s['StartedAt']=='2026-12-01T02:15:27.189053488Z','A PID/start drift')
    cg=re.search(r'^\d+:memory:(/[^\n]+)$',Path(f"/proc/{s['Pid']}/cgroup").read_text(),re.M)[1]; need(cid in cg,'cgroup mismatch'); group=Path('/sys/fs/cgroup/memory')/cg[1:]; mem={k:int((group/('memory.'+k)).read_text()) for k in ('usage_in_bytes','max_usage_in_bytes','limit_in_bytes','failcnt')};mem.update({k:int(v) for k,v in re.findall(r'^(total_rss|total_cache|total_swap|total_shmem|total_unevictable) (\d+)$',(group/'memory.stat').read_text(),re.M)});need(mem['failcnt']==0 and mem['limit_in_bytes']==768*G and not d['HostConfig']['OomKillDisable'],(rep,mem));return dict(cid=cid,pid=s['Pid'],started=s['StartedAt'],memory=mem,oom_killed=s['OOMKilled'],restart=d['RestartCount'])
def host():return {k:int(v) for k,v in re.findall(r'^(MemTotal|MemAvailable|MemFree|Cached|Mlocked|Unevictable|SwapFree|Shmem):\s+(\d+)',Path('/proc/meminfo').read_text(),re.M)}
def gauges(port):
    raw=http(port,'/metrics'); keys=['num_requests_running','num_requests_waiting','generation_tokens_total','prompt_tokens_total','kv_cache_usage_perc','num_preemptions_total']; ret={}
    for k in keys:
        vals=[float(l.split()[-1]) for l in raw.splitlines() if l.startswith('vllm:'+k+'{')];need(len(vals)==1,(port,k,vals));ret[k]=vals[0]
    return ret
def endpoint(rep,idle=True):
    port=18561+(rep=='B');http(port,'/health');model=json.loads(http(port,'/v1/models'))['data'];need(len(model)==1 and model[0]['id']=='colocated-'+rep.lower() and model[0]['max_model_len']==8192,model);g=gauges(port)
    if idle:need(g['num_requests_running']==g['num_requests_waiting']==0,(rep,g))
    return dict(model=model,metrics=g)
def own_pid(pid,cid):return cid in Path(f'/proc/{pid}/cgroup').read_text()
def devices(text,bcid=None):
    # A numeric chip row and a numeric process row both begin with `card chip`;
    # only the PCI column identifies chip telemetry. Exactly one worker per active die.
    pending=None;dies={};idle=set();workers={}; target=set(range(8)); all16=set(range(16))
    for line in text.splitlines():
        if not line.startswith('|'):continue
        c=[v.strip() for v in line.strip().strip('|').split('|')];h=re.fullmatch(r'(\d+)\s+Ascend910',c[0]);n=re.fullmatch(r'(\d+)\s+(\d+)',c[0]);empty=re.fullmatch(r'No running processes found in NPU ([0-7])',c[0])
        if h:need(pending is None and int(h[1])<8 and len(c)==3 and c[1]=='OK','unhealthy/malformed card');pending=int(h[1]);continue
        if n and len(c)==3 and re.fullmatch(r'[0-9A-Fa-f]{4}:[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}\.\d',c[1]):
            chip,di=map(int,n.groups());need(pending is not None and chip in (0,1) and di==2*pending+chip and di not in dies,'chip topology');m=re.fullmatch(r'(\d+)\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*65536',c[2]);need(m,'bad telemetry');util,hbm=map(int,m.groups());dies[di]={'card':pending,'chip':chip,'pci':c[1],'ai':util,'hbm_mb':hbm};pending=None
            if not bcid and di in target:need(util==0 and hbm<=4096,('target is busy',di,util,hbm))
        elif n and len(c)==4 and c[1].isdigit():
            card,chip=map(int,n.groups());di=2*card+chip;pid=int(c[1]);owner=CID if card>=4 else bcid;rank=di%8
            need(owner and pending is None and chip in (0,1) and di in dies and di not in workers and own_pid(pid,owner),('foreign or duplicate process',line));title=Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')[0].decode();need(title==f'VLLM::Worker_TP{rank}_EP{rank}',('rank',line,title));workers[di]={'pid':pid,'cid':owner,'rank':rank,'title':title}
        elif empty: card=int(empty[1]);need(card not in idle and pending is None,'idle duplicate');idle.add(card)
        else:need(not re.match(r'\d|No running',c[0]) and pending is None,'unrecognized record: '+line)
    need(pending is None and set(dies)==all16 and set(workers)==(all16 if bcid else all16-target) and idle==(set() if bcid else set(range(4))),'incomplete 16-die / process evidence');return dict(dies=dies,workers=workers,idle=sorted(idle))
def before(text):
    # Floor is live A's entire observed cgroup peak (including charged file cache),
    # rounded up, plus 96 GiB untouched host reserve. No cache-overlap credit needed.
    a=state(CID,'A');avail=host()['MemAvailable']*1024;floor=((a['memory']['max_usage_in_bytes']+G-1)//G+96)*G;need(avail>=floor,('MemAvailable below A peak+96GiB',avail,floor));need(run('findmnt','-n','-T',R,'-o','TARGET,FSTYPE,UUID').split()==[str(VOL),'xfs',UUID] and 'rw' in run('findmnt','-n','-T',R,'-o','OPTIONS').split(',') and R.stat().st_dev==Path('/dev/disk/by-uuid/'+UUID).stat().st_rdev,'mount drift');need(shutil.disk_usage(VOL).free>100*G and shutil.disk_usage(run('docker','info','-f','{{.DockerRootDir}}')).free>10*G,'low disk');ep=endpoint('A');n=devices(text)
    for port in (18562,28562):
        need(not run('ss','-H','-lnt','sport','=',':'+str(port)),('port occupied',port));
        with socket.socket() as sock:sock.bind(('127.0.0.1',port))
    append(E/'preflight.jsonl',dict(utc=now(),a=a,available=avail,required=floor,npu=n,endpoint=ep));return n
