"""Launch a named owned deployment once. Record its actual graph, cache and rank evidence."""
import os
import sys
import traceback
from pathlib import Path
import engine_watch as ew
import launch_arm
import launch_pd
import long_config
import site_guard as g

ROLES={'a':('lca-left','left',True),'c1':('lcc-left','left',False),'c2':('lcc-right','right',False),
       'p':('t7blc-interleave-p8192','P',False),'d':('t7blc-interleave-dk5','D',False)}
def prepare(role,label=None):
    base,side,original=ROLES[role];label=label or base;parent=g.ROOT/('deploy-'+label)
    if not parent.is_dir():
        if role in ('p','d'):launch_pd.launch(label,'spec0' if role=='p' else 'k5','interleave',side,8192)
        else:launch_arm.launch(label,'k5',side,original)
    row=ew.get(label)
    live=g.deployments()
    others=[ew.get(Path(path).parents[1].name.removeprefix('deploy-')) for path in g.ROOT.glob('deploy-*/runtime/container.cid') if path.read_text().strip() in live and path.read_text().strip()!=row[2]]
    ew.attest(row,others,original);long_config.verify(row)
    print(g.now(),role,'ready',row[2],flush=True)
    return row

if __name__=='__main__':
    os.umask(0o077)
    try:prepare(*sys.argv[1:])
    except BaseException:
        print(traceback.format_exc(),flush=True)
        raise
