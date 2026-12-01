"""Fresh read-only streaming SHA256 of the two released assembled tensors; no cache controls."""
from pathlib import Path
import hashlib,json,time,datetime,os
R=Path(__file__).resolve().parent
B=R.parents[1]
rows=json.loads((B/'logs/recovery-3-20261121T200226Z/reassembly.json').read_text())
assert [r['sha256'] for r in rows]==['51d28f161232e3bf600b92ef4e3c38ceb9164b801bd456503bb1a29da496ea9f','bee6e08838c75d40c4b1f5f8d7e4716aba34f90c03c17e77ad406e36188cccaa']
with (R/'fresh-engram.jsonl').open('x',buffering=1) as out:
    for r in rows:
        p=B/'model'/r['path']; assert p.resolve()==p and p.stat().st_size==r['bytes']
        t=time.monotonic(); h=hashlib.sha256()
        with p.open('rb') as f:
            for chunk in iter(lambda:f.read(8<<20),b''): h.update(chunk)
        got=h.hexdigest(); result=dict(path=r['path'],bytes=p.stat().st_size,actual_sha256=got,match=got==r['sha256'],seconds=round(time.monotonic()-t,2),utc=datetime.datetime.now(datetime.timezone.utc).isoformat()); print(json.dumps(result),file=out); assert result['match'],result
