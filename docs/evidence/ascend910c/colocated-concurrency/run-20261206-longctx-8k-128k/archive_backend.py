"""Keep all backend audit receipts, including partial SHA or transport records after a failure."""
import hashlib
import os
from pathlib import Path
import tarfile
import time
import site_guard as g

def archive(row,dest):
    deploy,cfg,cid=row
    folder=deploy/'runtime/workspace/pd-audit'
    if not folder.exists():return
    assert cfg['role'] in ('P','D') and g.inspect(cid)['Config']['Labels']['run_id']==cfg['name']
    g.volume()
    prefix=cfg['role']+'-backend-audit'
    path=dest/(prefix+'.tar.gz')
    if path.exists():return
    files=sorted(x for x in folder.rglob('*') if x.is_file() and not x.is_symlink())
    temp=dest/(prefix+'.partial')
    with tarfile.open(temp,'w:gz',compresslevel=2) as out:
        for f in files:out.add(f,arcname=str(f.relative_to(folder)),recursive=False)
    os.replace(temp,path)
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(8<<20),b''):h.update(block)
    g.save(dest/(prefix+'-inventory.json'),dict(utc=g.now(),cid=cid,source=str(folder),archive_sha256=h.hexdigest(),
            files=[{'path':str(f.relative_to(folder)),'bytes':f.stat().st_size,'mtime_ns':f.stat().st_mtime_ns} for f in files]))
