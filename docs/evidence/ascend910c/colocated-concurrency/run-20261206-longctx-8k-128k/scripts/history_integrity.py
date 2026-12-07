"""Read prior local archives and compare them to their existing manifests."""
from pathlib import Path
import datetime
import hashlib
import json
import re
import sys
root=Path(__file__).resolve().parents[1]
assert root.name=='run-20261206-longctx-8k-128k'
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(4<<20),b''):h.update(b)
    return h.hexdigest()
def main(name):
    assert name in ('during-run','after-run')
    receipts=[]
    for manifest in sorted(root.parent.glob('run-202612*/**/SHA256SUMS')):
        if manifest.is_relative_to(root):continue
        num=0;errors=[]
        for line in manifest.read_text().splitlines():
            m=re.fullmatch(r'([0-9a-f]{64}) [ *](.+)',line)
            if not m:errors.append(dict(line=line[:120],error='format'));continue
            d,relative=m.groups()
            path=manifest.parent/relative
            if not path.resolve().is_relative_to(manifest.parent.resolve()):
                errors.append(dict(file=relative,error='outside archive'));continue
            if not path.is_file():errors.append(dict(file=relative,error='absent'));continue
            num+=1
            if sha(path)!=d:errors.append(dict(file=relative,error='hash differs'))
        receipts.append(dict(manifest=str(manifest.relative_to(root.parent)),manifest_sha256=sha(manifest),verified_files=num-len([e for e in errors if e.get('error')=='hash differs']),errors=errors))
    with (root/'preflight'/('historical-integrity-'+name+'.json')).open('x') as f:json.dump(dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),checks=receipts),f,indent=2);f.write('\n')
    print([(v['manifest'],v['verified_files'],len(v['errors'])) for v in receipts])
if __name__=='__main__':main(sys.argv[1])
