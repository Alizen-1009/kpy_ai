"""Seal durable 910C artifacts once the same-CID recovery and calibrations finish."""
import hashlib
import os
import time
from pathlib import Path
import site_guard as g


def exported(path):
    rel=path.relative_to(g.ROOT)
    if path.is_symlink() or not path.is_file():return False
    if any(v in ('__pycache__','.git') for v in rel.parts):return False
    if len(rel.parts)>2 and rel.parts[0].startswith('deploy-') and (rel.parts[1]=='telemetry' or rel.parts[1:3] in (('runtime','workspace'),('runtime','cache'))):return False
    return path.name not in ('REMOTE-SHA256SUMS','SHA256SUMS','seal.log','mirror.log','.DS_Store') and not path.name.endswith('.tmp')


def main():
    g.volume()
    while not (g.ROOT/'original-restored/complete.json').is_file():time.sleep(20)
    from report_campaign import render
    render(g.ROOT)
    result=g.ROOT/'REMOTE-SHA256SUMS'
    if result.exists():return
    temp=result.with_suffix('.tmp')
    with temp.open('x') as output:
        for path in sorted(g.ROOT.rglob('*')):
            if not exported(path):continue
            h=hashlib.sha256()
            with path.open('rb') as f:
                for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
            print(h.hexdigest()+'  '+str(path.relative_to(g.ROOT)),file=output)
    temp.replace(result)


if __name__=='__main__':
    os.umask(0o077)
    main()
