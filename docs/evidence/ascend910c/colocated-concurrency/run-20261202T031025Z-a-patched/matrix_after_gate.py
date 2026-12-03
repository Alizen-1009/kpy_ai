"""Continue independent PD placements and modes after established numerical gate rejections."""
import subprocess
import site_guard as g
from drive_after_a import C,clean_role,run

def matrix(generation):
    rejected=[]
    for budget in (8192,2048):
        for layout in (('interleave','split') if generation>=5 else ('split','interleave')):
            for strategy,stem in (('whole-block','t'),('layerwise','ly')):
                tag=f'{stem}{generation}b{budget}'
                for mode in ('spec0','k5'):
                    folder=C/f'{tag}-{layout}-p{budget}-d{mode}'
                    try:
                        run(C,'run_pd.py',[layout,str(budget),mode,tag,strategy],f'{tag}-{layout}-{mode}.log')
                    except subprocess.CalledProcessError:
                        marker=folder/'gate-rejected.json'
                        if not marker.is_file() or g.read(marker)['cause']!='monolithic-output-divergence':raise
                        raw=(C/f'{tag}-{layout}-{mode}.log').read_text(errors='replace')
                        if 'ResourceDrift:' in raw or 'live 910C resource or owner changed' in raw:raise
                        run(C,'rejected_site.py',[folder.name],f'{tag}-{layout}-{mode}-rejected-site.log')
                        rejected.append(str(marker.relative_to(C)))
                    clean_role(C/f'deploy-{tag}-{layout}-d{mode}/runtime/container.cid')
                clean_role(C/f'deploy-{tag}-{layout}-p{budget}/runtime/container.cid')
    g.save(C/f'generation{generation}-matrix.json',dict(utc=g.now(),rejected=rejected))
    return rejected
