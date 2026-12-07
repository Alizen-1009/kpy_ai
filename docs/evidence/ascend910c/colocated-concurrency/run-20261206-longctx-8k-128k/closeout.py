"""Confirm post-restore service identity, released workers, and experimental listeners."""
from pathlib import Path
import fcntl
import json
import site_guard as g

def main():
    g.volume()
    restore=g.read(g.ROOT/'original-restored/complete.json')
    assert restore['cid']==g.ORIG and restore['calibration_prompt_delta']==2048 and restore['calibration_output_delta']==512
    with (g.ROOT/'workflow.lock').open('r') as fd:
        fcntl.flock(fd.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        info,workers=g.snapshot(g.ROOT/'original-restored/closeout-site.jsonl',check_idle=False,expected_original=True)
        configs=[]
        for p in sorted(g.ROOT.glob('deploy-*/runtime/container.cid')):
            cid=p.read_text().strip();cfg=g.read(p.parents[1]/'plan.json');s=g.inspect(cid)
            assert cid!=g.ORIG and s['Config']['Labels']['run_id']==cfg['name'] and not s['State']['Running']
            configs.append(dict(cid=cid,label=cfg['name'],state=s['State']['Status'],physical_dies=cfg['dies'],release=(p.parents[1]/'release/complete.json').is_file()))
        ports=list(range(18671,18676))+list(range(28671,28675))+list(range(18780,18788))+list(range(18800,18808))
        listeners={p:g.run('ss','-Hlnt','sport','=',f':{p}') for p in ports}
        assert not any(listeners.values())
        job_names={'measure_track.py','prepare_track.py','long_workflow.py','pd_relay.py','colocated_load.py'}
        jobs=[]
        for proc in Path('/proc').glob('[0-9]*'):
            try:
                if (proc/'cwd').resolve()!=g.ROOT:continue
                argv=[v.decode(errors='replace') for v in (proc/'cmdline').read_bytes().split(b'\0') if v]
            except (OSError,RuntimeError):continue
            if any(Path(v).name in job_names for v in argv):jobs.append(dict(pid=int(proc.name),argv=argv))
        assert not jobs,jobs
        final=g.idle(18561,'colocated-a')
        post_calibration={k:final[-1]['metrics'][k]-restore['idle'][-1]['metrics'][k] for k in ('generation_tokens_total','prompt_tokens_total')}
        assert set(workers)==set(range(8,16)) and all(len(v)==1 and v[0]['cid']==g.ORIG for v in workers.values())
        assert all(info[d]['hbm_mib']<=4096 and info[d]['aicore']==0 for d in range(8))
        g.save(g.ROOT/'original-restored/closeout.json',dict(utc=g.now(),restoration=restore['utc'],original=g.ORIG,health=final[-1]['health_http_status'],
               experimental_clients_or_controllers=jobs,post_calibration_traffic=post_calibration,idle=final,physical_cards_original=[4,5,6,7],unowned_dies=list(range(8)),dies=info,workers=workers,test_containers=configs,listeners=listeners,
               running_containers=g.run('docker','ps','--format','{{.ID}} {{.Names}} {{.Status}}'),volume=g.volume(),df=g.run('df','-h',g.VOL,'/'),ram=g.run('free','-h')))
if __name__=='__main__':main()
