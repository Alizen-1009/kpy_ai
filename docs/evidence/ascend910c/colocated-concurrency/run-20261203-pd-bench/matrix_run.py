"""Execute the three stages in the approved order. Each configuration has fresh engines."""
import csv
import json
import os
import statistics
import subprocess
import sys
import time
import traceback
from pathlib import Path

import site_guard as g
import engine_watch as ew
from admission import review
from drain_devices import wait
from k5_diagnostic_counters import snapshot

MATRIX={
    1:(1,'whole-block','split',8192,'spec0',1024,[1,4,16,32,64,128,256]),
    2:(1,'whole-block','split',8192,'k5',1024,[1,4,16,32,64,128,256]),
    3:(1,'whole-block','interleave',8192,'k5',1024,[1,16,32,64,128,256]),
    4:(1,'whole-block','interleave',8192,'spec0',1024,[1,32,64,128]),
    5:(2,'layerwise','split',8192,'k5',1024,[1,32,64,128]),
    6:(2,'layerwise','interleave',8192,'k5',1024,[1,32,64,128]),
    7:(2,'whole-block','select-short',2048,'k5',1024,[1,32,64,128]),
    8:(3,'whole-block','split',8192,'k5',4096,[1,8,16,32,64]),
    9:(3,'whole-block','interleave',8192,'k5',4096,[1,8,16,32,64]),
    10:(3,'layerwise','select-long',8192,'k5',4096,[1,8,16,32,64]),
    11:(3,'colocated','dual',8192,'k5',4096,[1,8,16,32,64]),
}


def select_layout(kind):
    from attempts import resolve
    group=(2,3) if kind=='select-short' else (8,9)
    data={}
    for number in group:
        from repair_campaign import version
        repaired=version(g.ROOT)/f'PD-{number}-config.json'
        cfg=g.read(repaired if repaired.is_file() else g.ROOT/f'PD-{number}-config.json')
        points={c:resolve(g.ROOT,cfg,c) for c in cfg['levels']}
        data[cfg['layout']]={c:g.read(point/'valid.json')['target_tok_s'] for c,point in points.items()
                              if (point/'valid.json').is_file() and (point/'hash-off.json').is_file()}
    common=sorted(set.intersection(*(set(v) for v in data.values())))
    high=[c for c in common if c>=32]
    considered=high or common
    if considered:
        peak={layout:max(points[c] for c in considered) for layout,points in data.items()}
        winner=max(('split','interleave'),key=peak.get)
    else:
        winner='split'
    return winner,dict(compared=group,points=data,shared_concurrencies=considered,chosen=winner,
                       rule='highest measured peak at shared C>=32, then other shared C; split reference if no comparable point')


def config(i):
    stage,transport,layout,budget,mode,n,levels=MATRIX[i]
    choice=None
    if layout.startswith('select-'):layout,choice=select_layout(layout)
    tag=('ly7' if transport=='layerwise' else 't7')+f'b03pd{i:02}'
    directory=f'{tag}-{layout}-p{budget}-d{mode}' if i<11 else 'dual-k5-long'
    return dict(number=i,stage=stage,transport=transport,layout=layout,p_budget=budget,d_mode=mode,
                input_tokens=n,output_tokens=256,levels=levels,tag=tag,directory=directory,selection=choice)


def dual_gate(folder,rows):
    import pd_requests
    oracle=g.ROOT.with_name('run-20261202T031025Z-a-patched')/'deploy-k5-left2/monolithic-oracle'
    folder.mkdir()
    texts=[]
    all_counts={}
    for role,(path,cfg,cid) in zip(('left','right'),rows):
        case_dir=folder/role;case_dir.mkdir()
        counts=[0,0,0]
        g.idle(cfg['port'],cfg['name'])
        for key in ('short','1024-0','1024-1','4096-0'):
            payload=g.read(oracle/(key+'-request.json'))
            payload.update(model=cfg['name'],stream=False,return_token_ids=True)
            before=snapshot(cfg)
            resp=pd_requests._post(cfg,payload,1200)
            g.save(case_dir/(key+'-response.json'),resp)
            g.save(case_dir/(key+'-request.json'),payload)
            expected=payload['max_tokens']
            deadline=time.monotonic()+15
            while True:
                after=snapshot(cfg)
                diff={k:after['values'][k]-v for k,v in before['values'].items()
                      if isinstance(v,(int,float)) and k in after['values']}
                if diff.get('generation_tokens_total')==expected:break
                g.need(time.monotonic()<deadline,'colocated serial target counter')
                time.sleep(.2)
            g.save(case_dir/(key+'-counters.json'),dict(before=before,after=after,delta=diff))
            for j,k in enumerate(('drafts','draft_tokens','accepted_tokens')):
                counts[j]+=diff['spec_decode_num_'+k+'_total']
            texts.append((role+'/'+key,resp,(len(payload['prompt']),expected)))
        r,p,a=counts
        g.need(r>0 and 0<a<=p<=5*r and a/p>=.35,('colocated K5 smoke acceptance',role,counts))
        all_counts[role]=counts
    cids=[row[2] for row in rows]
    review(folder,texts,cids)
    g.save(folder/'pass.json',dict(utc=g.now(),cids=cids,counts=all_counts,cache_transport='co-resident'))


def dual(cfg):
    from launch_arm import launch
    folder=g.ROOT/cfg['directory'];folder.mkdir()
    rows=[]
    for side in ('left','right'):
        label='pd03dual11-'+side
        launch(label,'k5',side,False)
        row=ew.get(label)
        ew.attest(row,rows,False)
        rows.append(row)
    dual_gate(folder/'accept',rows)
    dest=folder/'4096x256';dest.mkdir()
    for c in cfg['levels']:ew.stage(dest,rows,c,False)
    g.save(folder/'complete.json',dict(utc=g.now(),replicas=[row[2] for row in rows],levels=cfg['levels']))


def run_one(i):
    from attempts import formal
    from repair_campaign import version,regression,fixed_formal
    approved=(version(g.ROOT)/'transition.json').is_file()
    if i in (5,8):
        # Publish the point-indexed phase table before any load in the next phase.
        from report_campaign import render
        render(g.ROOT)
    if i==4 and approved:
        regression()
        outcomes=[fixed_formal(number) for number in (1,2,3,4)]
        g.need(all(outcomes),'one or more repaired stage-one measurements failed')
        return
    if i==3 and not approved and (g.ROOT/'PD-2-incident.json').exists():
        # The original PD-2 worker predates per-level recovery. Finish its
        # unattempted levels before starting PD-3, after PD-2 was released.
        old=g.read(g.ROOT/'PD-2-config.json')
        formal(old,continue_only=True)
        cleanup()
    cfg=g.read(g.ROOT/f'PD-{i}-config.json')
    if approved and cfg['transport']=='whole-block':
        g.need(fixed_formal(i),('one or more repaired measurements failed',i))
        return
    if i in (7,10):
        # Re-evaluate the frozen selection rule using all recovered point receipts.
        cfg=config(i)
        cfg['host_driver_sha256']={p.name:g.sha(p) for p in g.ROOT.glob('*.py')}
        g.save(g.ROOT/f'PD-{i}-selected-config.json',cfg)
    if i==11:dual(cfg)
    else:
        g.need(formal(cfg),('one or more deployments or formal points failed',i))


def cleanup():
    g.volume()
    dirs=[path.parents[1] for path in g.ROOT.glob('deploy-*/runtime/container.cid')]
    dirs.sort(key=lambda d:g.read(d/'plan.json').get('role')=='P')
    for directory in dirs:
        label=directory.name.removeprefix('deploy-')
        path,cfg,cid=ew.get(label)
        if (path/'release/complete.json').is_file():continue
        state=g.inspect(cid)
        if state['State']['Running']:
            ew.stop(label)
        else:
            if not (path/'engine.log.gz').exists():ew.save_gzip(path/'engine.log.gz',ew.log(cid))
            if not (path/'after-stop.json').exists():g.save(path/'after-stop.json',g.summary(state))
            wait(cid,cfg['dies'],path/'release')
        proof=path/'runtime/workspace/pd-audit'
        if proof.is_dir():
            import tarfile
            with tarfile.open(path/'telemetry.tar.gz','x:gz',compresslevel=3) as dest:
                dest.add(proof,arcname='pd-audit')


def main():
    from report_campaign import render
    g.volume()
    g.save(g.ROOT/'matrix.json',dict(plan_commit='15a3cfb',matrix=MATRIX))
    for i in MATRIX:
        cfg=config(i)
        cfg['host_driver_sha256']={p.name:g.sha(p) for p in g.ROOT.glob('*.py')}
        g.save(g.ROOT/f'PD-{i}-config.json',cfg)
        print(g.now(),'PD-'+str(i),cfg['directory'],'starting',flush=True)
        folder=g.ROOT/cfg['directory']
        start=g.now()
        with (g.ROOT/f'PD-{i}-driver.log').open('x') as log:
            child=subprocess.run([sys.executable,'-Bu',__file__,'one',str(i)],stdout=log,stderr=subprocess.STDOUT)
        if child.returncode:
            g.save(g.ROOT/f'PD-{i}-incident.json',dict(utc=g.now(),start=start,exit_code=child.returncode,
                   driver_tail=(g.ROOT/f'PD-{i}-driver.log').read_text()[-9000:]))
        cleanup()
        g.snapshot(g.ROOT/f'PD-{i}-released.jsonl',expected_original=False)
        render(g.ROOT)
        if i in (4,7,11):
            stage=cfg['stage']
            import shutil
            shutil.copyfile(g.ROOT/'RESULT.md',g.ROOT/f'STAGE-{stage}.md')
            g.save(g.ROOT/f'stage-{stage}-closed.json',dict(utc=g.now(),last_config=i))
    g.save(g.ROOT/'matrix-finished.json',dict(utc=g.now()))


if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)>1:run_one(int(sys.argv[2]))
    else:main()
