"""Mirror validated stages to the three local run directories while the remote driver works."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

A = Path(__file__).resolve().parent
DIRS = [A, A.with_name(A.name.replace("a-patched", "b-interconnect")), A.with_name(A.name.replace("a-patched", "c-pd"))]
REMOTE = "/root/syf/data_yf/yuhao_vllm_ascend_repro_yh/runs_yh"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ControlMaster=auto", "-o", "ControlPersist=300",
       "-o", "ControlPath=/tmp/asc910bench-031025-%C"]
ORCA = os.environ.get("ORCA_CLI_COMMAND", "/Applications/Orca.app/Contents/Resources/bin/orca")
SESSION = "orca_session_id:d0c84f9f-dede-40d0-b4f7-ce3162791fcf"

def fetch():
    p = subprocess.run([*SSH, "910c", "python3", "-B", f"{REMOTE}/{A.name}/observe_live.py"],
                       check=True, capture_output=True, text=True, timeout=25)
    return json.loads(p.stdout)

def mirror(d):
    excluded = ["runtime/workspace/", "runtime/cache/", "__pycache__/", "*.pyc", "*.pid", "SHA256SUMS",
                "/*.py", "/*.py.diff", "/tail-diagnosis.md"]
    cmd = ["rsync", "-rt", "-e", " ".join(SSH), *["--exclude="+v for v in excluded], f"910c:{REMOTE}/{d.name}/", str(d)+"/"]
    subprocess.run(cmd, timeout=600, check=True)
    subprocess.run([sys.executable, "-B", str(d/"report.py")], cwd=d, check=True)
    subprocess.run([sys.executable, "-B", str(A/"checksums.py"), str(d)], check=True)

def main():
    previous = None
    final_restore=sys.argv[1] if len(sys.argv)>1 else 'original-restored'
    while not (A/"stop-mirror").exists():
        try:
            sample = fetch()
            state = (tuple(sorted(sample["valid"].items())), tuple(sample["flags"]),
                     tuple(sorted(sample["failures"])), tuple(sorted(line.split()[0] for line in sample["running"].splitlines() if line)))
            if state != previous:
                last_values = dict(previous[0]) if previous else {}
                new = {k:v for k,v in sample["valid"].items() if k not in last_values}
                changed = list(DIRS) if previous is None else [A]
                if previous is None or state[1] != previous[1] or state[2] != previous[2] or state[3] != previous[3]:
                    changed = list(DIRS)
                elif any("/" in k and not k.startswith(("single-", "dual-")) for k in new):
                    changed.append(DIRS[2])
                for d in changed:
                    mirror(d)
                line = dict(utc=sample["utc"], points=len(sample["valid"]), new=new, flags=sample["flags"],
                            live=[v.split()[0] for v in sample["running"].splitlines() if v], errors=sample["failures"])
                print(json.dumps(line,ensure_ascii=False), flush=True)
                note = f'910C {sample["utc"]}，已同步 {len(sample["valid"])} 个正式点'
                if new: note += '。'+ ', '.join(f'{k} {v:.2f} target tok/s' for k,v in list(new.items())[-3:])
                if sample["failures"]:note += '。异常日志 '+', '.join(sample["failures"])
                subprocess.run([ORCA,"orchestration","task-update","--from",SESSION,"--note",note],capture_output=True,text=True,timeout=10)
                previous = state
                if any(f.endswith('/'+final_restore+'/complete.json') for f in sample["flags"]):
                    return
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print("Mirror sampling will retry", repr(error), flush=True)
        time.sleep(30)

if __name__=="__main__":
    main()
