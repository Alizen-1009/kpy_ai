"""Pull immutable per-level data after its EXIT record, without submitting any load.
Use on the operator host: python3 sync_stage.py pilot|measure [--wait].
"""
import argparse, datetime, json, os, pathlib, re, subprocess, sys, time
from collect_rounds import main as aggregate
R=pathlib.Path(__file__).resolve().parent; BASE='/root/syf/data_yf/colocated-load-20261201-0xYLK5'; CID='ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3'

def ssh(body,**kw):
    for n in range(8):
        sink=kw.get('stdout')
        if hasattr(sink,'seek') and n: sink.seek(0);sink.truncate()
        try: return subprocess.run(['ssh','-q','-o','ConnectTimeout=15','-o','ServerAliveInterval=15','-o','ServerAliveCountMax=4','-o','BatchMode=yes','910c',body],check=True,**kw)
        except subprocess.CalledProcessError as ex:
            if ex.returncode!=255 or n==7: raise
            time.sleep(min(30,2**n))
def comp(outfile, cmd):
    tmp=outfile.with_suffix('.partial')
    if outfile.exists(): return
    with tmp.open('wb') as f: ssh('set -o pipefail; '+cmd+' | gzip -c',stdout=f)
    subprocess.run(['gzip','-t',str(tmp)],check=True); tmp.rename(outfile)
def pull(path,dest):
    for n in range(8):
        try: return subprocess.run(['rsync','-az','-e','ssh -q -o BatchMode=yes -o ConnectTimeout=15','--timeout=120','910c:'+path,str(dest)],check=True)
        except subprocess.CalledProcessError:
            if n==7: raise
            time.sleep(min(30,2**n))

def main():
    ap=argparse.ArgumentParser();ap.add_argument('mode',choices=['pilot','measure']);ap.add_argument('--wait',action='store_true');ap.add_argument('--through',type=int);args=ap.parse_args();stage='A-'+args.mode+'-01';remote=BASE+('/formal-driver-01/' if args.mode=='measure' else '/')+stage;dst=R/stage;dst.mkdir(exist_ok=True);deadline=time.monotonic()+24*3600; completed=set(); deadline_wait=75
    while True:
        status=ssh('test ! -f '+remote+'/status.txt || python3 -c "from pathlib import Path; print(Path(\''+remote+'/status.txt\').read_text(),end=\'\')"',text=True,stdout=subprocess.PIPE).stdout
        last=False;starts={}
        for l in status.splitlines():
            m=re.fullmatch(r'(\S+) START (?:pilot|measure) C=(\d+)',l)
            if m:starts[int(m[2])]=m[1];continue
            m=re.fullmatch(r'(\S+) EXIT (\d+) C=(\d+)',l)
            if not m: continue
            end,rc,c=m[1],int(m[2]),int(m[3]);last=rc!=0 or c==(128 if args.mode=='pilot' else 256)
            if c in completed: continue
            out=dst/('C'+str(c)+'-engine.log.gz')
            if not out.is_file() or not (dst/f'C{c}/summary.json').is_file() or not (dst/f'C{c}.log').is_file():
                pull(remote+'/C'+str(c),dst);pull(remote+'/C'+str(c)+'.log',dst)
            comp(out,f'docker logs --timestamps --since {starts[c]} --until {end} {CID} 2>&1');aggregate()
            print(datetime.datetime.now(datetime.timezone.utc).isoformat(),stage,'C',c,'EXIT',rc,flush=True);completed.add(c)
        if status:(dst/'status.txt').write_text(status)
        if last:
            pull(remote+'/models-0.json',dst);comp(dst/'host-samples.log.gz','python3 -c "import sys,shutil;shutil.copyfileobj(open(\''+remote+'/host-samples.log\',\'rb\'),sys.stdout.buffer)"')
            # Driver writes end.json once stage's sampling trap has returned.
            if args.mode=='measure':
                if args.wait:
                    ssh('timeout 40 bash -c "until test -f '+BASE+'/formal-driver-01/exit.json; do sleep 1; done"')
                for n in ('ready.json','driver-config.json','run_colocated_stage.sh','end.json','exit.json'):pull(BASE+'/formal-driver-01/'+n,R)
            else:
                if not (dst/'observed-after.json').exists():
                    (dst/'observed-after.json').write_bytes(ssh('python3 -B '+BASE+'/sweep-A-tools-01/capture_state.py',stdout=subprocess.PIPE).stdout)
            return
        if args.through in completed or not args.wait:return
        if time.monotonic()>deadline:raise TimeoutError('24h collection bound exceeded')
        time.sleep(deadline_wait)
if __name__=='__main__':main()
