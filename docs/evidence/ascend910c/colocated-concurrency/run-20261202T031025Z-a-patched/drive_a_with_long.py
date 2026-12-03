"""Sequential single and dual sweeps, with same-CID recovery on a dual-arm error."""
import os
import time
import traceback
import site_guard as g
from launch_arm import launch
from run_sweep import sweep,stop
from original_service import park,restore
from long_oracle import collect

if __name__=='__main__':
    os.umask(0o077)
    points=[1,2,4,8,16,32,64,128,256]
    # Part one runs under its own system process; do not race its client.
    pid=int((g.ROOT/'single-spec0.driver.pid').read_text())
    while not (g.ROOT/'single-spec0/complete.json').exists():
        if not __import__('pathlib').Path(f'/proc/{pid}').exists():
            raise RuntimeError('initial SPEC0 sweep ended before completion; partial evidence retained')
        time.sleep(15)
    try:
        collect('s0-single')
        stop('s0-single')
        launch('k5-left','k5','left',True)
        sweep('single-k5',['k5-left'],True,[1,32,64])
        # Retain the paired K5 replica for dual K5; its warm private cache is recorded.
        collect('k5-left')
        park()
        launch('k5-right','k5','right',False)
        sweep('dual-k5',['k5-left','k5-right'],False,points)
        stop('k5-right')
        stop('k5-left')
        launch('s0-left','spec0','left',False)
        from run_sweep import get,attest
        attest(get('s0-left'),[],False)
        launch('s0-right','spec0','right',False)
        sweep('dual-spec0',['s0-left','s0-right'],False,points)
        stop('s0-right')
        stop('s0-left')
        g.save(g.ROOT/'A-measurement-complete.json',{'utc':g.now(),'next':'whole-host B; retain parked original through contiguous whole-machine work'})
    except BaseException:
        g.save(g.ROOT/'drive-error.txt',traceback.format_exc())
        for f in sorted(g.ROOT.glob('deploy-*/runtime/container.cid')):
            label=f.parents[1].name[7:]
            try: stop(label)
            except Exception: g.append(g.ROOT/'cleanup-errors.jsonl',{'label':label,'error':traceback.format_exc()})
        if (g.ROOT/'park-intent.json').exists() and not g.orig()['State']['Running']:
            restore(g.ROOT/'emergency-original-restore')
        raise
