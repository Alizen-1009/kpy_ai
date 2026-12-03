"""Continue A from its validated single SPEC0, then run B and C in sequence."""
import os
import subprocess
import sys
import time
import traceback
import site_guard as g
from drain_devices import wait
from launch_arm import launch
from run_sweep import attest,get,sweep,stop
from original_service import park,restore
from long_oracle import collect

def main():
    os.umask(0o077)
    work=g.ROOT/"resume-a02"
    g.need((g.ROOT/"single-spec0/complete.json").is_file(),"single SPEC0 incomplete")
    g.need((g.ROOT/"deploy-s0-single/monolithic-oracle/4096-0-response.json").is_file(),"long monolithic oracle missing")
    g.need((g.ROOT/"deploy-k5-left/preflight.jsonl").is_file() and not (g.ROOT/"deploy-k5-left/runtime/container.cid").exists(),
           "first K5 deployment unexpectedly acquired hardware")
    all_points=[1,2,4,8,16,32,64,128,256]
    try:
        for _ in range(120):
            if (g.ROOT/"deploy-k5-left2/runtime/container.cid").is_file():
                left=get("k5-left2")
                if g.inspect(left[2])["State"]["Running"]:break
            time.sleep(2)
        else:raise RuntimeError("retry K5 deployment did not start")
        sweep("single-k5",["k5-left2"],True,[1,32,64])
        collect("k5-left2")
        park()
        wait(g.ORIG,range(8,16),g.ROOT/"original-hbm-release")
        launch("k5-right","k5","right",False)
        sweep("dual-k5",["k5-left2","k5-right"],False,all_points)
        stop("k5-right")
        stop("k5-left2")
        launch("s0-left","spec0","left",False)
        attest(get("s0-left"),[],False)
        launch("s0-right","spec0","right",False)
        sweep("dual-spec0",["s0-left","s0-right"],False,all_points)
        stop("s0-right")
        stop("s0-left")
        g.save(g.ROOT/"A-measurement-complete.json",{"utc":g.now(),"next":"hardware interconnect then full-model PD"})
    except BaseException:
        g.save(work/"failed.txt",traceback.format_exc())
        for f in sorted(g.ROOT.glob("deploy-*/runtime/container.cid")):
            label=f.parents[1].name[7:]
            try:stop(label)
            except BaseException:g.append(work/"cleanup-errors.jsonl",{"utc":g.now(),"label":label,"error":traceback.format_exc()})
        if (g.ROOT/"park-intent.json").exists() and not g.orig()["State"]["Running"]:
            restore(g.ROOT/"resume-a02-original-restore")
        raise
    with (work/"post-a.log").open("x") as f:
        subprocess.run([sys.executable,"-Bu","drive_after_a_all.py"],cwd=g.ROOT,stdout=f,stderr=subprocess.STDOUT,check=True)

if __name__=="__main__":main()
