"""Preflight, protected 16-die container, native HCCL run and cleanup."""
import json
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent
A=ROOT.with_name(ROOT.name.replace('-b-interconnect','-a-patched'))
sys.path.insert(0,str(A))
import site_guard as g

def output(argv):
    p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=60)
    return {'argv':argv,'exit':p.returncode,'stdout':p.stdout}

def topo(out):
    commands=[['npu-smi','info','-t','topo'],['npu-smi','info'],['lscpu'],['lscpu','-e'],
              ['numactl','--hardware'],['lspci','-Dtv'],['lspci','-Dnn']]
    for argv in commands:
        try: result=output(argv)
        except OSError as e: result={'argv':argv,'error':str(e)}
        g.append(out/'topology.jsonl',result)
        if argv==['npu-smi','info','-t','topo']:
            g.save(out/'npu-topo.txt',result.get('stdout',result.get('error','')))
            g.save(out/'npu-topo-status.json',{'argv':argv,'exit':result.get('exit'),
                   'has_matrix_output':result.get('exit')==0 and len(result.get('stdout','').splitlines())>=8})
    text=g.run('npu-smi','info')
    devices,_=g.topology(text)
    numa={}
    for di,v in devices.items():
        d=Path('/sys/bus/pci/devices')/v['bus'].lower()
        numa[di]=dict(v,sysfs=str(d.resolve()),**{k:(d/k).read_text().strip() for k in ('numa_node','local_cpulist')})
    g.save(out/'pci-numa.json',numa)
    g.need(set(numa)==set(range(16)) and all(x['card']==di//2 and x['chip']==di%2 for di,x in numa.items()),'physical die/card mapping differs')

def main():
    os.umask(0o077)
    g.volume(ROOT)
    g.need((A/'A-measurement-complete.json').exists(),'A has not settled')
    tag=sys.argv[1]
    g.need(re.fullmatch(r'trial[0-9]+',tag),tag)
    trial=ROOT/tag
    trial.mkdir()
    g.snapshot(trial/'preflight.jsonl',range(16),expected_original=False)
    topo(trial)
    image=json.loads(g.run('docker','image','inspect',g.IMG))[0]
    g.need(g.read(A/'deploy-s0-single/image.json')['Id']==image['Id']==g.IMG and image['Architecture']=='arm64','image identity')
    environment=dict(v.split('=',1) for v in image['Config']['Env'])
    g.save(trial/'image.json',dict(image=g.IMG,architecture=image['Architecture'],repo_digests=image['RepoDigests'],
           entrypoint=image['Config']['Entrypoint'],image_cmd=image['Config']['Cmd'],
           toolkit_environment={k:environment.get(k) for k in ('PATH','LD_LIBRARY_PATH','ASCEND_TOOLKIT_HOME','ASCEND_HOME_PATH','ASCEND_OPP_PATH')}))
    plan=trial/'work'
    plan.mkdir()
    inputs=trial/'inputs'
    inputs.mkdir()
    sources={}
    for name in ('link_bench.cpp','hbm.py','run_micro.sh'):
        target=inputs/name
        shutil.copyfile(ROOT/name,target)
        target.chmod(0o444)
        sources[name]=g.sha(target)
    protocol={'image':g.IMG,'sources':sources,'warmups':3,'samples':21,'cpu_limit':64,
              'memory_limit_gib':96,'hccl_exec_timeout_s':120,'hccl_connect_timeout_s':120,'hccl_if_ip':'127.0.0.1'}
    protocol_id=hashlib.sha256(json.dumps(protocol,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    g.save(trial/'protocol.json',{'id':protocol_id,**protocol})
    cfg=['docker','create','--network','host','--ipc','private','--security-opt','no-new-privileges','--workdir','/work',
         '--memory','96g','--pids-limit','2048','--cpus','64','--shm-size','4g','--label','owner=yuhao-vllm-repro',
         '--label','run_id=b-031025-'+tag,'--env','XDG_CACHE_HOME=/work/cache','--env','NUMBA_CACHE_DIR=/work/numba',
         '--env','TRITON_CACHE_DIR=/work/triton','--env','PYTHONDONTWRITEBYTECODE=1',
         '--env','HCCL_EXEC_TIMEOUT=120','--env','HCCL_CONNECT_TIMEOUT=120','--env','HCCL_IF_IP=127.0.0.1']
    devs=[f'/dev/davinci{i}' for i in range(16)]+['/dev/davinci_manager','/dev/devmm_svm','/dev/hisi_hdc']
    for dev in devs: cfg+=['--device',f'{dev}:{dev}']
    mounts=[(str(plan),'/work',True),('/usr/local/Ascend/driver','/usr/local/Ascend/driver',False)]
    for file in sources:
        mounts.append((str(inputs/file),'/opt/'+file,False))
    for src,dst,rw in mounts:
        cfg+=['--mount',f'type=bind,src={src},dst={dst}'+('' if rw else ',readonly')]
    cfg+=[g.IMG,'bash','/opt/run_micro.sh']
    g.save(trial/'create-argv.json',cfg)
    cid=g.run(*cfg)
    g.save(trial/'container.cid',cid)
    r=g.inspect(cid)
    h=r['HostConfig']
    g.need(r['Config']['Labels']['run_id']=='b-031025-'+tag and r['Config']['Entrypoint']==image['Config']['Entrypoint']
           and r['Config']['WorkingDir']=='/work' and not h['Privileged'] and h['IpcMode']=='private'
           and 'no-new-privileges' in h['SecurityOpt'] and not h['CapAdd'] and not h['DeviceCgroupRules']
           and not h['DeviceRequests'] and {d['PathOnHost'] for d in h['Devices']}==set(devs)
           and {(m['Source'],m['Destination'],m['RW']) for m in r['Mounts']}==set(mounts),'unexpected container settings')
    g.save(trial/'inspect.json',g.summary(r))
    g.snapshot(trial/'preflight.jsonl',range(16),expected_original=False)
    g.run('docker','start',cid)
    try:
        while True:
            r=g.inspect(cid)
            if not r['State']['Running']: break
            g.volume(ROOT)
            text=g.run('npu-smi','info')
            _,owners=g.topology(text)
            avail=int(re.search(r'MemAvailable:\s+(\d+)',Path('/proc/meminfo').read_text())[1])
            g.append(trial/'host.jsonl',{'utc':g.now(),'npu':text,'available_kib':avail,'containers':g.run('docker','ps','-q','--no-trunc')})
            g.need(g.run('docker','ps','-q','--no-trunc')==cid and avail>96*1024**2
                   and all(p['cid']==cid for procs in owners.values() for p in procs),'B load or owner drift')
            time.sleep(10)
    finally:
        r=g.inspect(cid)
        if r['State']['Running']: g.run('docker','stop','-t','20',cid)
        with (trial/'container.log').open('x') as f: subprocess.run(['docker','logs','--timestamps',cid],stdout=f,stderr=subprocess.STDOUT)
        r=g.inspect(cid)
        g.save(trial/'exit.json',g.summary(r))
        g.snapshot(trial/'postflight.jsonl',expected_original=False)
        from drain_devices import wait
        wait(cid,range(16),trial/'release',owned_micro=trial/'container.cid')
    g.need(r['State']['ExitCode']==0 and not r['State']['OOMKilled'],('inspect exit',r['State']))
    g.save(trial/'complete.json',{'utc':g.now(),'cid':cid})
if __name__=='__main__': main()
