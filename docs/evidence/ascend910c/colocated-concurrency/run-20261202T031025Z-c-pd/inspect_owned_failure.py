"""Validate substrate and ownership before advancing beyond one isolated unsuccessful configuration."""
import json,sys
import site_guard as g
from engine_watch import get
def main():
    name,plabel,logname=sys.argv[1:]
    folder=g.ROOT/name
    g.need(folder.parent==g.ROOT and folder.is_dir() and '/' not in logname,'invalid evidence selection')
    raw=(g.ROOT/logname).read_text(errors='replace')
    drift=('ResourceDrift','live 910C resource or owner changed','volume drift','unrelated running containers','unrelated live containers',
           'foreign container','foreign NPU owner','original workload changed','mapping mismatch','replica identity',
           'live connections','traffic changed',"('busy',",
           'unexpected running containers','unexpected worker','unexpected containers','original run state','original identity/state drift',
           'owned identity drift','owned instance state changed','RAM reserve','disk reserve','occupied target','port in use','cgroup failures',
           'weight changed','weights identity drift','weight metadata drift','asset provenance drift','reference drift','image digest/arch drift',
           'repair mount drift','patch digest')
    g.need(not any(text in raw for text in drift),'deployment guard or site drift requires protected exit')
    g.snapshot(folder/'site-after-isolated-error.jsonl',check_idle=False,expected_original=False)
    from patch_visibility import capture
    dlabel=name.rsplit('-p',1)[0]+'-d'+name.rsplit('-d',1)[1]
    for label in (plabel,dlabel):
        if (g.ROOT/('deploy-'+label)/'runtime/container.cid').is_file():capture(label)
    producer=False
    if (g.ROOT/('deploy-'+plabel)/'runtime/container.cid').is_file():
        row=get(plabel)
        if g.inspect(row[2])['State']['Running']:
            try:
                v=g.service(row[1]['port'],row[1]['name']);producer=v['health_http_status']==200
            except (OSError,RuntimeError,KeyError):producer=False
    marker=folder/'gate-rejected.json'
    outcome='monolithic-output-divergence' if marker.is_file() else 'model deployment or transport gate failure'
    g.save(folder/'isolated-failure.json',dict(utc=g.now(),cause=outcome,producer_healthy=producer,raw_log=logname,
                                              last_error=raw[-1400:],numerical_gate=str(marker.name) if marker.is_file() else None))
if __name__=='__main__':main()
