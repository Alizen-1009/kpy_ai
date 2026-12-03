"""Complete B and open a separately attested C maintenance window after the original's verified restart."""
import csv
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
import site_guard as g
from drive_after_a import B,C,clean_role,run
from drive_after_a_all import pd
from original_service import bindings,restore
from drain_devices import wait

def seal_hardware(tag):
    g.need((B/'B-cache-complete.json').is_file(),'no successful model cache probe')
    if (B/'B-measurement-complete.json').is_file():return
    run(B,'report.py',[],f'{tag}-before-bound.log')
    run(B,'transfer_bound.py',[],f'{tag}-bound.log')
    run(B,'report.py',[],f'{tag}-final-summary.log')
    counts=g.read(B/'attempt-counts.json')
    chosen=counts['measurement_trial']
    bounds=list(csv.DictReader((B/'transfer-bound.csv').open()))
    g.need(counts['valid_link_configs']==1827 and counts['valid_hbm_configs']==144 and len(bounds)==15,
           ('incomplete physical results',counts,len(bounds)))
    g.save(B/'B-measurement-complete.json',dict(utc=g.now(),measurement_trial=chosen,protocol_id=g.read(B/chosen/'protocol.json')['id'],
           validated_link_configs=1827,validated_hbm_configs=144,cache_bounds=len(bounds),request_cache=g.read(B/'B-cache-complete.json')['directory']))

def park_current(work,previous):
    restored=g.read(previous/'complete.json')
    prior=g.read(previous/'restarted.json')
    identity=prior['State']
    expected=dict(cid=g.ORIG,started=identity['StartedAt'],pid=identity['Pid'],metrics=restored['idle'][-1]['metrics'])
    g.need(restored['cid']==prior['Id']==g.ORIG and restored['calibration_output_delta']==512 and restored['calibration_prompt_delta']==2048,
           'previous restoration was not verified')
    g.snapshot(work/'before-park.jsonl',range(8),expected_original=True)
    original=g.orig()
    inputs=bindings(original)
    idle=g.idle(18561,'colocated-a')
    g.need(g.original_signature()==expected and all(i['metrics']==expected['metrics'] for i in idle),
           'original changed since this experiment restored it')
    processes=g.run('ps','-eo','pid,comm,args')
    jobs=[l for l in processes.splitlines() if re.search(r'^\s*\d+\s+(python[\d.]*|bash)\s+.*(?:colocated_load\.py|run_colocated_stage\.sh)',l)]
    g.need(not jobs,('a load client is still running',jobs))
    g.save(work/'park-intent.json',dict(utc=g.now(),source_recovery=str(previous),original=g.summary(original),
           baseline=expected,idle=idle,restore=inputs,active_load_clients=jobs))
    g.need(g.original_signature()==expected and not g.run('ss','-Hnt','state','established','sport','=',':18561'),
           'original changed at shutdown gate')
    result=g.run('docker','stop','-t','45',g.ORIG,timeout=90)
    g.save(work/'stop-command.json',dict(utc=g.now(),argv=['docker','stop','-t','45',g.ORIG],stdout=result))
    stopped=g.orig()
    g.need(result==g.ORIG and not stopped['State']['Running'],'original shutdown was not confirmed')
    g.save(work/'parked.json',dict(utc=g.now(),argv=['docker','stop','-t','45',g.ORIG],stdout=result,original=g.summary(stopped)))
    wait(g.ORIG,range(8,16),work/'release')

def main():
    os.umask(0o077)
    tag,previous_name=sys.argv[1:3]
    g.need(re.fullmatch('pd-window[0-9]+',tag) and re.fullmatch('[a-z0-9-]+',previous_name),'wrong window/recovery name')
    g.volume()
    folder=g.ROOT/tag
    folder.mkdir()
    previous=g.ROOT/previous_name
    target=g.ROOT/(tag+'-original-restored')
    try:
        seal_hardware(tag)
        park_current(folder,previous)
        generation=int(tag.removeprefix('pd-window'))
        if generation>=4:
            if generation>=6:from matrix_independent import matrix
            else:from matrix_after_gate import matrix
            rejected=matrix(generation)
            g.need(not rejected,('numerical gate rejections',rejected))
        else:
            for strategy in ('whole-block','layerwise'):pd(strategy,generation)
        g.save(C/'C-measurement-complete.json',{'utc':g.now()})
    except BaseException:
        detail=traceback.format_exc()
        g.save(folder/'stage-error.txt',detail)
        if (folder/'parked.json').is_file():g.save(C/(tag+'-error.txt'),detail)
        raise
    finally:
        stop_result=folder/'stop-command.json'
        if (folder/'parked.json').is_file() or (stop_result.is_file() and g.read(stop_result)['stdout']==g.ORIG):
            for path in sorted(C.glob('deploy-*/runtime/container.cid')):
                try:clean_role(path)
                except BaseException:g.append(folder/'cleanup-errors.jsonl',{'utc':g.now(),'error':traceback.format_exc()})
            restore(target)

if __name__=='__main__':main()
