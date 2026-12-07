"""Sequential site transitions with immutable identities and restart receipts."""
import argparse
import fcntl
import os
import sys
import time
import traceback
from pathlib import Path
import drain_devices
import engine_watch as ew
import measure_track
import original_service
import prepare_track
import report_longctx
import site_guard as g

def receipt(stage,**kw):
    g.append(g.ROOT/'workflow-events.jsonl',dict(utc=g.now(),stage=stage,**kw))
    print(g.now(),stage,flush=True)
def release(label):
    row=ew.get(label);d,cfg,cid=row
    if g.inspect(cid)['State']['Running']:ew.stop(label)
    if not (d/'release/complete.json').exists():
        if not (d/'engine.log.gz').exists():ew.save_gzip(d/'engine.log.gz',ew.log(cid))
        drain_devices.wait(cid,cfg['dies'],d/'release')
    receipt('released '+label,cid=cid,physical_dies=cfg['dies'])
def run(args):
    route=lambda t:g.ROOT/('track-'+t)/args.attempt
    if args.start=='B':
        if args.wait_a:
            while not (route('A')/'complete.json').exists():
                if (route('A')/'incident.jsonl').exists() or 'Traceback (most recent call last)' in (g.ROOT/'prepare-a.log').read_text():
                    raise RuntimeError('track A requires review before advancing')
                time.sleep(10)
        assert (route('A')/'complete.json').exists() or (route('A')/'terminal-state.json').exists(),'A result missing'
        report_longctx.render()
        release(args.a_label)
        if not (g.ROOT/'parked-by-run.json').exists():original_service.park()
        assert not g.orig()['State']['Running']
        drain_devices.wait(g.ORIG,range(8,16),g.ROOT/'original-release')
        pl,dl=[prepare_track.ROLES[k][0] for k in ('p','d')]
        receipt('deploying B')
        prepare_track.prepare('p');prepare_track.prepare('d')
        if not (route('B')/'complete.json').exists():
            check('B',[pl,dl],args.attempt)
        report_longctx.render()
        release(dl);release(pl)
    if args.start in ('B','C'):
        assert (route('B')/'complete.json').exists() or (route('B')/'terminal-state.json').exists(),'B result missing'
        assert not g.orig()['State']['Running'] and (g.ROOT/'parked-by-run.json').is_file()
        receipt('deploying C');prepare_track.prepare('c1');prepare_track.prepare('c2')
        labels=[prepare_track.ROLES[k][0] for k in ('c1','c2')]
        if not (route('C')/'complete.json').exists():check('C',labels,args.attempt)
        report_longctx.render()
        for label in reversed(labels):release(label)
    receipt('restoring original same CID')
    original_service.restore(g.ROOT/'original-restored')
    report_longctx.render()
    receipt('workflow complete',original=g.ORIG)

def check(track,labels,attempt):
    import subprocess
    logfile=g.ROOT/f'measure-{track.lower()}-{attempt}.log'
    with logfile.open('a') as outf:
        subprocess.run([sys.executable,'-Bu',str(g.ROOT/'measure_track.py'),track,*labels,'--attempt',attempt],stdin=subprocess.DEVNULL,stdout=outf,stderr=subprocess.STDOUT,check=True)
    receipt('finished '+track,attempt=attempt)

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--start',choices=['B','C','restore'],default='B')
    ap.add_argument('--wait-a',action='store_true');ap.add_argument('--attempt',default='initial');ap.add_argument('--a-label',default='lca-left')
    args=ap.parse_args();os.umask(0o077)
    with (g.ROOT/'workflow.lock').open('a') as lock:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:run(args)
        except BaseException:
            receipt('transition requires review',traceback=traceback.format_exc())
            raise
