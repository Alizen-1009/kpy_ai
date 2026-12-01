"""One-shot 910c A driver, after pilot inspection. Do not run again in an existing directory."""
from capture_state import state
import hashlib, json, os, pathlib, shutil, subprocess, sys

R=pathlib.Path('/root/syf/data_yf/colocated-load-20261201-0xYLK5')
NEW=R/'formal-driver-01'
EXPECTED={'colocated_load.py':'dd6d491277ef790e1fac85702111a35722b021cfe9f421717215ec724623de62','run_colocated_stage.sh':'06d0f8c3f21cdc4f06365778a953a254e79618d0d5fc098f12c434cb69389f5c','manifest.json':'980139226397d523118a0dbb4f27bb408f95ecebd7065f10f8eaea117af041fc'}

def save(name,data):
    with (NEW/name).open('x') as f: json.dump(data,f,indent=2); f.write('\n')
def main():
    os.umask(0o077)
    assert R.resolve()==R and subprocess.check_output(['findmnt','-n','-o','UUID','-T',R],text=True).strip()=='3200034b-d91e-41a7-955c-a8382e4dd1b8'
    assert all(hashlib.sha256((R/n).read_bytes()).hexdigest()==h for n,h in EXPECTED.items())
    # Parent-started pilot must have exited. A partial/error is never a capacity pass.
    lines=(R/'A-pilot-01/status.txt').read_text().splitlines(); assert 'EXIT ' in lines[-1]
    s=state(); assert s['state']['Running'] and not s['state']['OOMKilled'] and s['restart_count']==0
    assert s['http']['/health']['status']==200 and [x['id'] for x in json.loads(s['http']['/v1/models']['body'])['data']]==['colocated-a']
    obs=s['http']['/metrics']['body'].splitlines()
    for k in ('vllm:num_requests_running{','vllm:num_requests_waiting{'):
        values=[float(l.split()[-1]) for l in obs if l.startswith(k)]; assert values==[0.], (k,values)
    NEW.mkdir(); save('ready.json',s)
    for n in ('colocated_load.py','manifest.json','prompts.jsonl.gz'): (NEW/n).symlink_to(R/n)
    original=(R/'run_colocated_stage.sh').read_text(); a='flags=(--mode measure --seconds 60)'; b='flags=(--mode measure --seconds 60 --round-timeout 3600 --request-timeout 1200 --drain-timeout 1200)'
    assert original.count(a)==1
    modified=original.replace(a,b); (NEW/'run_colocated_stage.sh').write_text(modified)
    save('driver-config.json',{'original':EXPECTED,'changed_from':a,'changed_to':b,'new_stage_sha256':hashlib.sha256(modified.encode()).hexdigest(),'engine_config':'unchanged; max_num_seqs=32, FULL_DECODE_ONLY([1]), spec0/prefix0, bat8192','reason':'Scheduler limits 32 running. At C256 eight waves are outstanding. Bound queue-inclusive request, full round and drain time explicitly; no oracle changes.'})
    rc=subprocess.call(['bash','run_colocated_stage.sh','A','measure','A-measure-01'],cwd=NEW)
    save('end.json',state()); save('exit.json',{'exit_code':rc}); return rc
if __name__=='__main__': sys.exit(main())
