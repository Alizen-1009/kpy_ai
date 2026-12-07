"""One-way copy of runtime evidence into this run; private compilation caches stay on the 910C volume."""
from pathlib import Path
import subprocess
import sys
import time
import json
import datetime

root=Path(__file__).resolve().parents[1]
assert root.name=='run-20261206-longctx-8k-128k'
src='910c:/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/runs_yh/'+root.name+'/'
skip=['/corpus/','/*.py','/scripts/','/source-*.json','/original-calibration/','/patches/','*/runtime/workspace/','*/runtime/cache/','*/runtime/home/','__pycache__/','*.upload-tmp','*.partial','/RESULT.md','/summary.csv']
cmd=['rsync','-rt','-e','ssh -o BatchMode=yes -o ConnectTimeout=12 -o LogLevel=ERROR',*[f'--exclude={x}' for x in skip],src,str(root)+'/']
once='--once' in sys.argv
while True:
    try:
        subprocess.run(cmd,check=True,timeout=600)
        subprocess.run([sys.executable,'-B',str(root/'audit_longctx.py')],check=True,timeout=600)
        subprocess.run([sys.executable,'-B',str(root/'report_longctx.py')],check=True,timeout=180)
    except (subprocess.SubprocessError,OSError) as exc:
        if once:raise
        print(datetime.datetime.now().isoformat(),repr(exc),flush=True)
    if once or (root/'original-restored/complete.json').is_file():break
    time.sleep(90)
