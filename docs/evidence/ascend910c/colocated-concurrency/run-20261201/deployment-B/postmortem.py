"""Read-only post-exit observations; no exec/start/stop or generation. Store only B-specific runtime logs."""
from guard import *
import gzip, io, tarfile, time

def main():
    need(not (E/'postmortem.json').exists(),'one-shot postmortem');cid=(E/'container.cid').read_text().strip();d=ins(cid,'B');need(d['State']['Status']=='exited','B not stopped');s=state(CID,'A');ep=endpoint('A');time.sleep(3);ep2=endpoint('A');need(ep['metrics']==ep2['metrics'],'not quiescent');raw=run('npu-smi','info');npu=devices(raw);mt=http(18561,'/metrics');success=[l for l in mt.splitlines() if l.startswith('vllm:request_success_total{')];ports={str(p):run('ss','-lntpH','sport','=',':'+str(p)) for p in (18561,28561,18562,28562)};need(not ports['18562'] and not ports['28562'],'B port still busy')
    event=run('docker','events','--since','2026-12-01T07:26:50Z','--until','2026-12-01T07:28:00Z','--filter','container='+cid,'--format','{{.TimeNano}} {{.Action}} {{json .Actor.Attributes}}');kern=run('env','TZ=UTC','journalctl','-k','--since','2026-12-01 07:26:50','--until','2026-12-01 07:28:00','--no-pager');write(E/'fault-kernel-journal.txt','\n'.join(l for l in kern.splitlines() if '[ascend]' in l)+'\n');write(E/'fault-docker-events.txt',event+'\n')
    source=Path(d['GraphDriver']['Data']['UpperDir'])/'root/ascend/log';need(source.resolve()==source,'unexpected B overlay path');kernel=[];files=[]
    with tarfile.open(E/'B-cann-logs.tar.gz','x:gz') as tar:
        for p in sorted(source.rglob('*.log')):
            need(p.resolve()==p and p.is_file() and p.stat().st_size<3*1024**2,'foreign/oversized log');body=p.read_bytes();name=str(p.relative_to(source));info=tarfile.TarInfo(name);info.size=len(body);info.mtime=int(p.stat().st_mtime);tar.addfile(info,io.BytesIO(body));files.append({'path':name,'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body)})
            kernel.extend(l for l in body.decode(errors='replace').splitlines() if 'PrintErrorInfoForDavinciTask' in l and 'fault kernel_name=' in l)
    write(E/'fault-kernel-lines.txt','\n'.join(kernel)+'\n');src=Path('/proc/253522/root/vllm-workspace/vllm-ascend/vllm_ascend/ops/triton/compressor/compressor_triton.py');locations=[(i+1,l.strip()) for i,l in enumerate(src.read_text().splitlines()) if 'def _pool_kernel(' in l or '_pool_kernel[' in l];write(E/'postmortem.json',dict(utc=now(),a_state=s,a_endpoint=ep2,a_request_success_counter=success,B_state=d['State'],ports=ports,placement=npu,host_kib=host(),CANN_log_files=files,source_sha256=sha(src),source_locations=locations,source_path=str(src),note='source on A read-only through /proc; same frozen image and no compressor overlay. A symbol match is not proof of which call site/arguments caused the fault.'))
if __name__=='__main__':main()
