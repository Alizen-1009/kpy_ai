"""Seal a synchronized local evidence directory in GNU SHA-256 format."""
import hashlib
import os
import sys
from pathlib import Path
folder=Path(sys.argv[1]).resolve()
out=folder/'SHA256SUMS'
tmp=out.with_suffix('.tmp')
def digest(path):
    with path.open('rb') as f:
        h=hashlib.sha256()
        for blob in iter(lambda:f.read(1<<20),b''):h.update(blob)
        return h.hexdigest()
with tmp.open('w') as f:
    for p in sorted(folder.rglob('*')):
        if p.is_file() and p not in (tmp,out):
            print(digest(p)+'  '+p.relative_to(folder).as_posix(),file=f)
os.replace(tmp,out)
for line in out.read_text().splitlines():
    wanted,rel=line.split('  ',1)
    assert digest(folder/rel)==wanted,rel
print(folder.name,len(out.read_text().splitlines()),'verified')
