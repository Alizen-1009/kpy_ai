"""Run the separately authorized t7 registration repair and keep the original stack intact."""
import csv
import gzip
import os
import signal
import traceback
from pathlib import Path

import site_guard as g


VARIANT = 't7-registration-order'
ORIGINAL_SHA = '4779e2fa5f80d304ee5ade6e4c538b8a0fd9fd267e51c68c42a9c787bce99bc9'
REPAIRED_SHA = '7750444721b646f38d7b8c846f11c1b92ef3f07cab206241df102ce2a1b4f909'
MODULE = '/vllm-workspace/vllm-ascend/vllm_ascend/distributed/kv_transfer/kv_p2p/mooncake_hybrid_connector.py'


def version(root):
    return root/'repairs'/VARIANT


def attest_connector(folder,p,d):
    path=folder/'connector-registration-attestation.json'
    if path.is_file():
        g.need(g.read(path)['cids']==[p[2],d[2]],'stale registration attestation')
        return
    roles={}
    for role,(deploy,cfg,cid),expected in [('P',p,ORIGINAL_SHA),('D',d,REPAIRED_SHA)]:
        state=g.inspect(cid)
        bind=next(m for m in state['Mounts'] if m['Destination']==MODULE)
        g.need(state['State']['Running'] and not bind['RW'] and g.sha(bind['Source'])==expected,
               ('connector container binding',role,cid))
        ranks=[]
        for worker in g.read(deploy/'ready.json')['rank_overlay']:
            rank,pid=worker['rank'],worker['pid']
            current=Path('/proc')/str(pid)/'root'/MODULE[1:]
            actual=g.sha(current)
            g.need(actual==expected and cfg['dies'][rank]==worker['die'],('connector from worker namespace',role,rank))
            ranks.append(dict(rank=rank,pid=pid,physical_die=worker['die'],sha256=actual))
        g.need(sorted(r['rank'] for r in ranks)==list(range(8)),'missing connector rank')
        roles[role]=dict(cid=cid,bind=bind,ranks=ranks)
    g.save(path,dict(utc=g.now(),cids=[p[2],d[2]],roles=roles))


def archive_original():
    from report_campaign import render,csv_text,write
    root=g.ROOT
    dest=root/'ORIGINAL-STACK.md'
    if dest.is_file():
        return
    g.need(not (version(root)/'transition.json').exists(),'freeze the original before switching versions')
    render(root)
    with (root/'comparison.csv').open() as stream:
        rows=[r for r in csv.DictReader(stream)
              if r['PD'] in ('1','2') and r.get('evidence') and (root/r['evidence']/'summary.json').is_file()]
    with (root/'formal-rounds.csv').open() as stream:
        rounds=[r for r in csv.DictReader(stream) if r['PD'] in ('1','2')]
    base={(r['PD'],r['C']) for r in rows if r.get('target_tok_s')}
    g.need(len(base)==9 and all(any(r['PD']=='2' and r['C']==c and r.get('failed') for r in rows)
                              for c in ('16','32','64')),'missing original four-fix results')
    out=['# 原四补丁整块连接器的实测与故障','',
         '原栈和修复版都保留独立 CID、请求、引擎日志和传输证据。表内只列原栈实际开始的并发档。','',
         '| 配置 | C | Target tok/s | 同档混部 tok/s | TTFT P95 s | 请求 P95 s | 失败请求 | 已证实登记错误且无 D 末 token | 状态 |',
         '|---|---:|---:|---:|---:|---:|---:|---:|---|']
    for r in rows:
        def metric(k):return f"{float(r[k]):.2f}" if r.get(k) else '—'
        out.append(f"| PD-{r['PD']} | {r['C']} | {metric('target_tok_s')} | {metric('reference_tok_s')} | {metric('ttft_p95_s')} | {metric('request_p95_s')} | {r.get('failed') or '0'} | {r.get('same_path_with_tracker_error') or '0'} | [{r['status']}]({r['evidence']}/) |")
    out+=['','原栈 C128 的后续 K5 配对在准入阶段结束，该配对没有正式并发轮次。[C16 现场与离线重放](incidents/PD-2-C16/RESULT.md) · [原栈全部指标](original-stack-points.csv) · [原栈有效轮次](original-stack-rounds.csv)']
    write(root/'original-stack-points.csv',csv_text(rows))
    write(root/'original-stack-rounds.csv',csv_text(rounds))
    write(dest,'\n'.join(out)+'\n')


def transition():
    """End only the known idle, pre-load worker. Its parent owns release and recovery."""
    from engine_watch import get
    g.volume()
    g.need(g.sha(g.ROOT/'mooncake_seeded.py')==ORIGINAL_SHA and
           g.sha(version(g.ROOT)/'mooncake_seeded.py')==REPAIRED_SHA,'repair source identity')
    tag='t7b03pd02r128-split'
    p,d=get(tag+'-p8192'),get(tag+'-dk5')
    case=g.ROOT/(tag+'-p8192-dk5')
    gate=g.read(case/'accept/review-needed.json')
    g.need(gate['cids']==[p[2],d[2]] and not (case/'accept/semantic-review.json').exists() and
           not (case/'1024x256').exists(),'original worker no longer waiting at its pre-load gate')
    g.need(set(g.deployments())=={p[2],d[2]} and not g.orig()['State']['Running'],'ownership at handover')
    idle={r[1]['role']:g.idle(r[1]['port'],r[1]['name']) for r in (p,d)}
    archive_original()
    worker_args=[str(g.ROOT/'matrix_run.py'),'one','3']
    processes=[]
    for path in Path('/proc').glob('[0-9]*'):
        try:
            args=(path/'cmdline').read_bytes().decode(errors='replace').rstrip('\0').split('\0')
            if args[-3:]==worker_args and (path/'cwd').resolve()==g.ROOT:
                processes.append(path)
        except (OSError,ValueError):
            continue
    g.need(len(processes)==1,'exactly one owned measurement worker is required')
    proc=processes[0]
    pid=int(proc.name)
    fd=os.pidfd_open(pid)
    try:
        parent=int(next(l for l in (proc/'status').read_text().splitlines() if l.startswith('PPid:')).split()[1])
        parent_args=(Path('/proc')/str(parent)/'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
        g.need(parent_args[-1:]==[str(g.ROOT/'matrix_run.py').encode()] and
               (proc/'task'/proc.name/'children').read_text().strip()=='' and
               not (case/'accept/semantic-review.json').exists(),'worker or parent changed')
        g.save(version(g.ROOT)/'transition.json',dict(utc=g.now(),authorization='保留原栈故障，新增修复版本，重新准入并做匹配复测',
               original_sha256=ORIGINAL_SHA, repaired_D_sha256=REPAIRED_SHA,
               prior_completed_and_failed='ORIGINAL-STACK.md',parent_pid=parent,worker_pid=pid,
               stopped_at=str(case.relative_to(g.ROOT))+'/accept/review-needed.json',idle=idle,cids=[p[2],d[2]],
               reason='original C128 K5 was idle before load; supervisor releases both CIDs before starting the separate repair'))
        signal.pidfd_send_signal(fd,signal.SIGTERM)
    finally:
        os.close(fd)


def fixed_config(number):
    from matrix_run import config
    cfg=config(number)
    g.need(cfg['transport']=='whole-block','registration fix is specific to whole-block receive')
    tag=f't7b03fixpd{number:02}'
    cfg.update(tag=tag,variant=VARIANT,directory=f"{tag}-{cfg['layout']}-p{cfg['p_budget']}-d{cfg['d_mode']}",
               connector_sha256={'P':ORIGINAL_SHA,'D':REPAIRED_SHA},
               host_driver_sha256={f.name:g.sha(f) for f in g.ROOT.glob('*.py')})
    path=version(g.ROOT)/f'PD-{number}-config.json'
    if path.is_file():
        saved=g.read(path)
        g.need(all(saved[k]==cfg[k] for k in ('directory','selection','levels','connector_sha256')),'repair config changed')
        return saved
    g.save(path,cfg)
    return cfg


def regression():
    from matrix_run import cleanup
    from run_pd import run
    folder=version(g.ROOT)
    if (folder/'regression-pass.json').is_file():return
    tag='t7b03fixpdreg'
    case=g.ROOT/(tag+'-split-p8192-dk5')
    try:
        run('split',8192,'k5',[(1024,[16,32])],tag,'whole-block')
        proof={}
        for c in (16,32):
            point=case/'1024x256'/f'C{c}'
            valid=g.read(point/'valid.json')
            g.need((point/'hash-off.json').is_file(),'regression needs the no-hash pressure path')
            with gzip.open(point.parent/(point.name+'-D.log.gz'),'rt',errors='replace') as stream:
                errors=sum('finish req not in reqs to process' in line for line in stream)
            g.need(errors==0,('registration-order regression reproduced',c,errors))
            s=g.read(point/'summary.json')
            proof[str(c)]=dict(path=str(point.relative_to(g.ROOT)),tok_s=valid['target_tok_s'],tracker_errors=errors,
                               repeats=[dict(window_s=r['steady']['common_inner_s'],success=r['steady']['inner_successful'],
                                             drained_success=r['drained_all']['successful'],failed=r['drained_all']['failed'])
                                        for r in s['repeats']])
        g.save(folder/'regression-pass.json',dict(utc=g.now(),source=REPAIRED_SHA,cases=proof,
               cids=g.read(case/'accept/pass.json')['cids']))
    except Exception:
        g.append(folder/'regression-errors.jsonl',dict(utc=g.now(),trace=traceback.format_exc()))
        raise
    finally:
        cleanup()
        g.snapshot(folder/'regression-released.jsonl',expected_original=False)


def fixed_formal(number):
    from attempts import formal
    from matrix_run import cleanup
    cfg=fixed_config(number)
    folder=version(g.ROOT)
    g.need((folder/'regression-pass.json').is_file(),'K5 C16/C32 regression evidence missing')
    print(g.now(),'repaired PD-'+str(number),cfg['directory'],flush=True)
    try:
        ok=formal(cfg)
        if not ok:
            g.save(folder/f'PD-{number}-incident.json',dict(utc=g.now(),config=number,book='point-attempts/'+VARIANT+f'/PD-{number}'))
        return ok
    finally:
        cleanup()
        g.snapshot(folder/f'PD-{number}-released.jsonl',expected_original=False)


if __name__=='__main__':
    import sys
    if sys.argv[1:]!=['transition']:raise SystemExit('expected transition')
    transition()
