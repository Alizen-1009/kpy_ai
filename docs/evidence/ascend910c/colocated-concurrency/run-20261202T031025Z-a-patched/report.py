"""Tabulate only complete validated points from this run."""
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parent
groups={'single-spec0':(4,[1,32,64]),'single-k5':(4,[1,32,64]),'dual-spec0':(8,[1,2,4,8,16,32,64,128,256]),'dual-k5':(8,[1,2,4,8,16,32,64,128,256])}
def read(path): return json.loads(path.read_text())
def f(val,n=2):return '—' if val is None else f'{val:.{n}f}'
def report():
    rows=[]; attempts=[]; rounds=[]
    for group,(cards,points) in groups.items():
        labels=[p for path in [ROOT/group,*sorted(ROOT.glob(group+'-retry*'))] for p in path.glob('C*') if p.is_dir()]
        for p in labels:
            req=p/'requests.jsonl'
            if not req.exists():continue
            failures=Counter(); ok=0; timed_out=0; decode_errors=0
            for line in req.open():
                try: r=json.loads(line)
                except json.JSONDecodeError: decode_errors+=1;continue
                if r.get('error'): failures[r['error']]+=1
                else:ok+=1
                if 'timeout' in str(r.get('error','')).lower():timed_out+=1
            attempts.append(dict(group=group,path=str(p.relative_to(ROOT)),success=ok,failed=sum(failures.values()),timed_out=timed_out,partial_jsonl=decode_errors,errors=dict(failures)))
        for c in points:
            valid=[p for p in labels if p.name==f'C{c}' and (p/'valid.json').exists()]
            if not valid:continue
            if len(valid)!=1:raise ValueError(f'duplicate successful protocol {group} C{c}')
            p=valid[0];s=read(p/'summary.json');m=s['median'];counter=read(p/'valid.json')['draft_counters_by_round_endpoint']
            flat=[vals for rr in counter for vals in rr]
            n,proposed,accepted=[sum((r[ix] or 0) for r in flat) for ix in (0,1,2)]
            hbm=0;avail=None
            for line in p.with_suffix('.host.jsonl').open():
                sample=json.loads(line)
                if 'npu' not in sample:continue
                mem=sample['mem_kib']['MemAvailable']/1024**2
                avail=mem if avail is None else min(avail,mem)
                for die,mb in re.findall(r'^\|\s*[01]\s+(\d+)\s*\|\s*[a-fA-F0-9:.]+\s*\|\s*\d+\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*65536',sample['npu'],re.M):
                    if cards==8 or int(die)<8:hbm=max(hbm,int(mb))
            for rr,cv in zip(s['repeats'],counter):
                st=rr['steady']
                rounds.append(dict(group=group,C=c,repeat=rr['repeat'],source=st['source'],target_tok_s=st['tok_s'],generation_deltas=st['generation_deltas'],
                          inner_s=st.get('common_inner_s'),completed=st['completed']['successful'],draft_counters=cv,TTFT=st['completed']['success_ttft_s'],
                          elapsed=st['completed']['success_elapsed_s'],drained=rr['drained_all']['successful']))
            a=next(a for a in attempts if a['path']==str(p.relative_to(ROOT)))
            rows.append(dict(group=group,C=c,cards=cards,throughput=m['steady_tok_s'],per_card=m['steady_tok_s']/cards,eff_sameC=None,eff_equal_load=None,
                gain_vs_spec0=None,ttft50=m['success_ttft_s']['p50'],ttft95=m['success_ttft_s']['p95'],req50=m['success_elapsed_s']['p50'],
                req95=m['success_elapsed_s']['p95'],tpot_proxy95=m['mean_output_interval_proxy_s']['p95'],accepted=accepted,proposed=proposed,
                draft_rounds=n,accept_rate=accepted/proposed if proposed else None,accept_len=1+accepted/n if n else None,hbm_mib_max=hbm,
                host_available_gib_min=avail,successful=a['success'],failed=a['failed']))
    idx={(r['group'],r['C']):r['throughput'] for r in rows}
    for r in rows:
        placement,mode=r['group'].split('-'); c=r['C']
        if placement=='dual':
            if ('single-'+mode,c) in idx:r['eff_sameC']=r['throughput']/(2*idx['single-'+mode,c])
            if c%2==0 and ('single-'+mode,c//2) in idx:r['eff_equal_load']=r['throughput']/(2*idx['single-'+mode,c//2])
        if mode=='k5' and (placement+'-spec0',c) in idx:r['gain_vs_spec0']=r['throughput']/idx[placement+'-spec0',c]-1
    if rows:
        with (ROOT/'points.csv').open('w') as fobj:
            writer=csv.DictWriter(fobj,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    (ROOT/'rounds.json').write_text(json.dumps(rounds,indent=2)+'\n')
    (ROOT/'attempt-counts.json').write_text(json.dumps(attempts,indent=2,ensure_ascii=False)+'\n')
    deploy=[]
    for folder in sorted(ROOT.glob('deploy-*')):
        cfg=read(folder/'plan.json')
        cid=folder/'runtime/container.cid'
        failure=None
        if folder.name=='deploy-k5-left' and not cid.exists() and (ROOT/'drive-error.txt').is_file():
            failure={'kind':'preflight','raw':'drive-error.txt','reason':(ROOT/'drive-error.txt').read_text().strip().splitlines()[-1]}
        deploy.append(dict(folder=folder.name,mode=cfg['mode'],created_cid=cid.read_text().strip() if cid.exists() else None,
                           ready=(folder/'ready.json').is_file(),has_private_compile_evidence=(folder/'compiled.json').is_file(),failure=failure))
    (ROOT/'deployment-attempts.json').write_text(json.dumps(deploy,indent=2,ensure_ascii=False)+'\n')
    md=['# 910C 修复版单实例与双副本实测','',f'已验证 {len(rows)} / 24 个正式并发点。每点取三个服务端 target generation 增量内窗的速率中位数。','',
        '两种模式都用 TP8/EP8/DP1、PREFIX=0、8192 上下文与 batched token 预算、32 序列、单槽 target 图。K5 每轮提议 5 个 token，draft 显式 eager。输入 1024，输出 256。三轮各自须满 60 秒且有至少 2C 个内窗成功请求。逐请求、内窗和主机采样保存在各档子目录。','',
        '| 部署 | C | target tok/s | 每物理卡 | TTFT P50/P95 s | 请求 P50/P95 s | 接受率 / 接受长度 | 同全局 C 效率 | 同副本负载效率 | 成功/失败 |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for r in rows:
        pct=lambda x:'—' if x is None else f'{x*100:.2f}%'
        md.append(f"| {r['group']} | {r['C']} | {f(r['throughput'])} | {f(r['per_card'])} | {f(r['ttft50'])} / {f(r['ttft95'])} | {f(r['req50'])} / {f(r['req95'])} | {pct(r['accept_rate'])} / {f(r['accept_len'],3)} | {pct(r['eff_sameC'])} | {pct(r['eff_equal_load'])} | {r['successful']} / {r['failed']} |")
    pairs=[r for r in rows if r['gain_vs_spec0'] is not None]
    if pairs:
        md+=['','## 同并发配对结果','','| 部署 | C | SPEC0 target tok/s | K5 target tok/s | K5 吞吐变化 |',
             '|---|---:|---:|---:|---:|']
        for r in pairs:
            placement=r['group'].split('-')[0]
            md.append(f"| {placement} | {r['C']} | {idx[(placement+'-spec0',r['C'])]:.2f} | {r['throughput']:.2f} | {r['gain_vs_spec0']*100:+.2f}% |")
    md+=['','同全局 C 效率为 dual(C)/(2×single(C))。同副本负载效率为 dual(2c)/(2×single(c))，此时两个端点各承载 c 个在途请求。只用本次相同模式、同一语料和图配置下完整的分母。双副本的 C1 仅压第一个端点。每卡除以部署物理卡数。接受率为三轮 accepted/proposed，接受长度为 1+accepted/draft_rounds。','',
        '延迟取每轮稳态完成请求的分位数，再跨轮取中位数。每点计数含校准、预热、稳态及排空。points.csv 另列平均输出间隔代理的 P95、设备 HBM 采样峰值和主机 MemAvailable 采样低点。attempt-counts.json 包含中止尝试和请求错误。','']
    if any(d['failure'] for d in deploy):
        md+=['第一次 K5 部署在创建容器前被预检中止。刚刚停止的 SPEC0 已无 worker，当时 die 0 的 HBM 仍显示 57,652 MiB。恢复后 8 个 die 空闲占用为 2,875 至 3,121 MiB。重试使用全新副本和私有缓存。deployment-attempts.json 和 resume-a02 保留两次预检、恢复及后续验收证据。','']
    digest=lambda file:hashlib.sha256((ROOT/file).read_bytes()).hexdigest()
    md+=['## 副本、只读补丁与新编译产物','',
         f'补丁文件 SHA-256 为 `{digest("compressor_triton.fix.patch")}`，只读 Python 模块为 `{digest("compressor_triton.py")}`。各副本的 ready.json 记录每个 rank 的宿主 PID、物理 die、进程根目录内的模块路径和 SHA-256。compiled.json 记录私有缓存、新 IR 与 NPU 二进制。','',
         '| 副本 | 完整 CID | 物理 die | 模块匹配 rank | 新编译 IR |',
         '|---|---|---|---:|---:|']
    for item in deploy:
        if not item['ready']:continue
        folder=ROOT/item['folder']
        ready=read(folder/'ready.json')
        ranks=ready['rank_overlay']
        cid=ready['container']['Id']
        compiled=read(folder/'compiled.json') if item['has_private_compile_evidence'] else {}
        valid=sum(r['sha256']==digest('compressor_triton.py') for r in ranks)
        ir=sum(entry['patched_kernel_location'] and bool(entry['one_dimensional_patch_locs'])
               for entry in compiled.get('entries',[])) if compiled.get('cid')==cid and compiled.get('cache_initially_fresh') else 0
        md.append(f"| [{folder.name}]({folder.name}/ready.json) | `{cid}` | {','.join(str(r['die']) for r in ranks)} | {valid}/{len(ranks)} | [{ir}]({folder.name}/compiled.json) |")
    restored=[p for p in ROOT.glob('*original-restor*/complete.json') if isinstance(read(p).get('calibration_output_delta'),(int,float))]
    if restored:
        md+=['','## 原 A 恢复验收','']
        for path in sorted(restored):
            data=read(path)
            gauges=data['idle'][-1]['metrics']
            md.append(f"原 CID `{data['cid']}` 于 {data['utc']} 完成健康、模型与两条 1024/256 校准。服务端 prompt 增量 {data['calibration_prompt_delta']:.0f}，target 增量 {data['calibration_output_delta']:.0f}，复采的运行和等待请求分别为 {gauges['num_requests_running']:.0f} 与 {gauges['num_requests_waiting']:.0f}。[验收记录]({path.relative_to(ROOT)})")
    for parked in sorted(ROOT.glob('pd-window*/parked.json')):
        window=parked.parent.name
        recovered=ROOT/(window+'-original-restored')/'complete.json'
        entry=read(parked)
        md+=['',f"{window} 于 {entry['utc']} 再次核对上次恢复后的原 CID、PID、计数及连续空闲，并保留容器后让出整机。[本次切换证据]({window}/park-intent.json)"]
        if not recovered.is_file():md.append('本窗口的恢复验收仍待记录。')
    ledger=ROOT/'readonly-inputs-end.json'
    if ledger.is_file():
        old,new=read(ROOT/'readonly-inputs-initial.json'),read(ledger)
        if new!=old or any(v['mismatches'] for v in new['archived_manifests'].values()):
            raise ValueError('read-only source archive changed')
        count=len(new['files'])
        checked=sum(v['checked'] for v in new['archived_manifests'].values())
        md+=['','## 冻结输入复验','',
             f'实验前后核对了旧实验和固定语料的 {count} 个文件，路径、字节数、修改时间和 SHA-256 均一致。旧档的 {len(new["archived_manifests"])} 份原有清单共 {checked} 项全部匹配。[初检](readonly-inputs-initial.json) · [终检](readonly-inputs-end.json)']
    (ROOT/'RESULT.md').write_text('\n'.join(md))
if __name__=='__main__':report()
