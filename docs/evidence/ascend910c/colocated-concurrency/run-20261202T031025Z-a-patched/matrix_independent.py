"""Measure independent missing physical and transport cases while protecting any external site change."""
import subprocess
import site_guard as g
from drive_after_a import C,clean_role,run

def stop_if_created(path):
    if path.is_file():clean_role(path)

def matrix(generation):
    failed=[]
    for budget in (8192,2048):
        strategies=(('whole-block','t'),('layerwise','ly')) if generation>=7 and budget==8192 else (('layerwise','ly'),('whole-block','t'))
        for strategy,stem in strategies:
            for layout in ('split','interleave'):
                tag=f'{stem}{generation}b{budget}';plabel=f'{tag}-{layout}-p{budget}'
                producer=C/('deploy-'+plabel)/'runtime/container.cid'
                for mode in ('spec0','k5'):
                    case=f'{tag}-{layout}-p{budget}-d{mode}';folder=C/case
                    log=f'{tag}-{layout}-{mode}.log'
                    consumer=C/f'deploy-{tag}-{layout}-d{mode}/runtime/container.cid'
                    try:
                        run(C,'run_pd.py',[layout,str(budget),mode,tag,strategy],log)
                    except subprocess.CalledProcessError:
                        run(C,'inspect_owned_failure.py',[case,plabel,log],f'{case}-after-error.log')
                        marker=folder/'isolated-failure.json'
                        state=g.read(marker);failed.append(str(marker.relative_to(C)))
                        stop_if_created(consumer)
                        if not state['producer_healthy']:
                            if mode=='spec0':
                                g.save(C/f'{tag}-{layout}-k5-producer-unavailable.json',
                                       dict(utc=g.now(),source=case,producer=plabel,requested_mode='k5'))
                            break
                    else:stop_if_created(consumer)
                stop_if_created(producer)
    g.save(C/f'generation{generation}-matrix.json',dict(utc=g.now(),failed=failed))
    return failed
