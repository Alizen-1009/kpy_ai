"""Read-only ledger of the three source archives and fixed corpus in the primary workspace."""
from pathlib import Path
import hashlib,json,sys
HERE=Path(__file__).resolve().parent
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
files={};manifests={}
for name in ('c16-pool-kernel-diag','run-20261201','run-20261202-dspark','corpus'):
    root=HERE.parent/name
    for p in sorted(root.rglob('*')):
        if p.is_file():
            f=p.stat()
            files[str(p.relative_to(HERE.parent))]=[f.st_size,f.st_mtime_ns,sha(p)]
    for m in root.rglob('SHA256SUMS'):
        checked=0;fail=[]
        for line in m.read_text().splitlines():
            wanted,rel=line.split(None,1)
            p=m.parent/rel.strip().lstrip('*')
            if not p.is_file() or sha(p)!=wanted:fail.append(rel)
            checked+=1
        manifests[str(m.relative_to(HERE.parent))]={'checked':checked,'mismatches':fail}
data={'files':files,'archived_manifests':manifests}
path=HERE/('readonly-inputs-'+sys.argv[1]+'.json')
with path.open('x') as f:json.dump(data,f,indent=1)
if sys.argv[1]=='end':
    baseline=json.loads((HERE/'readonly-inputs-initial.json').read_text())
    changes=sorted(k for k in baseline['files'].keys()|files.keys() if baseline['files'].get(k)!=files.get(k))
    print(len(changes),'changed archive files');assert not changes
print(len(files),'files;',json.dumps(manifests))
