"""Compact read-only state for the operator. Run on the remote host from this run."""
import csv,json,re,subprocess
from pathlib import Path
from datetime import datetime,timezone
root=Path(__file__).resolve().parent
b=root.with_name(root.name.replace('-a-patched','-b-interconnect'))
c=root.with_name(root.name.replace('-a-patched','-c-pd'))
def cmd(*args):return subprocess.run(args,capture_output=True,text=True,timeout=12).stdout.strip()
def tail_record(path):
    if not path.is_file():return None
    with path.open('rb') as src:
        src.seek(0,2)
        size=src.tell()
        src.seek(max(0,size-8192))
        lines=src.read().split(b'\n')[:-1]
        return lines[-1].decode() if lines else None
def status():
    counts={}
    for p in sorted(root.glob('*/C*/valid.json')):
        s=json.loads((p.parent/'summary.json').read_text())
        counts[str(p.parent.relative_to(root))]=round(s['median']['steady_tok_s'],2)
    for p in sorted(c.glob('*/*x256/C*/valid.json')):
        counts[str(p.parent.relative_to(c))]=round(json.loads(p.read_text())['target_tok_s'],2)
    flags=[]
    for d,patterns in ((root,('single-*/complete.json','dual-*/complete.json','*original-restor*/complete.json',
                              'deploy-*/ready.json')), (b,('trial*/complete.json','trial*/exit.json',
                                                          'deploy-*/ready.json','deploy-*/request-cache/bytes.json')),
                       (c,('deploy-*/ready.json','*/accept/pass.json','*/accept/*/pass.json',
                           '*/*x256/oracle/*/pass.json','*/*x256/complete.json','*/complete.json'))):
        for pattern in patterns:
            flags.extend(str(p.relative_to(root.parent)) for p in d.glob(pattern) if p.is_file())
    for x in (root/'parked-by-run.json',root/'A-measurement-complete.json',b/'B-measurement-complete.json',c/'whole-block-complete.json',c/'layerwise-complete.json',c/'C-measurement-complete.json'):
        if x.exists():flags.append(x.name)
    for p in [b/'B-cache-complete.json',*root.glob('pd-window*/parked.json'),*root.glob('pd-window*/stage-error.txt')]:
        if p.is_file():flags.append(str(p.relative_to(root.parent)))
    partial={}
    summaries=[root/'dual-spec0/C256/summary.json',*c.glob('*/*x256/C256/summary.json')]
    for path in summaries:
        if not path.is_file() or (path.parent/'valid.json').is_file():continue
        try:
            snapshot=json.loads(path.read_text())
        except (OSError,ValueError):
            continue
        key=str(path.parent.relative_to(root.parent))
        rounds=[dict(repeat=r['repeat'],target_tok_s=r['steady']['tok_s']) for r in snapshot.get('repeats',[]) if r.get('steady')]
        partial[key]=rounds
        if rounds:flags.append(f"{key}/finished-round-{rounds[-1]['repeat']}")
    b_progress={}
    for trial in sorted(b.glob('trial*')):
        if not trial.is_dir():continue
        progress={}
        if (trial/'pci-numa.json').is_file():flags.append(f'{b.name}/{trial.name}/pci-numa.json')
        hbm=tail_record(trial/'work/hbm.jsonl')
        if hbm:
            sample=json.loads(hbm)
            progress['latest_hbm']={k:sample[k] for k in ('die','logical_device','op','input_bytes','repeat')}
            if sample['logical_device']==15 and sample['op']=='sum' and sample['input_bytes']==1<<30 and sample['repeat']==21:
                flags.append(f'{b.name}/{trial.name}/hbm-configurations-finished')
        for family in ('intra','same','cross','extra04','extra06'):
            last=tail_record(trial/'work'/(family+'.csv'))
            if not last or last.startswith('family,'):continue
            values=next(csv.reader([last]))
            progress[family]={'pairs':values[1],'direction':values[3],'layout':values[4],'bytes_per_direction':values[5],'repeat':values[9]}
            count=1 if family.startswith('extra') else 8
            if (values[2:6]==[str(count),'2','stride8',str(256<<20)] and values[9]=='21'
                    and '-'.join(values[13:15])==values[1].split('+')[-1]):
                flags.append(f'{b.name}/{trial.name}/{family}-matrix-finished')
        b_progress[trial.name]=progress
    failures={}
    current=[root/'single-spec0.driver.log',b/'stage-driver-error.txt',c/'stage-driver-error.txt']
    if (b/'bytes02-driver.pid').is_file():
        retries=sorted(b.glob('bytes*-driver.log'))
        windows=sorted(root.glob('pd-window[0-9][0-9]'))
        current=retries[-1:]+[p/'stage-error.txt' for p in windows[-1:]]
    elif (root/'resume-a02/driver.pid').is_file():
        current.extend(root/p for p in ('resume-a02/failed.txt','resume-a02/driver.log','resume-a02/post-a.log'))
    else:
        current.extend(root/p for p in ('drive-error.txt','drive-a-with-long.log','after-a-driver.log','after-a-all.log'))
    for p in current:
        if p.is_file():
            tail=p.read_text(errors='replace')[-1600:]
            if any(k in tail for k in ('Traceback','RuntimeError:','CalledProcessError:')):failures[str(p.relative_to(p.parents[2]) if p.parent.name=='resume-a02' else p.name)]=tail[-800:]
    print(json.dumps({'flags':sorted(flags),'valid':counts,'partial_rounds':partial,'failures':failures,'b_progress':b_progress,'running':cmd('docker','ps','--format','{{.ID}} {{.Names}} {{.Status}}'),
                      'utc':datetime.now(timezone.utc).isoformat()}))
if __name__=='__main__':status()
