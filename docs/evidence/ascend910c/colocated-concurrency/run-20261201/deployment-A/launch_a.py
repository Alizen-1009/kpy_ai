"""On 910c: run once inside newly created runs_yh/colocated-a-20261201, after check_engram.py. No cleanup/stop path."""
import datetime, hashlib, json, os, re, shutil, socket, struct, subprocess, sys
from pathlib import Path
R=Path(__file__).resolve().parent
B=Path('/root/syf/data_yf/yuhao_vllm_ascend_repro_yh'); SRC=B/'deployment_graph_yh'; NEW=R/'deployment'; M=B/'model'
RID='colocated-a-20261201'; NAME='colocated-a'; IMG='sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef'; OLD='7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db'
DOC=Path('docs/evidence/ascend910c/vllm-reproduction'); MAP=DOC/'launch/runtime-map.json'; REP=DOC/'image/runtime/runtime_report-vision1.json'; MAN=DOC/'p0-asset-inventory/public/model-files.json'; REC=B/'logs/recovery-3-20261121T200226Z'; VER=REC/'verified_report.json'; REA=REC/'reassembly.json'; SCRIPTS=Path('scripts/vllm_ascend_repro')
run=lambda *a: subprocess.check_output(list(map(str,a)),text=True).strip()
hashf=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
load=lambda p:json.loads(p.read_text())
def check(test,reason):
    if not test: raise RuntimeError(reason)
def save(n,x): (R/n).write_text((x if isinstance(x,str) else json.dumps(x,indent=2,ensure_ascii=False))+'\n')
def replace1(s,a,b): check(s.count(a)==1,'launcher source drift: '+a); return s.replace(a,b)
def main():
    os.umask(0o077); check(R==B/'runs_yh'/RID and R.resolve()==R,'foreign run'); check(not NEW.exists() and not (R/'runtime').exists(),'no overwrite or restart')
    mount=run('findmnt','-n','-T',R,'-o','TARGET,FSTYPE,OPTIONS'); check(mount.split()[:2]==['/root/syf/data_yf','xfs'] and 'rw' in mount.split()[2].split(',') and R.stat().st_dev==Path('/dev/disk/by-uuid/3200034b-d91e-41a7-955c-a8382e4dd1b8').stat().st_rdev,'restored rw mount not present')
    check(shutil.disk_usage(R).free>100*1024**3,'data space'); check(int(re.search(r'MemAvailable:\s+(\d+)',Path('/proc/meminfo').read_text())[1])>768*1024**2,'host RAM before A <768GiB')
    old=run('docker','inspect','-f','{{.Id}} {{.State.Status}} {{.Image}}',OLD); check(old==f'{OLD} exited {IMG}','old container state changed (left untouched)')
    image=run('docker','image','inspect','-f','{{.Id}} {{.Architecture}} {{json .RepoDigests}}',IMG); check(image.startswith(IMG+' arm64 '),'image mismatch'); check(not run('docker','ps','-aq','--filter','label=run_id='+RID),'run label collision')
    for port in [18561,28561]:
        check(not run('ss','-H','-lnt','sport','=',':'+str(port)),f'port {port} in use')
        with socket.socket() as s: s.bind(('127.0.0.1',port))
    save('preflight.txt','\n'.join([datetime.datetime.now(datetime.timezone.utc).isoformat(),mount,'old='+old,image,run('df','-h',R,run('docker','info','-f','{{.DockerRootDir}}'),'/'),run('free','-b'),run('lscpu','-e=NODE','--unique') if False else run('numactl','--hardware') if shutil.which('numactl') else 'numactl unavailable',run('npu-smi','info')]))
    pins={MAP:'ef80cda70de44b592dec74857fb1b2bfd1cdd2ee956668bd3ae0986a4e5db417',REP:'7ad89a599571a88b87cdbf82be157bdc7212959ffe4b17dffccfae547351bd7f',MAN:'62e252b4a6d8eb23a89b0f2af65960d564711230bb1aba8b788e8936d5ed927c',SCRIPTS/'launch.py':'55f6dfaa467be07a29cbebb28d7453e7a61c272dd3a830af7096d63206199a78',SCRIPTS/'container_gate.py':'233e00a11121c123f664124d1e175d6433188d2d2e453db7be4429e9d79757d3',SCRIPTS/'reassemble_engram.py':'2424871224413ce712a60758d5fb75d9afb2dc829189cf476775a0a4bf53201f',SCRIPTS/'download_assets.py':'32a59ee9f1a77d6680fd8d02c5c3df27de472c51984661692859729cc40e9d68'}
    for path,want in pins.items(): check(hashf(SRC/path)==want,'drift: '+str(path))
    check(hashf(VER)=='2d92248932b76745a00cd6e737f2fca3ead311e751ce5c0e08aa4ac34ed43878' and hashf(REA)=='e5aca8bae1665cd54622812a5b8ec62a62fa059ad17dab89d3175f3f33d06d64','historical reports drift')
    current=[json.loads(x) for x in (R/'fresh-engram.jsonl').read_text().splitlines()]; check(len(current)==2 and all(i['actual_sha256']==e['sha256'] and i['bytes']==e['bytes'] and i['path']==e['path'] for i,e in zip(current,load(REA))),'await verified assembled Engram')
    rows=load(SRC/MAN); check(len(rows)==120,'manifest'); verified_metadata={}
    for row in rows:
        p=M/row['Path']; check(p.resolve()==p and p.stat().st_size==row['Size'],'changed size: '+row['Path']);
        if p.suffix=='.json' or p.name=='PARTS.sha256':
            sha=hashf(p); check(sha==row['Sha256'],'metadata drift: '+row['Path']); verified_metadata[row['Path']]=sha
    save('assets.json',dict(model=str(M),owner=load(M/'.vllm-ascend-assets-owner.json'),manifest_sha256=hashf(SRC/MAN),historical_full_hash_report_sha256=hashf(VER),fresh_size_checked=len(rows),current_metadata_hashes=verified_metadata,assembled=current))
    shutil.copytree(SRC,NEW); mapping=load(NEW/MAP); env=mapping['environment_whitelist']; check({k:env[k] for k in ('SPEC','PREFIX','GRAPH','MAX_SEQS','CAPTURE_SIZES','MAX_LEN','BAT_TOKENS')}==dict(SPEC='0',PREFIX='0',GRAPH='1',MAX_SEQS='1',CAPTURE_SIZES='1',MAX_LEN='8192',BAT_TOKENS='8192'),'not SPEC0 baseline'); check(len([m for m in mapping['mounts'] if m['selected']])==11,'mount set changed')
    env.update(MAX_SEQS='32',VLLM_HOST_IP='127.0.0.1',VLLM_PORT='28561',XDG_CACHE_HOME='/workspace/cache',VLLM_CACHE_ROOT='/workspace/cache/vllm',TORCHINDUCTOR_CACHE_DIR='/workspace/cache/torchinductor',TRITON_CACHE_DIR='/workspace/cache/triton',HF_HUB_OFFLINE='1'); mapping['scope']='A: SPEC0 historical GRAPH1 size 1; scheduler max-seqs 32'; (NEW/MAP).write_text(json.dumps(mapping,indent=2)); save('runtime-map.json',mapping)
    rep=load(NEW/REP); check(rep['runtime_map_sha256']==pins[MAP],'old report map drift'); rep['runtime_map_sha256']=hashf(NEW/MAP); rep['colocated_scope']='Inherited API checks; not new runtime or performance certification'; (NEW/REP).write_text(json.dumps(rep,indent=2))
    launcher=NEW/SCRIPTS/'launch.py'; s=launcher.read_text(); s=replace1(s,'SERVED_NAME=args.run_id',"SERVED_NAME='colocated-a'"); s=replace1(s,"'docker','create','--label'","'docker','create','--name','yuhao-colocated-a-20261201','--label','replica=A','--label','experiment=colocated-concurrency','--label'"); launcher.write_text(s)
    args=['python3','-B',str(launcher),'--execute','--run-dir',str(R/'runtime'),'--model',str(M),'--payload-dir',str(B/'payload/p1-20261121T203514Z-4f842308'),'--image-id',IMG,'--run-id',RID,'--port','18561','--manifest',str(NEW/MAN),'--verified-report',str(VER),'--reassembly-report',str(REA),'--runtime-report',str(NEW/REP)]; save('launcher-argv.json',args)
    save('launcher-pins.json',dict(original={str(p):v for p,v in pins.items()},actual_launcher=hashf(launcher),actual_map=hashf(NEW/MAP),actual_report=hashf(NEW/REP)))
    with (R/'launch.log').open('x') as log: subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,check=True)
    cid=(R/'runtime/container.cid').read_text().strip(); check(re.fullmatch('[a-f0-9]{64}',cid) and cid!=OLD,'not a new full CID'); save('container.cid',cid); print('Started A: '+cid,flush=True)
if __name__=='__main__': main()
