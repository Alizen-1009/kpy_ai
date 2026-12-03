"""Remote watchdog covering creation through final drain. Only exact re-inspected B may be stopped."""
from guard import *
import gzip, signal, sys, time, traceback

def logz(path,cid,since=None):
    args=['docker','logs','--timestamps']+(['--since',since] if since else [])+[cid];s=run(*args,timeout=90);s=re.sub(r'\b(?:hf_[a-zA-Z\d]{18,}|sk-[a-zA-Z\d_-]{20,})\b','[redacted]',s)
    with gzip.open(path,'wt',compresslevel=6) as f:f.write(s+'\n')
def stop_owned():
    p=R/'runtime/container.cid'
    if not p.exists():return None
    cid=p.read_text().strip();d=ins(cid,'B');before=d['State'];
    if before['Running']:run('docker','stop','-t','10',cid,timeout=45)
    after=ins(cid,'B')['State'];need(not after['Running'],'B still running');return dict(utc=now(),cid=cid,owner=d['Config']['Labels'],before=before,after=after)
def main():
    os.umask(0o077);need(E.resolve()==Path(__file__).resolve().parent and not (E/'watch.jsonl').exists() and not (R/'runtime').exists() and not S.exists(),'not a fresh run');t0=now();child=None;outcome={'start':t0,'complete':False};deadline=time.monotonic()+9*3600
    def abort(sig,_):raise RuntimeError('supervisor signal '+str(sig))
    for sig in [signal.SIGTERM,signal.SIGINT]:signal.signal(sig,abort)
    try:
        write(E/'preflight-npu.txt',run('npu-smi','info')+'\n');before((E/'preflight-npu.txt').read_text());write(E/'capacity-policy.json',dict(floor='ceil(live A max_usage_in_bytes/GiB) + 96GiB',guard_floor_gib=96,cgroup_oom_protection='on for both, failcnt must stay zero',historical_A_rss_gib=275.08,historical_A_host_delta_gib=290.8,historical_A_sweep_peak_cgroup_gib=586.20,guard='6s + sample time; abort on A health/PID/restart/failcnt drift, low available, B cgroup failure, lost data volume or deadline'))
        with (E/'experiment.log').open('x') as log:
            child=subprocess.Popen([sys.executable,'-Bu',E/'experiment.py'],stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            while child.poll() is None:
                h=host();a=state(CID,'A');row=dict(utc=now(),host_kib=h,A=a,numa_kib={p.parent.name:{k:int(v) for k,v in re.findall(r'(MemFree|MemUsed|Mlocked):\s+(\d+)',p.read_text())} for p in Path('/sys/devices/system/node').glob('node*/meminfo')});cp=R/'runtime/container.cid'
                if cp.exists() and cp.read_text().strip():
                    cid=cp.read_text().strip();bs=ins(cid,'B')['State'];row['B_status']=bs['Status'];
                    if bs['Running']:row['B']=state(cid,'B')
                    else:need(bs['Status']=='created',('B exited',bs))
                append(E/'watch.jsonl',row);need(h['MemAvailable']>=96*1024**2,'MemAvailable <96GiB');need(R.stat().st_dev==Path('/dev/disk/by-uuid/'+UUID).stat().st_rdev,'volume lost');http(18561,'/health',timeout=8);need(time.monotonic()<deadline,'whole-run deadline');time.sleep(6)
            outcome['experiment_exit']=child.returncode;need(child.returncode==0,('experiment failed; see experiment.log',child.returncode));outcome['complete']=True
    except BaseException as exc:outcome.update(error=repr(exc),trace=traceback.format_exc())
    finally:
        if child is not None and child.poll() is None:
            try:os.killpg(child.pid,signal.SIGTERM);child.wait(timeout=2)
            except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=2)
            except ProcessLookupError:pass
        # All normal rounds drain in the client. A safety abort stops only B immediately.
        try:outcome['stop']=stop_owned()
        except BaseException as exc:outcome['cleanup_error']=repr(exc)
        actions={'A_status':lambda:state(CID,'A'),'A_endpoint':lambda:endpoint('A'),'listener_18562':lambda:run('ss','-H','-lnt','sport','=',':18562'),'listener_28562':lambda:run('ss','-H','-lnt','sport','=',':28562')}
        for k,fn in actions.items():
            try:outcome[k]=fn()
            except Exception as exc:outcome[k]={'error':repr(exc)}
        try:
            for _ in range(12):
                raw=run('npu-smi','info');write(E/'final-npu.txt',raw+'\n');
                try:outcome['final_devices']=devices(raw);break
                except Exception:
                    if _==11:raise
                    time.sleep(5)
        except Exception as exc:outcome['final_devices_error']=repr(exc)
        for rep,cid in [('A',CID),('B',(R/'runtime/container.cid').read_text().strip() if (R/'runtime/container.cid').exists() else None)]:
            if cid:
                try:ins(cid,rep);logz(E/(rep+'-engine.log.gz'),cid,t0 if rep=='A' else None)
                except Exception as exc:outcome[rep+'_log_error']=repr(exc)
        outcome['end']=now();write(E/'exit.tmp',outcome);(E/'exit.tmp').replace(E/'exit.json')
    return 0 if outcome['complete'] and not outcome.get('cleanup_error') else 1
if __name__=='__main__':sys.exit(main())
