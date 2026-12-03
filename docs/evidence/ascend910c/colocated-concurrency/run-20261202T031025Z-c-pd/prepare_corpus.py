"""Derive 4096-token prompts from four consecutive frozen 1024-token rows."""
import gzip,hashlib,json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
out=ROOT/'long-corpus'
out.mkdir(exist_ok=True)
src=gzip.decompress((ROOT/'prompts.jsonl.gz').read_bytes())
manifest=json.loads((ROOT/'manifest.json').read_text())
assert hashlib.sha256(src).hexdigest()==manifest['uncompressed_jsonl_sha256']
rows=[json.loads(s) for s in src.splitlines()]
buf=b''.join((json.dumps({'id':i//4,'parents':[r['id'] for r in rows[i:i+4]],'prompt':sum((r['prompt'] for r in rows[i:i+4]),[])},separators=(',',':'))+'\n').encode() for i in range(0,len(rows),4))
(out/'prompts.jsonl.gz').write_bytes(gzip.compress(buf,mtime=0))
(out/'manifest.json').write_text(json.dumps({'input_tokens':4096,'output_budget':256,'prompts':len(rows)//4,
    'source_corpus_sha256':manifest['uncompressed_jsonl_sha256'],'uncompressed_jsonl_sha256':hashlib.sha256(buf).hexdigest(),
    'construction':'Concatenate disjoint groups of four original prompts, in file order, without inserting tokens.'},indent=2)+'\n')
s=(ROOT/'colocated_load.py').read_text().replace('INPUT, OUTPUT = 1024, 256',"import os\nINPUT, OUTPUT = int(os.environ.get('PD_INPUT_TOKENS','1024')), 256\nassert INPUT in (1024,4096)")
s=s.replace("'Accept': 'text/event-stream'","'Accept': 'text/event-stream', 'X-Bench-Seq': str(seq)")
s=s.replace("usage != 1024/256","usage != configured input/output")
anchor='            result["client_origin_unix_s"] = client.origin_unix_s'
assert s.count(anchor)==1
s=s.replace(anchor,anchor+'\n            result["client_origin_monotonic_s"] = client.origin')
assert "'X-Bench-Seq': str(seq)" in s
(ROOT/'pd_load.py').write_text(s)
