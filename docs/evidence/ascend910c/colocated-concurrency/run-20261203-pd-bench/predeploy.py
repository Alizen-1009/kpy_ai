"""Reserve the verified site and start PD-1 before the campaign driver attaches."""
import json
import os
import time
import traceback
from pathlib import Path
import site_guard as g
from original_service import park, restore
from drain_devices import wait
from engine_watch import get, attest, stop
from launch_pd import launch

def release_owned():
    g.volume()
    for cid,(cfg, row) in reversed(list(g.deployments().items())):
        label=cfg['name'].removeprefix('v41-031025-')
        stop(label)

def main():
    g.volume()
    g.save(g.ROOT/'original-start.json',g.original_signature())
    g.snapshot(g.ROOT/'initial-site.jsonl',expected_original=True)
    try:
        park()
        wait(g.ORIG, list(range(8,16)),g.ROOT/'original-release')
        tag='t7b03pd01-split'
        launch(tag+'-p8192','spec0','split','P',8192)
        p=get(tag+'-p8192')
        attest(p,[],False)
        launch(tag+'-dspec0','spec0','split','D',8192)
        d=get(tag+'-dspec0')
        attest(d,[p],False)
        g.save(g.ROOT/'pd1-prepared.json',dict(utc=g.now(),p=p[2],d=d[2]))
        # The same process retains the site until the campaign driver exits.
        handoff=g.ROOT/'matrix-ready'
        for _ in range(240):
            if handoff.is_file(): break
            time.sleep(5)
        else: raise TimeoutError('campaign driver not staged within 20 minutes')
        import subprocess,sys
        subprocess.run([sys.executable,'-Bu',str(g.ROOT/'matrix_run.py')],cwd=g.ROOT,check=True)
    except BaseException:
        g.append(g.ROOT/'driver-errors.jsonl',dict(utc=g.now(),trace=traceback.format_exc()))
        raise
    finally:
        if (g.ROOT/'park-intent.json').exists() and not g.orig()['State']['Running']:
            release_owned()
            restore(g.ROOT/'original-restored')

if __name__=='__main__':
    os.umask(0o077)
    main()
