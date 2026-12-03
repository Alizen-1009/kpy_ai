"""Wait for a verified original-service recovery and open one serial, independently named window."""
import os,re,subprocess,sys,time
from pathlib import Path
import site_guard as g

def main():
    tag,previous_name=sys.argv[1:]
    g.need(re.fullmatch(r'pd-window[0-9]{2}',tag) and re.fullmatch(r'pd-window[0-9]{2}-original-restored',previous_name),'invalid window identity')
    g.volume()
    previous=g.ROOT/previous_name
    c=g.ROOT.with_name(g.ROOT.name.replace('-a-patched','-c-pd'))
    end=time.monotonic()+45*60
    while not (previous/'complete.json').is_file():
        if time.monotonic()>end:raise TimeoutError('previous original recovery unresolved')
        time.sleep(10)
    g.volume()
    g.need(not (g.ROOT/tag).exists(),'window already created')
    expected={'engram_history.py':'904ceddefe416db4206cf1246e97b2ac51b275724f7752ae866f088d4f64695e',
              'model_runner_history.py':'9ea4fb6de70b2b1085b54527ee0ab7bd6688e880e53f5cff95879b0f4237bb45',
              'ngram_boundary.py':'a17ad0347701627892e5220e27cc81e71082e79b4eaf3769604a1131db565698'}
    for name,digest in expected.items():g.need(g.sha(c/name)==digest,('candidate overlay changed',name))
    os.execv(sys.executable,[sys.executable,'-Bu',str(g.ROOT/'continue_after_cache.py'),tag,previous_name])

if __name__=='__main__':
    os.umask(0o077)
    main()
