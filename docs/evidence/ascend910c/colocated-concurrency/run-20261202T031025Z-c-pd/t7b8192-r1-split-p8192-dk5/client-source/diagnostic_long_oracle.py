"""Measure a genuine long correctness case after a primary output gate has rejected a scenario."""
from pd_requests import MonolithicMismatch,audit_case,reader
import site_guard as g
def measure(folder,p,d,oracle,protocol):
    base=folder/'4096x256'
    base.mkdir(exist_ok=True)
    out=base/'oracle'
    if (out/'4096-0').exists():return
    try:
        if protocol=='layerwise':
            from layer_accept import accepted
            accepted(out,p,d,oracle,['4096-0'])
        else:
            out.mkdir()
            for row in (p,d):(reader(row)/'verify-on').touch()
            try:audit_case(out,p,d,'4096-0',g.read(oracle/'4096-0-response.json'),g.read(oracle/'4096-0-request.json'))
            finally:
                for row in (p,d):(reader(row)/'verify-on').unlink(missing_ok=True)
    except MonolithicMismatch as exc:
        g.save(base/'diagnostic-verdict.json',dict(utc=g.now(),outcome='output divergence',case=str(exc)))
    else:g.save(base/'diagnostic-verdict.json',dict(utc=g.now(),outcome='exact output and verified transport'))
