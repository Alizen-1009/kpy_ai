"""Index exported remote evidence; independently verify the local evidence seal."""
import hashlib
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parent
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(8<<20),b''):h.update(b)
    return h.hexdigest()
def files(remote=False):
    import os
    for cur,dirs,names in os.walk(ROOT):
        p=Path(cur)
        dirs[:]=sorted(d for d in dirs if d!='__pycache__' and not (remote and p.name=='runtime' and d in ('workspace','cache','home')))
        for name in sorted(names):
            path=p/name
            if path.is_symlink() or not path.is_file() or name.endswith(('.partial','.upload-tmp','.pyc')):continue
            if name in ('SHA256SUMS','remote-files.sha256','seal-verified.json'):continue
            # Reports and ongoing controller stdout are assembled independently at the repository destination.
            if remote and name in ('RESULT.md','summary.csv','workflow.log','workflow.lock','workflow-events.jsonl','mirror.log'):continue
            yield path
def manifest(paths):
    return ''.join(f'{digest(p)}  {p.relative_to(ROOT)}\n' for p in paths)
def validate(path):
    lines=path.read_text().splitlines()
    for l in lines:
        h,rel=l.split('  ',1)
        assert rel and '..' not in Path(rel).parts and not Path(rel).is_absolute()
        p=ROOT/rel
        assert p.is_file() and digest(p)==h,(rel,h)
    return len(lines)
if __name__=='__main__':
    if sys.argv[1]=='remote':
        import site_guard as g
        g.volume();assert (ROOT/'original-restored/complete.json').is_file()
        g.save(ROOT/'remote-files.sha256',manifest(sorted(files(True))).rstrip('\n'))
    elif sys.argv[1]=='local':
        import csv
        import datetime
        remote=validate(ROOT/'remote-files.sha256')
        rows=list(csv.DictReader((ROOT/'summary.csv').open()))
        assert len([r for r in rows if r['track'] in ('A','B','C')])==21 and len([r for r in rows if r['track']=='参考'])==7
        rec=json.loads((ROOT/'original-restored/complete.json').read_text())
        assert rec['cid']=='ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3' and rec['calibration_output_delta']==512 and rec['calibration_prompt_delta']==2048
        listing=ROOT/'SHA256SUMS';entries=sorted(files());listing.write_text(manifest(entries))
        n=validate(listing)
        (ROOT/'seal-verified.json').write_text(json.dumps(dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),local_files=n,exported_remote_files_verified=remote,
             sha256sums_sha256=digest(listing),remote_index_sha256=digest(ROOT/'remote-files.sha256'),formal_rows=21,reference_rows=7),indent=2)+'\n')
        print(n,'local file hashes,',remote,'remote-original file hashes verified')
    else:raise ValueError('mode')
