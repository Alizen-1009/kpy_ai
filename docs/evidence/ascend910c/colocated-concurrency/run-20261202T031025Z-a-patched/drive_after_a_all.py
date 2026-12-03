"""Run B and both real C transport protocols within the original maintenance window."""
import os
import time
import traceback
import site_guard as g
from drive_after_a import B,C,run,clean_role,restore

def interconnect():
    run(B,"launch_micro.py",["trial01"],"trial01-driver.log")
    run(B,"measure_request_cache.py",["bytes01"],"bytes01-driver.log")
    run(B,"report.py",[],"summary-initial.log")
    run(B,"transfer_bound.py",[],"bound.log")
    run(B,"report.py",[],"summary-final.log")
    import csv
    with (B/"links.csv").open() as f: links=list(csv.DictReader(f))
    with (B/"hbm.csv").open() as f: hbm=list(csv.DictReader(f))
    g.need(len(links)==29*7*3*3 and len(hbm)==16*3*3,("B coverage",len(links),len(hbm)))
    selected=g.read(B/"attempt-counts.json")["measurement_trial"]
    g.save(B/"B-measurement-complete.json",{"utc":g.now(),"validated_link_configs":len(links),"validated_hbm_configs":len(hbm),
           "measurement_trial":selected,"protocol_id":g.read(B/selected/"protocol.json")["id"],
           "request_cache":g.read(B/"B-cache-complete.json")["directory"]})

def pd(strategy,generation=1):
    for budget in (8192,2048):
        tag=("t" if strategy=="whole-block" else "ly")+str(generation)+"b"+str(budget)
        for layout in ("split","interleave"):
            for mode in ("spec0","k5"):
                scenario=f"{tag}-{layout}-{mode}"
                run(C,"run_pd.py",[layout,str(budget),mode,tag,strategy],scenario+".log")
                clean_role(C/f"deploy-{tag}-{layout}-d{mode}/runtime/container.cid")
            clean_role(C/f"deploy-{tag}-{layout}-p{budget}/runtime/container.cid")
    g.save(C/(strategy+"-complete.json"),{"utc":g.now(),"strategy":strategy})

def main():
    os.umask(0o077)
    while not (g.ROOT/"A-measurement-complete.json").is_file():
        if (g.ROOT/"drive-error.txt").is_file():raise SystemExit("A stopped before B")
        time.sleep(15)
    g.volume()
    g.need(not g.orig()["State"]["Running"] and (g.ROOT/"parked-by-run.json").exists(),"original outside verified maintenance window")
    stage=B
    try:
        interconnect()
        stage=C
        for strategy in ("whole-block","layerwise"):pd(strategy)
        g.save(C/"C-measurement-complete.json",{"utc":g.now()})
    except BaseException:
        g.save(stage/"stage-driver-error.txt",traceback.format_exc())
        raise
    finally:
        for folder in (B,C):
            for path in sorted(folder.glob("deploy-*/runtime/container.cid")):
                try:clean_role(path)
                except BaseException:g.append(folder/"cleanup-errors.jsonl",{"utc":g.now(),"error":traceback.format_exc()})
        restore(g.ROOT/"original-restored")

if __name__=="__main__":main()
