"""Rebuild B reports from recovered evidence only; a partial/missing level never enters the curve."""
import csv, datetime as dt, gzip, hashlib, json, pathlib, re, statistics
P=pathlib.Path(__file__).resolve().parent;D=P.parent/'deployment-B'; L=P/'B-measure-01'; CS=[1,2,4,8,16,32,64,128,256];G=1024**3
load=lambda p:json.loads(p.read_text()); median=statistics.median

def text(p):return p.read_text() if p.is_file() else ''
def ztext(p):
    if p.is_file():
        with gzip.open(p,'rt') as f:return f.read()
    return ''
def lines(s):
    for l in s.splitlines():
        try:yield json.loads(l)
        except ValueError:continue  # live snapshots may end in a partial record

def put(p,s):
    tmp=p.with_name(p.name+'.tmp-report');tmp.write_text(s+'\n');tmp.replace(p)
def savecsv(p,rows):
    if not rows:return
    with p.open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def tm(s):return dt.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
def num(x,n=2):return '—' if x is None else f'{x:.{n}f}'
def say(x,m):
    if not x:raise ValueError(m)
def report(final):
    st=text(L/'status.txt');ex=load(D/'exit.json') if final else {};cid=text(D/'container.cid').strip();pilot=load(P/'B-split-check/summary.json') if (P/'B-split-check/summary.json').is_file() else {};smo=load(D/'smoke-usage.json') if (D/'smoke-usage.json').exists() else {};pre=list(lines(text(D/'preflight.jsonl')));watch=list(lines(ztext(D/'watch.jsonl.gz')));host_min=min((r['host_kib']['MemAvailable']/1024**2 for r in watch),default=None);mempeak=lambda key:max((r[key]['memory']['max_usage_in_bytes']/G for r in watch if key in r),default=None);a_rows=list(csv.DictReader((P.parent/'sweep-A/rounds.csv').open()));a={c:median(float(r['tok_s']) for r in a_rows if r['stage']=='A-measure-01' and int(r['C'])==c and r['repeat_pass']=='True') for c in CS};pf=pre[-1] if pre else {};dreport=['# B 副本：部署与释放记录','',f'远端：`{cid or "尚无 CID 证据"}`。A 始终按完整 CID `ee58d19f7c16fe9f5af36ade0170b120d45efa7e9b4b7621e6e78492bc0ab7c3` 校验；不改 A。', '',f'部署前可用 / 启动门：**{num(pf.get("available",0)/G)} / {num(pf.get("required",0)/G)} GiB**（A 实测累计 cgroup 峰值向上取整 + 96 GiB；包含 A 的文件 cache，未以共享 cache 抵扣）。运行 guard 的 Host 可用下限为 96 GiB，同时要求 A PID、启动时间、健康、cgroup failcnt 与 OOM 状态不变。[逐次预检](preflight.jsonl) · [watchdog 采样](watch.jsonl.gz)。', '',f'B 与 A 复用相同的 arm64 镜像和只读权重、11 个只读补丁/启动脚本；分别用不同可写工作区、cache、IPC、/dev/shm 和容器私有 /tmp。B API 回环 18562，控制端口 28562，host 网络不是网络隔离。TP8/EP8/DP1、max_seqs=32、bat8192、SPEC0、PREFIX0；未启用 DP2 或 P/D 分离。A 已验过的大对象没有重新全量读取做哈希：[资产 inode、时间戳与 A 全量/Engram 哈希凭据](asset-identity.json)、[派生差异](launcher.diff)。', '',f'B 接口真实 1024/256 独立验收：**{"通过" if (D/"after-smoke.json").exists() else "未完成"}**。'+(f' 返回 `{smo["response"]["usage"]}`；[请求与响应](smoke-usage.json)。' if smo else ''),f'双端 C2 分流 pilot：**{pilot.get("status","未开始")}**；正式扫描见 [sweep-B](../sweep-B/RESULT.md)。','',f'全程已回收 {len(watch)} 个 host 样本；MemAvailable 采样最低 **{num(host_min)} GiB**。cgroup 累计峰值 A/B **{num(mempeak("A"))}/{num(mempeak("B"))} GiB**（含文件 cache；A 含之前运行）。']
    if (D/'ready-devices.json').is_file():dreport+=['','[实际 16-die / PID / rank 映射](ready-devices.json)，B 物理 0–3 / die 0–7；A 物理 4–7 / die 8–15。各 rank 的 HCCL world=8、本地/全局 rank、控制地址以及 KV / 图日志见 [startup-lines](startup-lines.txt)。[API 与控制端口归属](owned-listeners.txt) · [namespace 对比](namespaces.json) · [容器内可见设备与 shm](inside.txt)。']
    if final and (D/'postmortem.json').exists():
        pm=load(D/'postmortem.json');g=pm['a_endpoint']['metrics'];dreport+=['',f'B 每 rank 权重 37.43 GiB，rank 0 可用 KV 8.00 GiB；引擎报告 181,976 KV tokens，图捕获 10 s、0.27 GiB。全局 C16 首轮 warmup 时发生 [设备内核错误](../sweep-B/C16-INCIDENT.md)，B 自行退出，守护进程复核了完整 CID 与 owner。未重启。', '',f'最终交接 **{pm["utc"]}**：同一 A CID / PID {pm["a_state"]["pid"]}、health 200，running/waiting={g["num_requests_running"]:.0f}/{g["num_requests_waiting"]:.0f}、KV=0，连续两次一致；B `{pm["B_state"]["Status"]}`、OOMKilled=false，18562/28562 无监听，0–3 空闲。[独立排空复核](postmortem.json) · [退出时原始快照](exit.json)。']
    elif final:dreport+=['',f'守护进程结束 {ex["end"]}。B 的精确容器状态和 A 当时是否已排空请以 [exit.json](exit.json) 为准。']
    else:dreport+=['','**运行中快照；尚未声称排空、停止或完成。**']
    put(D/'RESULT.md','\n'.join(dreport));start={int(c):t for t,c in re.findall(r'(\S+) START measure C=(\d+)',st)};ends={int(c):(t,int(rc)) for t,rc,c in re.findall(r'(\S+) EXIT (\d+) C=(\d+)',st)};parts=re.split(r'(?m)^(20[0-9-]{8}T[0-9:]{8}Z)\n',ztext(L/'host-samples.log.gz'));hostframes=list(zip(parts[1::2],parts[2::2]));allrows=[];levels=[];resources=[];rows_by_c={};statefmt=[];fail_rows=[]
    for c in CS:
        folder=L/f'C{c}';summ=load(folder/'summary.json') if (folder/'summary.json').exists() else {};cfg=load(folder/'config.json') if (folder/'config.json').exists() else {};complete=summ.get('status')=='complete' and c in ends and ends[c][1]==0
        if not complete:
            statefmt.append((c,'未开始' if c not in start else ('未完成/失败' if final or c in ends else '运行中')))
            if summ:fail_rows.append(dict(C=c,error=summ.get('error'),repeats=[dict(repeat=r['repeat'],issues=r['issues'],drained=r.get('drained_all')) for r in summ.get('repeats',[])]))
            continue
        say(cfg['client_sha256']=='dd6d491277ef790e1fac85702111a35722b021cfe9f421717215ec724623de62' and cfg['corpus_uncompressed_sha256']=='fc9c2e990af07c4dc64f2a35805a8af8db82a3e032df4b2c70f4512e65354643' and [cfg[k] for k in ('seconds','request_timeout','drain_timeout','round_timeout','concurrency')]==[60,1200,1200,3600,c],('protocol',c));say(summ['calibration']['generation_deltas']==[512,512] and len(summ['repeats'])==3,'calibration/repeats');req=list(lines(ztext(folder/'requests.jsonl.gz')));mets=list(lines(ztext(folder/'metrics.jsonl.gz')));rr=[]
        for rep in summ['repeats']:
            s=rep['steady'];comp=s['completed'];eps=s['sampled_peaks_by_endpoint'];tag='repeat-'+str(rep['repeat']);rs=[r for r in req if r['run']==tag];ms=[m for m in mets if m['run']==tag];steadyms=[m for m in ms if m['phase'].startswith('steady')];counts=[sum(not r['error'] and r['endpoint']==i for r in rs) for i in (0,1)];el=s['end_s']-s['start_s'];delta=s['generation_deltas'];say(len(rs)==rep['drained_all']['attempted'] and all(not r['error'] and r['endpoint']==r['worker']%2 and r['http_status']==200 and r['finish_reason']=='length' and r['usage']['prompt_tokens']==1024 and r['usage']['completion_tokens']==256 for r in rs),'usage/route');say(rep['drained_generation_deltas']==[n*256 for n in counts] and not rep['issues'] and rep['peak_inflight']==rep['workers_warmed']==c and s['source']=='generation_counter' and s['inner_successful']>=2*c and s['common_inner_s']>=60 and abs(s['tok_s']-sum(delta)/el)<1e-8 and (delta[1]==0 if c==1 else min(delta)>0),'window/counters');row=dict(C=c,repeat=rep['repeat'],tok_s=s['tok_s'],per_card=s['tok_s']/8,B_over_A=s['tok_s']/a[c],ttft95=comp['success_ttft_s']['p95'],lat95=comp['success_elapsed_s']['p95'],ttft50=comp['success_ttft_s']['p50'],lat50=comp['success_elapsed_s']['p50'],req_s=comp['successful_req_s'],drained_tok_s=rep['drained_all']['usage_tok_s'],a_tok_s=delta[0]/el,b_tok_s=delta[1]/el,a_requests=counts[0],b_requests=counts[1],all_success=sum(counts),failed=rep['drained_all']['failed'],timeouts=rep['drained_all']['timed_out'],steady_ok=s['inner_successful'],common_s=s['common_inner_s'],warm_s=rep['warmup_s'],drain_s=rep['drain_s'],a_running=eps[0]['num_requests_running'],a_waiting=eps[0]['num_requests_waiting'],b_running=eps[1]['num_requests_running'],b_waiting=eps[1]['num_requests_waiting'],a_kv_pct=100*eps[0]['kv_cache_usage_perc'],b_kv_pct=100*eps[1]['kv_cache_usage_perc'],a_preempt=s['preemption_deltas'][0],b_preempt=s['preemption_deltas'][1],interval95=comp['mean_output_interval_proxy_s']['p95'],client_cpu_cores=(steadyms[-1]['client_cpu_s']-steadyms[0]['client_cpu_s'])/el,socket_peak=max(m['peak_client_sockets'] for m in ms),watchdog_lag_s=max(m['max_watchdog_tick_lag_s'] for m in ms));allrows.append(row);rr.append(row)
        def md(k):return median(r[k] for r in rr)
        agg=dict(C=c,tok_s=md('tok_s'),per_card=md('per_card'),A_solo=a[c],B_over_A=md('B_over_A'),ttft95=md('ttft95'),lat95=md('lat95'),a_tok_s=md('a_tok_s'),b_tok_s=md('b_tok_s'),a_ok=sum(r['a_requests'] for r in rr),b_ok=sum(r['b_requests'] for r in rr),failed=sum(r['failed'] for r in rr),timeouts=sum(r['timeouts'] for r in rr));levels.append(agg);rows_by_c[c]=agg;statefmt.append((c,'通过'));end=ends[c][0];samples=[b for t,b in hostframes if start[c]<=t<end];dies={i:[] for i in range(16)};ai={i:[] for i in range(16)}
        for b in samples:
            for di,act,used in re.findall(r'(?m)^\|\s+[01]\s+(\d+)\s+\|\s+[\da-fA-F:]+\.\d\s+\|\s+(\d+)\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*65536',b):dies[int(di)].append(int(used));ai[int(di)].append(int(act))
        ws=[r for r in watch if tm(start[c])<=tm(r['utc'])<tm(end)];resources.append(dict(C=c,npu_snapshots=len(samples),host_watch_samples=len(ws),host_min_gib=min((r['host_kib']['MemAvailable']/1024**2 for r in ws),default=None),**{f'{rep}_{k}_peak_gib':max((r[rep]['memory'][k]/G for r in ws if rep in r),default=None) for rep in 'AB' for k in ('total_rss','total_cache','usage_in_bytes')},**{k:max(r[k] for r in rr) for k in ('a_running','a_waiting','b_running','b_waiting','a_kv_pct','b_kv_pct','a_preempt','b_preempt')},**{f'die{i}_peak_MB':max(dies[i],default=None) for i in range(16)},**{f'die{i}_peak_AI_pct':max(ai[i],default=None) for i in range(16)}))
    savecsv(P/'rounds.csv',allrows);savecsv(P/'levels.csv',levels);savecsv(P/'resources.csv',resources);out=['# 全机 A+B 双副本：全局在途并发扫描','',('**正式九档通过；B 已按精确 CID 停止。**' if final and ex['complete'] and (ex.get('stop') or {}).get('after',{}).get('Status')=='exited' and len(levels)==9 else '**已结束但不完整；没有用缺失档估算吞吐。**' if final else '**运行中快照**，仅公布已结束并核对过原始请求、计数器和稳态边界的三轮中位数。'),'', '| 全局 C | 状态 | B 整机 tok/s | tok/s/物理卡 | B/A | TTFT P95 s | 请求 P95 s | 端点 A/B tok/s | 端点 A/B 成功 | 失败/超时 |','|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for c,status in statefmt:
        v=rows_by_c.get(c);partial='— | — | — | — | — | — | — | — |'
        if final and c in start and not v:
            partial_rows=[r for r in lines(ztext(L/f'C{c}/requests.jsonl.gz')) if r['run'].startswith('repeat-')];bad=[r for r in partial_rows if r['error']];partial='— | — | — | — | — | — | 无已核验终态成功 | '+f'{len(bad)} 已记录/{sum(r["error_type"]=="TimeoutError" for r in bad)} |'
        out.append((f'| {c} | {status} | '+(' | '.join(num(v[k]) for k in ('tok_s','per_card','B_over_A','ttft95','lat95'))+f' | {v["a_tok_s"]:.2f}/{v["b_tok_s"]:.2f} | {v["a_ok"]}/{v["b_ok"]} | {v["failed"]}/{v["timeouts"]} |' if v else partial)))
    out+=['','B 指整机两副本，B/A 分母是 [单实例 A](../sweep-A/RESULT.md) 同档三轮中位数；每卡按全机 8 张物理卡均摊，不是硬件计数。全局 C1 的 worker 固定到端点 A，端点 B 即使在该档的串行校准收到请求，也不计入稳态或表中全轮成功数。端点 tok/s 分别取三轮中位数，未必恰好相加为整机中位数。','','每请求 1024/256；每档 3 轮，稳态内窗 ≥60s、成功 ≥2C；吞吐按双端 generation counter 增量与共同墙钟；TTFT/请求 P95 为各轮 P95 中位数。成功/失败含预热、稳态、排空，不含每档每端 2 条校准；未完成档不参加比较。[逐轮结果](rounds.csv) · [逐档资源、每 die HBM 与 AICore、双端 running/waiting 与 KV 峰值](resources.csv) · [逐档原件](B-measure-01/) · [分流校验](B-split-check/) · [部署/回收](../deployment-B/RESULT.md)。']
    if levels:
        peak=max(levels,key=lambda r:r['tok_s']);out+=['',f'已通过档中最高为 C{peak["C"]}：{peak["tok_s"]:.2f} tok/s、TTFT P95 {peak["ttft95"]:.2f}s、请求 P95 {peak["lat95"]:.2f}s；未指定业务 SLA。']
    if final and (P/'C16-INCIDENT.md').exists() and (D/'postmortem.json').exists():
        out+=['','**C16 失败：** 两端校准成功；首轮预热端点 B 记录 8 条流内错误，端点 A 另 8 条无终态，不算成功或超时。B 全部 8 个 die 都报告 `_pool_kernel` 执行故障，随后引擎自行退出。没有 C16 吞吐/P95，也未运行 C32–256。并非 Host OOM 或排空超时。[故障时间线、调度形状与停止依据](C16-INCIDENT.md)。','',f'通过的 {len(levels)} 档共 {len(allrows)} 轮，全轮 {sum(r["all_success"] for r in allrows)} 成功 / {sum(r["failed"] for r in allrows)} 失败；共同内窗已验证成功 {sum(r["steady_ok"] for r in allrows)}。C2 把两条请求分开，避免 A 基线的同端点 C2 低谷，因此 5.09× 不能外推为高并发扩展效率；C8 反而低于 A。同端点图只捕获 batch1，未做图消融。','','B 已释放，A 原 PID 未变且已排空。[最终状态](../deployment-B/postmortem.json) · [远端原始文件 SHA256](remote-sha256.json)。']
    elif final:out+=['','[退出与资源释放](../deployment-B/exit.json) · [原件 SHA256](remote-sha256.json)。']
    if fail_rows and not final:out+=['','仍在进行的档位不计入结果。']
    put(P/'RESULT.md','\n'.join(out))
    if final:
        for folder in [P,D]:
            files=[f for f in sorted(folder.rglob('*')) if f.is_file() and f.name not in ('SHA256SUMS','collector.log') and '__pycache__' not in f.parts];put(folder/'SHA256SUMS','\n'.join(hashlib.sha256(f.read_bytes()).hexdigest()+'  '+str(f.relative_to(folder)) for f in files))
if __name__=='__main__':report((D/'exit.json').is_file())
