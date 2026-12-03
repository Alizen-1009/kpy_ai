"""Wait for the exact stopped container's dies to release HBM before reusing them."""
import time
from pathlib import Path
import site_guard as g

def wait(cid,dies,folder,owned_micro=None):
    folder=Path(folder)
    g.volume()
    stopped=g.inspect(cid)
    g.need(not stopped['State']['Running'],('container must already be stopped',cid))
    if cid==g.ORIG:
        g.need((g.ROOT/'parked-by-run.json').is_file(),'original stop not owned by this experiment')
    elif owned_micro is not None:
        proof=Path(owned_micro)
        g.need(proof.name=='container.cid' and proof.read_text().strip()==cid and
               stopped['Config']['Labels'].get('owner')=='yuhao-vllm-repro' and
               stopped['Config']['Labels'].get('run_id')=='b-031025-'+proof.parent.name and
               {v['PathOnHost'] for v in stopped['HostConfig']['Devices'] if v['PathOnHost'].removeprefix('/dev/davinci').isdigit()}
               =={f'/dev/davinci{i}' for i in dies},'unverified microbenchmark owner or device set')
    else:
        g.need(stopped['Config']['Labels'].get('owner')=='yuhao-vllm-repro' and
               stopped['Config']['Labels'].get('run_id','').startswith('v41-031025-'),'wrong stopped replica')
    folder.mkdir(exist_ok=True)
    if (folder/'complete.json').is_file():return
    sample_path=folder/'samples.jsonl'
    end=time.monotonic()+240
    consecutive=0
    while time.monotonic()<end:
        current=g.orig()['State']['Running']
        info,owners=g.snapshot(sample_path,check_idle=False,expected_original=current)
        if current and (g.ROOT/'original-start.json').exists() and not (g.ROOT/'parked-by-run.json').exists():
            g.need(g.original_signature()==g.read(g.ROOT/'original-start.json'),'original activity changed during reclamation')
        g.need(not g.inspect(cid)['State']['Running'],'stopped container was restarted externally')
        g.need(not any(owners.get(i) for i in dies),('another process owns released dies',dies))
        rows={i:info[i] for i in dies}
        ready=all(r['aicore']==0 and r['hbm_mib']<=4096 for r in rows.values())
        g.append(sample_path,{'utc':g.now(),'stopped_cid':cid,'release_dies':rows,'below_startup_limit':ready})
        consecutive=consecutive+1 if ready else 0
        if consecutive>=2:
            g.save(folder/'complete.json',{'utc':g.now(),'cid':cid,'confirmed_dies':list(dies),'last':rows})
            return
        time.sleep(4)
    raise RuntimeError(('HBM release still pending',cid,dies))
