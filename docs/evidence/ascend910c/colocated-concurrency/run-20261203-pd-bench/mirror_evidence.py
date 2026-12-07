"""Pull only this experiment's durable outputs, excluding private runtime caches."""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent
REMOTE='/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/runs_yh/run-20261203-pd-bench'
EXCLUDES=('/*.py','.DS_Store','__pycache__','*.tmp','/mirror.log','/SHA256SUMS','/RESULT.md','/comparison.csv',
          '/formal-rounds.csv','/deploy-*/runtime/cache/','/deploy-*/runtime/workspace/',
          '/deploy-*/deployment/.git/','/deploy-*/telemetry/')
TRANSPORT=['rsync','-rt','--timeout=180','-e','ssh -o BatchMode=yes -o ConnectTimeout=10 -o LogLevel=ERROR']
KEEP_LOCAL=('mirror_evidence.py','client-protocol-tests.txt','PROTOCOL.md')


def sync():
    opts=[]
    for pattern in (*EXCLUDES,*('/'+n for n in KEEP_LOCAL)):
        opts.extend(['--exclude',pattern])
    subprocess.run(TRANSPORT+opts+['910c:'+REMOTE+'/',str(ROOT)+'/'],check=True)
    result=subprocess.check_output([sys.executable,'-B',str(ROOT/'report_campaign.py')],text=True)
    return int(result.strip())


def seal():
    lines=[]
    for path in sorted(ROOT.rglob('*')):
        if not path.is_file() or path.name in ('SHA256SUMS','.DS_Store','mirror.log') or '__pycache__' in path.parts:continue
        digest=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
        lines.append(digest.hexdigest()+'  '+str(path.relative_to(ROOT)))
    temp=ROOT/'SHA256SUMS.tmp'
    temp.write_text('\n'.join(lines)+'\n')
    temp.replace(ROOT/'SHA256SUMS')


def main():
    os.umask(0o077)
    if '--loop' not in sys.argv:
        n=sync()
        if '--seal' in sys.argv:seal()
        print('validated_points',n)
        return
    while True:
        try:
            n=sync()
            if (ROOT/'original-restored/complete.json').is_file() and (ROOT/'REMOTE-SHA256SUMS').is_file():
                # The recovery marker is written last, after the machine snapshot.
                sync()
                seal()
                return
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
            print(time.strftime('%FT%T'),repr(exc),flush=True)
        time.sleep(60)


if __name__=='__main__':main()
