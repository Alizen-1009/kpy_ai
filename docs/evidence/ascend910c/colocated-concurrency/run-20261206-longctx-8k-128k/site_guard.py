"""910C run-specific read-only probes and deployment gates. Execute on the host."""
import datetime
import hashlib
import json
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VOL = Path('/root/syf/data_yf')
BASE = VOL / 'yuhao_vllm_ascend_repro_yh'
MODEL = BASE / 'model'
ORIG = 'ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3'
IMG = 'sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef'
UUID = '3200034b-d91e-41a7-955c-a8382e4dd1b8'
GIB = 1024 ** 3
FIX = 'a3ba226c6ef0e350884fe33a1f87ec720f86b90862d047cca3ca8b2ae0d3b311'
MODULE = '/vllm-workspace/vllm-ascend/vllm_ascend/ops/triton/compressor/compressor_triton.py'
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def need(ok, msg):
    if not ok:
        raise RuntimeError(str(msg))

def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def run(*args, timeout=60):
    return subprocess.check_output([str(x) for x in args], text=True, timeout=timeout).strip()

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def read(path):
    return json.loads(Path(path).read_text())

def save(path, obj):
    with Path(path).open('x') as out:
        out.write((obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False)) + '\n')

def append(path, obj):
    with Path(path).open('a') as out:
        print(json.dumps(obj, ensure_ascii=False), file=out)

def volume(path=ROOT):
    m = run('findmnt','-n','-T',path,'-o','SOURCE,TARGET,FSTYPE,UUID,OPTIONS')
    dev, tgt, fs, uuid, opts = m.split()
    need((tgt, fs, uuid) == (str(VOL), 'xfs', UUID) and 'rw' in opts.split(',')
         and path.stat().st_dev == Path(dev).stat().st_rdev, ('volume drift',m))
    return m

def inspect(cid):
    need(re.fullmatch('[0-9a-f]{64}',cid),'bad full CID')
    r=json.loads(run('docker','inspect','--type','container',cid))[0]
    need(r['Id']==cid and r['Image']==IMG, ('image/CID drift',cid))
    return r

def summary(r):
    return {k:r[k] for k in ('Id','Name','Image','State','RestartCount','Mounts')} | {
        'labels':r['Config']['Labels'],'devices':r['HostConfig']['Devices'], 'security':{
            k:r['HostConfig'][k] for k in ('Privileged','SecurityOpt','IpcMode','Memory','PidsLimit','OomKillDisable')}}

def orig():
    r=inspect(ORIG)
    labels=r['Config']['Labels']
    need(r['Name']=='/yuhao-colocated-a-20261201' and labels['run_id']=='colocated-a-20261201'
         and labels['owner']=='yuhao-vllm-repro' and labels['replica']=='A' and
         labels['experiment']=='colocated-concurrency' and not r['State']['OOMKilled'] and
         r['RestartCount']==0,'original identity/state drift')
    need({e['PathOnHost'] for e in r['HostConfig']['Devices'] if re.fullmatch('/dev/davinci[0-9]+',e['PathOnHost'])}
         =={f'/dev/davinci{i}' for i in range(8,16)}, 'original devices drift')
    return r

def http(port,path,timeout=5):
    with HTTP.open(f'http://127.0.0.1:{port}'+path,timeout=timeout) as res:
        need(res.status==200,(port,path,res.status))
        return res.read().decode()

def service(port,name):
    health=http(port,'/health')
    models=json.loads(http(port,'/v1/models'))
    need([(x['id'],x['root'],x['max_model_len']) for x in models['data']]==[(name,str(MODEL),8192 if name=='colocated-a' else 131072)],models)
    body=http(port,'/metrics')
    gauges={}; raw_gauges={}
    for key in ('num_requests_running','num_requests_waiting','generation_tokens_total','prompt_tokens_total'):
        lines=[x for x in body.splitlines() if x.startswith('vllm:'+key+'{')]
        need(len(lines)==1,(port,key,lines))
        raw_gauges[key]=lines[0]
        gauges[key]=float(lines[0].split()[-1])
    return {'name':name,'port':port,'health_http_status':200,'health_body':health,
            'models':models,'metrics':gauges,'raw_gauges':raw_gauges}

def idle(port,name):
    samples=[]
    for i in range(2):
        if i: time.sleep(3)
        row=service(port,name)
        need(all(row['metrics'][k]==0 for k in ('num_requests_running','num_requests_waiting')),('busy',row))
        cmd=['ss','-Hnt','state','established','sport','=',f':{port}']
        row['established_connections']={'utc':now(),'argv':cmd,'stdout':run(*cmd)}
        need(not row['established_connections']['stdout'],('live connections',port,row['established_connections']))
        samples.append(row)
    need(samples[0]['metrics']==samples[1]['metrics'],('traffic changed',samples))
    return samples

def topology(text):
    pending=None
    dies={}
    workers={}
    empty=[]
    for line in text.splitlines():
        if not line.startswith('|'): continue
        cells=[v.strip() for v in line.strip().strip('|').split('|')]
        head=re.fullmatch(r'(\d+)\s+Ascend910',cells[0])
        if head:
            need(pending is None and len(cells)==3 and cells[1]=='OK',('NPU health',line))
            pending=int(head[1])
            continue
        nums=re.fullmatch(r'(\d+)\s+(\d+)',cells[0])
        if nums and pending is not None and len(cells)==3:
            chip,di=map(int,nums.groups())
            need(di==2*pending+chip and chip in (0,1) and di not in dies and re.fullmatch(r'[\da-fA-F]{4}:[\da-fA-F]{2}:[\da-fA-F]{2}\.\d',cells[1]),line)
            m=re.fullmatch(r'(\d+)\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*65536',cells[2])
            need(m,line)
            dies[di]={'card':pending,'chip':chip,'bus':cells[1],'aicore':int(m[1]),'hbm_mib':int(m[2])}
            pending=None
        elif nums and len(cells)==4 and cells[1].isdigit():
            card,chip=map(int,nums.groups())
            di=2*card+chip
            pid=int(cells[1])
            cgroups=Path(f'/proc/{pid}/cgroup').read_text()
            matched=re.search(r'(?:docker[-/])([0-9a-f]{64})(?:\.scope|/|$)',cgroups,re.M)
            title=Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')[0].decode(errors='replace')
            workers.setdefault(di,[]).append({'pid':pid,'cid':matched[1] if matched else None,'title':title})
        elif cells[0].startswith('No running processes found in NPU '):
            empty.append(int(cells[0].split()[-1]))
        else:
            need(not re.match(r'\d|No running',cells[0]) and pending is None,line)
    need(set(dies)==set(range(16)) and pending is None and set(empty)=={i for i in range(8) if 2*i not in workers and 2*i+1 not in workers},'incomplete NPU inventory')
    return dies, workers

def deployments():
    rows={}
    for p in sorted(ROOT.glob('deploy-*/runtime/container.cid')):
        cid=p.read_text().strip()
        r=inspect(cid)
        cfg=read(p.parents[1]/'plan.json')
        need(r['Config']['Labels']['owner']=='yuhao-vllm-repro' and r['Config']['Labels']['run_id']==cfg['name'],'owned identity drift')
        if r['State']['Running']:
            rows[cid]=(cfg,r)
    return rows

def original_signature():
    r=orig()
    g=service(18561,'colocated-a')['metrics']
    need(g['num_requests_running']==g['num_requests_waiting']==0,('original busy',g))
    return {'cid':ORIG,'started':r['State']['StartedAt'],'pid':r['State']['Pid'],'metrics':g}

def snapshot(out, target=(), needing_ports=(), check_idle=True, expected_original=None):
    vol=volume()
    dockerroot=Path(run('docker','info','-f','{{.DockerRootDir}}'))
    text=run('npu-smi','info')
    clock=now()
    ids=run('docker','ps','-q','--no-trunc').splitlines()
    ram=Path('/proc/meminfo').read_text()
    df=run('df','-h',VOL,'/',dockerroot)
    r=orig()
    active=deployments()
    rec={'utc':clock,'mount':vol,'df':df,'npu_smi':text,'meminfo':ram,'free':run('free','-h'),
         'containers':run('docker','ps','--no-trunc','--format','{{.ID}} {{.Names}} {{.Status}}'),
         'all_container_inventory':run('docker','ps','-a','--no-trunc','--format','{{.ID}} {{.Names}} {{.Image}} {{.Status}}'),
         'running_container_stats':run('docker','stats','--no-stream','--no-trunc','--format','{{json .}}') if ids else '',
         'host_loadavg':Path('/proc/loadavg').read_text().strip(),
         'original':summary(r),'experiment':{cid:summary(row) for cid,(_,row) in active.items()}}
    append(out,rec)
    need(shutil.disk_usage(VOL).free>100*GIB and shutil.disk_usage(dockerroot).free>10*GIB,'disk reserve')
    mem=int(re.search(r'MemAvailable:\s+(\d+)',ram)[1])*1024
    need(mem>(400 if target else 96)*GIB,('RAM reserve GiB',mem/GIB))
    need(set(ids)==set(active)|({ORIG} if r['State']['Running'] else set()),('foreign container',ids))
    dies,workers=topology(text)
    expected={}
    if r['State']['Running']:
        expected.update(dict.fromkeys(range(8,16),ORIG))
    if expected_original is not None:
        need(r['State']['Running']==expected_original,('original run state',r['State']))
    for cid,(cfg,row) in active.items():
        need(not row['State']['OOMKilled'] and row['RestartCount']==0,'owned instance state changed')
        expected.update(dict.fromkeys(cfg['dies'],cid))
    for i,procs in workers.items():
        need(i in expected and all(p['cid']==expected[i] for p in procs),('unexpected worker',i,procs))
    for di in target:
        need(di not in expected and di not in workers and dies[di]['aicore']==0 and dies[di]['hbm_mib']<=4096,('occupied target',di,dies[di],workers.get(di)))
    if check_idle:
        for di,cid in expected.items():
            assigned=list(range(8,16)) if cid==ORIG else active[cid][0]['dies']
            rank=assigned.index(di)
            need(len(workers.get(di,[]))==1 and workers[di][0]['title']==f'VLLM::Worker_TP{rank}_EP{rank}',('mapping mismatch',di,workers.get(di)))
        samples={}
        if r['State']['Running']:
            samples['original']=idle(18561,'colocated-a')
            if (ROOT/'original-start.json').exists() and not (ROOT/'parked-by-run.json').exists():
                need(original_signature()==read(ROOT/'original-start.json'),'original PID/start or counters changed since initial capture')
        for cid,(cfg,_) in active.items():
            samples[cid]=idle(cfg['port'],cfg['name'])
        append(out,{'utc':now(),'idle_samples':samples,'rank_workers':workers,'target':list(target)})
    for port in needing_ports:
        need(not run('ss','-Hlnt','sport','=',f':{port}'),('port in use',port))
    return dies,workers

def launch_gate(candidate):
    cfg=read(candidate/'plan.json')
    snapshot(candidate/'preflight.jsonl',cfg['dies'],(cfg['port'],cfg['control'],*cfg.get('kv_ports', [])),
             expected_original=cfg['original_running'])
