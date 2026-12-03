"""Operator host only, read-only SSH + bounded evidence recovery. No generation or container actions.
Use --wait to follow runs for up to 11h; --once to refresh without waiting. Safe after completion.
"""
import argparse, datetime as dt, gzip, hashlib, json, os, pathlib, shlex, shutil, subprocess, sys, tempfile, time
from report import report
P=pathlib.Path(__file__).resolve().parent; D=P.parent/'deployment-B'; DEP='/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/runs_yh/colocated-b-20261201/evidence'; SW='/root/syf/data_yf/colocated-load-20261201-0xYLK5/dual-driver-01'; SSH=['ssh','-q','-o','BatchMode=yes','-o','ConnectTimeout=12','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3']; SKIP={'colocated_load.py','prompts.jsonl.gz','manifest.json'}
def stamp():return dt.datetime.now(dt.timezone.utc).isoformat()
def snapshot(remote,local):
    local.mkdir(exist_ok=True);args=['rsync','-rtz','--timeout=120','--exclude=__pycache__','--exclude=*.tmp',*sum((['--exclude=/' + n] for n in SKIP),[]),'-e',shlex.join(SSH),'910c:'+remote+'/',str(local)+'/'];subprocess.run(args,check=True,timeout=360)
def checksum(p):
    h=hashlib.sha256();
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def check_remote(staging):
    # No assets or runtime trees: both directories contain only this run's observations.
    code='import hashlib,json,pathlib,sys;root=pathlib.Path(sys.argv[1]);print(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts and not p.name.endswith(".tmp") and p.name not in '+repr(SKIP)+'}))'; hashes={}
    for r,k in [(DEP,'deployment'),(SW,'sweep')]:
        d=json.loads(subprocess.check_output([*SSH,'910c','python3 -c '+shlex.quote(code)+' '+r],timeout=180));
        for n,h in d.items():
            p=staging/k/n
            if not p.is_file() or checksum(p)!=h: raise ValueError('remote checksum mismatch: '+str(p))
        hashes[k]=d
    (P/'remote-sha256.json').write_text(json.dumps(hashes,indent=2)+'\n')
def publish(src,dst):
    for item in sorted(src.rglob('*')):
        if not item.is_file() or item.is_symlink() or '__pycache__' in item.parts:continue
        rel=item.relative_to(src);out=dst/rel; zipit=item.name in ('metrics.jsonl','watch.jsonl','host-samples.log','requests.jsonl') or item.suffix=='.log' and item.stat().st_size>1024*1024
        if zipit:out=out.with_name(out.name+'.gz');
        if out.exists() and (out.stat().st_mtime_ns==item.stat().st_mtime_ns and (zipit or out.stat().st_size==item.stat().st_size) or not zipit and checksum(out)==checksum(item)):continue
        out.parent.mkdir(exist_ok=True,parents=True);tmp=out.with_name(out.name+'.collecting')
        if zipit:
            with item.open('rb') as f,tmp.open('wb') as g,gzip.GzipFile(fileobj=g,mode='wb',filename='',mtime=0,compresslevel=6) as z:shutil.copyfileobj(f,z)
            os.utime(tmp,ns=(item.stat().st_atime_ns,item.stat().st_mtime_ns))
        else:shutil.copy2(item,tmp)
        os.replace(tmp,out)
def main():
    o=argparse.ArgumentParser();g=o.add_mutually_exclusive_group(required=True);g.add_argument('--once',action='store_true');g.add_argument('--wait',action='store_true');a=o.parse_args();deadline=time.monotonic()+11*3600
    with tempfile.TemporaryDirectory(prefix='910c-colocated-B-') as tmp:
        t=pathlib.Path(tmp)
        while True:
            try:
                snapshot(DEP,t/'deployment');snapshot(SW,t/'sweep');final=(t/'deployment/exit.json').exists()
                if final:check_remote(t)
                publish(t/'deployment',D);publish(t/'sweep',P);report(final);print(stamp(),'verified exit and recovered' if final else 'in progress; snapshot recovered',flush=True)
                if final or a.once:return
            except Exception as exc:
                print(stamp(),repr(exc),file=sys.stderr,flush=True)
                if a.once:raise
            if time.monotonic()>deadline:raise TimeoutError('11h local recovery deadline; use --once to recover remote originals')
            time.sleep(75)
if __name__=='__main__':main()
