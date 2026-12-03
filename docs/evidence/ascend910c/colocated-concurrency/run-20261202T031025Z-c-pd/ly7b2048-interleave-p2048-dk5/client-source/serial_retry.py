"""Retry a specific zero-request readiness interruption during an already verified empty transition."""
import gzip
import json
import os
import subprocess
import sys
import shutil

import site_guard as g
from engine_watch import get, stop


def invoke(script,args,logpath):
    with logpath.open('x') as log:
        return subprocess.run([sys.executable,'-Bu',str(g.ROOT/script),*args],cwd=g.ROOT,
                              stdout=log,stderr=subprocess.STDOUT).returncode


def maybe(layout,budget,mode,tag):
    if (layout,budget,mode,tag)!=('split','8192','spec0','ly7b8192'):
        return
    evidence=g.ROOT/'serial-retry-window07-split-k5'
    if (evidence/'complete.json').is_file():
        return
    g.volume()
    g.need(not evidence.exists(),'partial serial recovery requires review')
    evidence.mkdir()
    interrupted=g.ROOT/'t7b8192-split-p8192-dk5'
    old,old_cfg,old_cid=get('t7b8192-split-dk5')
    marker=g.read(interrupted/'isolated-failure.json')
    repair=g.read(g.ROOT/'k5-counter-observation-repair.json')
    g.need(old_cid==repair['registered_cid'] and not g.inspect(old_cid)['State']['Running']
           and not (interrupted/'accept').exists(),'previous request/decoder state differs')
    logs=gzip.open(old/'engine.log.gz','rt',errors='replace').read()
    g.need(repair['matched_native_server_log'] in logs and '127.0.0.1:48566' in marker['last_error'],
           'previous idle interruption cannot be bound to the recorded metrics connection')
    with (old/'diagnostic-counter-samples.jsonl').open() as records:
        samples=[json.loads(line) for line in records if line.strip()]
    g.need(samples[-1].get('role_stopped') and samples[-1]['cid']==old_cid and
           all(row['values']['generation_tokens_total']==0 for row in samples if 'values' in row),
           'prior sampler still active or model counters advanced')
    g.snapshot(evidence/'preflight.jsonl',range(16),check_idle=True,expected_original=False)
    g.need(not g.deployments() and not g.run('docker','ps','-q','--no-trunc'),'unexpected running containers during serial recovery')
    args=['split','8192','k5','t7b8192-r1','whole-block']
    plabel='t7b8192-r1-split-p8192';dlabel='t7b8192-r1-split-dk5'
    case=plabel+'-dk5'
    g.need(not (g.ROOT/case).exists(),'serial recovery already deployed')
    logname='t7b8192-r1-split-k5.log'
    g.save(evidence/'intent.json',dict(utc=g.now(),pid=os.getpid(),previous=interrupted.name,previous_cid=old_cid,
           corrected_case=case,prefill=plabel,decode=dlabel,source_sha256=g.sha(__file__),
           client_sha256=g.sha(g.ROOT/'run_pd.py'),counter_sha256=g.sha(g.ROOT/'k5_diagnostic_counters.py')))
    rc=None
    try:
        rc=invoke('run_pd.py',args,g.ROOT/logname)
        if rc:
            audit=invoke('inspect_owned_failure.py',[case,plabel,logname],g.ROOT/(case+'-after-error.log'))
            if audit:
                raise RuntimeError('ResourceDrift or unverified ownership after serial recovery; restore the original service')
    finally:
        for label in (dlabel,plabel):
            p=g.ROOT/('deploy-'+label)/'runtime/container.cid'
            if p.exists():
                _,_,cid=get(label)
                if g.inspect(cid)['State']['Running']:stop(label)
                source=p.parents[1]/'runtime/workspace/pd-audit'
                if source.is_dir():shutil.copytree(source,p.parents[1]/'telemetry',dirs_exist_ok=True)
    g.snapshot(evidence/'returned-empty-site.jsonl',range(16),check_idle=True,expected_original=False)
    g.save(evidence/'complete.json',dict(utc=g.now(),case=case,return_code=rc,
           formal_complete=(g.ROOT/case/'complete.json').is_file(),isolated_failure=(g.ROOT/case/'isolated-failure.json').is_file()))
