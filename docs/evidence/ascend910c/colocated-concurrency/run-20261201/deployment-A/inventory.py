"""Post-ready read-only observations. Filter cgroup PIDs and listeners to this deployment."""
import datetime,json,re,subprocess
from pathlib import Path
R=Path(__file__).resolve().parent; cid=(R/'container.cid').read_text().strip(); assert re.fullmatch(r'[a-f0-9]{64}',cid)
def cmd(*a): return subprocess.check_output(a,text=True,stderr=subprocess.STDOUT).strip()
d=json.loads(cmd('docker','inspect',cid))[0]; assert d['Id']==cid and d['State']['Running'] and d['Config']['Labels']['run_id']=='colocated-a-20261201'; pid=d['State']['Pid']; cg=re.search(r'^\d+:memory:(/.*)$',Path(f'/proc/{pid}/cgroup').read_text(),re.M)[1]; assert cid in cg; group=Path('/sys/fs/cgroup/memory')/cg[1:]; pids=set((group/'cgroup.procs').read_text().split()); procs=[]
for p in sorted(pids,key=int):
    f=Path('/proc')/p
    try: cmdline=(f/'cmdline').read_bytes().split(b'\x00')[0].decode(errors='replace')[:200]; status=(f/'status').read_text(); limits=(f/'limits').read_text()
    except FileNotFoundError: continue
    procs.append(dict(host_pid=int(p),title=cmdline,**dict(re.findall(r'^(NSpid|VmRSS|VmHWM|VmLck|VmPin|Mems_allowed_list|Cpus_allowed_list):\s*([^\n]+)',status,re.M)),memlock_limit=next((l.strip() for l in limits.splitlines() if l.startswith('Max locked memory')),None)))
listeners=[l for l in cmd('ss','-ltnpH').splitlines() if set(re.findall(r'pid=(\d+)',l))&pids]; (R/'owned-listeners.txt').write_text('\n'.join(listeners)+'\n')
versions=cmd('docker','exec',cid,'bash','-lc', '''python3 --version; python3 -B -c 'from importlib import metadata as m; print({k:m.version(k) for k in ["vllm","vllm-ascend","torch","torch_npu","transformers","tokenizers"]})'; git -C /vllm-workspace/vllm rev-parse HEAD; git -C /vllm-workspace/vllm-ascend rev-parse HEAD; readlink -f /usr/local/Ascend/ascend-toolkit/latest; grep -E '^(Version|version)=' /usr/local/Ascend/driver/version.info /usr/local/Ascend/cann-9.1.0/aarch64-linux/ascend_toolkit_install.info; df -B1 /dev/shm; ls -d /dev/davinci*; du -sh /workspace/cache /numba_cache'''); (R/'versions.txt').write_text(versions+'\n')
numa={p.parent.name:{k:int(v) for k,v in re.findall(r'(MemFree|MemUsed|Mlocked):\s+(\d+)',p.read_text())} for p in sorted(Path('/sys/devices/system/node').glob('node*/meminfo'))}
out=dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),cid=cid,processes=procs,numa_kib=numa,cgroup_numa=(group/'memory.numa_stat').read_text(),host_meminfo={k:int(v) for k,v in re.findall(r'^(MemAvailable|MemFree|MemTotal|Mlocked|Unevictable|Cached|Shmem|SwapFree):\s+(\d+)',Path('/proc/meminfo').read_text(),re.M)})
(R/'host-ready.json').write_text(json.dumps(out,indent=2)+'\n')
