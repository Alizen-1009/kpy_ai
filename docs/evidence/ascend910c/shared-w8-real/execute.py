import subprocess as s,json,os,time,re,urllib.request,traceback
from pathlib import Path
P=Path(__file__).resolve().parent; os.umask(0o077)
CID='7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db'
IMAGE='sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef'
RUN=P.name
OLD='/root/syf/data_yf/yuhao_deepinfer_910c_yh'
HF='/root/yuhao/DeepSeek-V4.1-Flash-1017-HF'
ARCH='/root/syf/data_yf/DeepSeek-V4.1-Flash-1017-original_yf'
pc=None; stopped=False; summary={}
def cmd(a): return s.check_output(a,text=True,stderr=s.STDOUT)
def inspect(c): return json.loads(cmd(['docker','inspect',c]))[0]
def api(path,data=None):
 r=urllib.request.Request('http://127.0.0.1:18550'+path,data=json.dumps(data).encode() if data else None,headers={'Content-Type':'application/json'})
 return urllib.request.urlopen(r,timeout=120).read().decode()
def resources(tag,free=False):
 text=cmd(['npu-smi','info']); (P/(tag+'.npu.txt')).write_text(text)
 for n in range(4,8):
  assert re.search(r'\|\s*'+str(n)+r'\s+Ascend910',text)
  if free: assert 'No running processes found in NPU '+str(n) in text, 'occupied NPU '+str(n)
 return text
def cfg(x):
 # Docker may reorder Mounts; preserve semantically ordered lists such as Cmd.
 result={k:x[k] for k in ('Id','Image','Config','HostConfig','Mounts')}
 result['Mounts']=sorted(result['Mounts'],key=lambda m:m['Destination'])
 return result
try:
 original=inspect(CID); (P/'original.inspect.json').write_text(json.dumps(original,indent=2))
 assert original['Id']==CID and original['Image']==IMAGE and original['State']['Running']
 assert original['Config']['Labels']['owner']=='yuhao-vllm-repro'
 assert original['Config']['Labels']['run_id']=='dspark-fix-20261122T012300Z'
 (P/'original.logs.txt').write_text(cmd(['docker','logs',CID]))
 models=json.loads(api('/v1/models')); assert models['data'][0]['id']=='dspark-fix-20261122T012300Z'
 metrics=api('/metrics'); (P/'original.metrics.txt').write_text(metrics)
 for name in ('num_requests_running','num_requests_waiting'):
  values=re.findall(r'^vllm:'+name+r'(?:\{[^\n]*\})?\s+([\d.eE+-]+)',metrics,re.M)
  assert values and all(float(v)==0 for v in values),name
 resources('before')
 argv=['docker','create','--label','owner=yuhao-shared-w8-probe','--label','run_id='+RUN,'--network','none','--read-only','--security-opt','no-new-privileges','--shm-size','1g','--device','/dev/davinci8','--device','/dev/davinci_manager','--device','/dev/devmm_svm','--device','/dev/hisi_hdc','-v','/usr/local/Ascend/driver:/usr/local/Ascend/driver:ro','-v',str(P)+':/task:rw','-v',str(P/'DeepInfer')+':/src:ro','-v',OLD+':'+OLD+':ro','-v',HF+':'+HF+':ro','-v',ARCH+':'+ARCH+':ro','-e','PYTHONPATH=/src','-e','DEEPINFER_ACCELERATOR=ascend','-e','TORCH_DEVICE_BACKEND_AUTOLOAD=0','-e','ASCEND_RT_VISIBLE_DEVICES=0','-e','DEEPINFER_NATIVE_SHARED=w8a8','-e','DEEPINFER_SHARED_ORACLE=cpu-w8','-e','OMP_NUM_THREADS=1','-w','/task','-e','HOME=/task','-e','TMPDIR=/task/tmp','-e','ASCEND_WORK_PATH=/task','-e','ASCEND_CACHE_PATH=/task/cache','-e','PYTHONDONTWRITEBYTECODE=1','--entrypoint','/bin/bash',IMAGE,'-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh && python /task/preflight.py > /task/versions.txt && exec python /src/scripts/ascend910c/benchmark_w4a8_real_ffn.py --host-die 8 --snapshot /root/syf/data_yf/yuhao_deepinfer_910c_yh/reports_yh/stage5_full_8_15_20261119T202949060872566_yh/rank0_replay_tensors_yh.pt --root /root/yuhao/DeepSeek-V4.1-Flash-1017-HF --audited-headers /src/doc/evidence/ascend910c/official_checkpoint_headers_yh.json --report /task/npu.json']
 (P/'tmp').mkdir(); (P/'cache').mkdir(); (P/'launcher-argv.json').write_text(json.dumps(argv,indent=2))
 pc=cmd(argv).strip(); assert re.fullmatch('[a-f0-9]{64}',pc); (P/'probe.cid').write_text(pc)
 stopped=True; cmd(['docker','stop','-t','60',CID])
 time.sleep(10); resources('stopped',True)
 cmd(['docker','start',pc])
 try: result=s.run(['docker','wait',pc],capture_output=True,text=True,timeout=1800); summary['probe_exit']=result.stdout.strip()
 except s.TimeoutExpired: summary['probe_timeout']=True
except Exception as e:
 summary['error']=str(e); (P/'error.txt').write_text(traceback.format_exc())
finally:
 if pc:
  try:
   x=inspect(pc); assert x['Config']['Labels']['run_id']==RUN
   cmd(['docker','stop','-t','10',pc])
   with (P/'stdout.txt').open('w') as out,(P/'stderr.txt').open('w') as err: s.run(['docker','logs',pc],stdout=out,stderr=err)
   cmd(['docker','rm',pc])
  except Exception as e: summary['probe_cleanup_error']=str(e)
 if stopped:
  try:
   resources('released',True); assert cfg(inspect(CID))==cfg(original),'Original config changed'
   cmd(['docker','start',CID]); deadline=time.time()+1800
   while time.time()<deadline:
    try:
     api('/health'); m=json.loads(api('/v1/models')); assert m['data'][0]['id']==models['data'][0]['id']; break
    except Exception: time.sleep(15)
   else: raise RuntimeError('Restore health deadline exceeded')
   response=json.loads(api('/v1/completions',{'model':models['data'][0]['id'],'prompt':'Reply with OK.','max_tokens':8,'temperature':0}))
   assert response.get('choices'); summary['restored']=True; summary['completion']=response
   resources('restored')
  except Exception as e: summary['RESTORE_FAILED']=str(e)
 (P/'summary.json').write_text(json.dumps(summary,indent=2)); print(json.dumps(summary))
