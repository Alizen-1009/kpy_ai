"""Build the horizontal comparison and machine-readable records from verified phase evidence."""
import csv
import io
import json
import os
import re
from pathlib import Path
import long_load as lc
ROOT=Path(__file__).resolve().parent
REF=[[8410,60.98,561.83,1399.,15.05,48.88,16.79,16.46,20.95],[8409,186.63,1719.25,1791.72,19.07,62.05,21.30,20.76,31.82],[8400,276.91,2548.33,1950.01,25.99,82.29,28.54,28.10,40.66],[16734,213.52,3702.64,3847.30,32.67,106.31,37.27,36.91,57.43],[31805,126.34,4050.30,4656.77,26.43,83.16,31.70,30.83,45.17],[63517,82.83,5220.47,10477.46,37.45,120.90,48.79,48.61,73.37],[126950,44.20,5523.24,25653.95,64.32,216.23,91.46,91.69,146.31]]
def fields(s):return [x.split('|') for x in s.splitlines() if x]
COLS=fields('''并发数|concurrency
总请求数（正式）|planned
输入长度（tok）|input
输出长度（tok）|output
请求成功 / 失败|success_fail
测试总时长（s）|wall_s
平均延迟（s）|latency_mean_s
TTFT 均值（ms）|ttft_mean_ms
TPOT 均值（ms）|tpot_mean_ms
ITL 均值（ms）|itl_mean_ms
输出吞吐（target tok/s）|output_tok_s
总吞吐（tok/s）|total_tok_s
延迟 P50（s）|latency_p50_s
延迟 P99（s）|latency_p99_s''')
EXTRA=fields('''TTFT P50（ms）|ttft_p50_ms
TTFT P95（ms）|ttft_p95_ms
实际 target tokens|target_tokens
引擎 target 增量|native_target
引擎 target tok/s|metrics_target_tok_s
K5 提议数|proposed
K5 接受数|accepted
K5 轮数|rounds
K5 接受率（%）|accept_pct
平均接受长度（含 target）|avg_accept_len
抢占数（全轨）|preemptions
单引擎 KV 峰值（%）|kv_peak_pct
单 die HBM 峰值（MiB）|hbm_peak_mib
Host MemAvailable 最低（GiB）|min_ram_gib
单引擎 running 峰值|running_peak
单引擎 waiting 峰值|waiting_peak
输出引擎 target 单槽 FULL 回放（日志增量）|observed_target_full_replays
输出引擎 target 直接执行（日志增量）|observed_target_direct_calls
文本检查数|texts_checked
命中长段复读（条）|repetition_count
其他低多样性待审（条）|lexical_review_count''')
PDS=fields('''P 排队（s）|p_queue_s
P 计算（s）|p_compute_s
八 rank 传输跨度（s）|wire_s
八 rank 实传字节 / 请求|wire_bytes
八 rank 有效 GB/s|wire_GBs
D 净排队（s）|d_queue_net_s
D 尾 token 计算（s）|d_tail_s
D 解码（s）|d_decode_s''')
def get(path):return json.loads(path.read_text()) if path.is_file() else {}
def put(path,s):
    temp=path.with_name(f'.{path.name}.{os.getpid()}.partial');temp.write_text(s);os.replace(temp,path)
def fmt(x):
    if x is None or x=='':return '—'
    if isinstance(x,float):return f'{x:,.2f}'
    return str(x)
def table(data,cols):
    lines=['| 指标 | '+' | '.join(f'LC-{i}' for i in range(1,8))+' |','|---|'+'---:|'*7]
    for label,k in cols:lines.append('| '+label+' | '+' | '.join(fmt(r.get(k)) for r in data)+' |')
    return '\n'.join(lines)
def gather(track,base):
    records=[]
    for i,(length,c) in enumerate(lc.CASES,1):
        key=f'LC-{i}';case=base/key;formal=case/'formal';data=get(formal/'result.json')
        row=dict(track=track,case=key,concurrency=c,planned=10*c,input=length,output=1024)
        if (case/'complete.json').exists() and data.get('status')=='pass':
            row.update({k:v for k,v in data.items() if not isinstance(v,(list,dict))})
            hw=data['resources'];row.update(status='通过',success_fail=f"{data['successful']} / {data['failed']}",accept_pct=data['accept_rate']*100,
                kv_peak_pct=hw['kv_peak_pct'],hbm_peak_mib=hw['selected_die_peak_mib'],min_ram_gib=hw['host_available_min_gib'],
                running_peak=max(v['run'] for v in hw['engines'].values()),waiting_peak=max(v['wait'] for v in hw['engines'].values()))
            row['performance_verified']=True
            quality=get(formal/'text-quality.json')
            if quality:
                row.update(texts_checked=quality['checked'],repetition_count=quality['sustained_repetition'],lexical_review_count=quality['other_lexical_review'])
                if quality['sustained_repetition']:row['status']='实测完成，文本有复读'
            logs=get(formal/'independent-audit.json').get('graph_counts_within_client_window',{})
            counters=get(formal/'counter-deltas.json')
            graphs=[logs.get(name+'.log.gz',{}).get('target',{}) for name,delta in counters.items() if delta.get('rounds')]
            if graphs and all(graph.get('snapshots',0)>=2 for graph in graphs):
                increments=[graph['observed_increments_between_logged_samples'] for graph in graphs]
                row['observed_target_full_replays']=sum(v.get("('replay', 'FULL', 6)",0) for v in increments)
                row['observed_target_direct_calls']=sum(v.get("('direct', 'NONE', None)",0) for v in increments)
            pd=get(formal/'pd-breakdown.json')
            if pd:
                for k,v in pd['stats'].items():
                    for q,n in v.items():row[k+'_'+q]=n
                    row[k]=v['mean']
                row['sum_wire_bytes']=pd['sum_wire_bytes']
            row['evidence']=str(formal.relative_to(ROOT))
        else:
            raw=formal/'requests.jsonl';actual=[json.loads(line) for line in raw.read_text().splitlines() if line] if raw.is_file() else []
            n_ok=sum(a['error'] is None for a in actual)
            state=get(base/'terminal-state.json')
            row.update(status=state.get('points',{}).get(key) or ('正式测量未通过' if data else '已启动' if case.exists() else '待测'),
                       attempted=len(actual),successful=n_ok,failed=len(actual)-n_ok,unattempted=10*c-len(actual),success_fail=f'{n_ok} / {len(actual)-n_ok}' if actual else None)
            if case.exists():row['evidence']=str(case.relative_to(ROOT))
        records.append(row)
    return records
def reference():
    rows=[]
    for i,(vec,(_,c)) in enumerate(zip(REF,lc.CASES),1):
        length,ot,total,ttft,tpot,itl,mean,p50,p99=vec
        rows.append(dict(track='参考',case=f'LC-{i}',concurrency=c,planned=10*c,input='≈'+str(length),output=1024,
                         output_tok_s=ot,total_tok_s=total,ttft_mean_ms=ttft,tpot_mean_ms=tpot,itl_mean_ms=itl,latency_mean_s=mean,latency_p50_s=p50,latency_p99_s=p99))
    return rows
def csv_text(rows):
    buf=io.StringIO();names=list(dict.fromkeys(k for row in rows for k in row));w=csv.DictWriter(buf,fieldnames=names);w.writeheader();w.writerows(rows);return buf.getvalue()
def deployments():
    lines=['## 部署与启动核验','',
      '基础镜像 SHA-256 为 1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef，发布 W4A8 权重修订为 50029772e7757c3d9cec50481661091b369af901。各引擎 TP8、EP8、DP1，关闭前缀缓存。单请求 target 图在 K5 下包含 6 个调度 token，draft eager。P 采用 SPEC0。各角色的模型检查、只读挂载 SHA、rank 和图捕获证据见启动收据。','',
      '所有部署复用 compressor_triton.fix.patch。整块 PD 路径沿用 prompt 尾 token eager、Engram 边界历史还原及 D 端先登记后入队修复。为核对物理块数，在启动计算各 rank 统一 KV 容量时加挂只读观察补丁，记录实际 num_blocks 和 KV tensor 字节，并校验 29,076 块上限。[源码来源](source-provenance.json) · [观察补丁](patches/capacity-observation.diff) · [现场预检](preflight/site.jsonl)。','',
      '| 服务 | 物理 die | 模式 | MAX_LEN / 批 token 预算 | 实际 KV 块 | 每 rank KV 张量 GiB | 引擎报告 KV tokens | 核验 |',
      '|---|---|---|---:|---:|---:|---:|---|']
    for d in sorted(ROOT.glob('deploy-*')):
        cfg=get(d/'plan.json');ready=get(d/'long-context-ready.json');env=get(d/'long-context-config.json').get('environment',{})
        if not cfg:continue
        log=d/'long-context-startup-lines.txt'
        cap=re.findall(r'GPU KV cache size: ([0-9,]+) tokens',log.read_text()) if log.exists() else []
        rec='[启动收据]('+str((d/'long-context-ready.json').relative_to(ROOT))+')' if ready else '尚无准入收据'
        blocks=ready.get('startup_blocks') or [];sizes=ready.get('cache_tensor_bytes') or []
        lines.append('| '+' | '.join(map(str,[cfg['name'],','.join(map(str,cfg['dies'])),cfg['mode'].upper(),str(env.get('MAX_LEN','—'))+' / '+str(env.get('BAT_TOKENS','—')),blocks[0] if blocks else '—',fmt(sizes[0]/1024**3) if sizes else '—',cap[0] if cap else '—',rec]))+' |')
    return lines+['']
def render():
    selections=get(ROOT/'selected-attempts.json');bases={t:ROOT/('track-'+t)/selections.get(t,'initial') for t in 'ABC'}
    data={t:gather(t,bases[t]) for t in 'ABC'};sections=[]
    titles={'A':'4 张物理卡，单实例 TP8 × EP8，DSpark K5。','B':'8 张物理卡，卡内偶 die P（SPEC0）→ 奇 die D（K5），整块 t7。','C':'8 张物理卡，两个独立 TP8 × EP8 K5 实例，闭环并发数为两实例合计。'}
    for t,rows in data.items():
        sec=['## 轨道 '+t,'',titles[t],'',table(rows,[('执行状态','status')]+COLS),'',table(rows,EXTRA),'']
        if t=='B':
            presentation=[{k:(v*1000 if k.endswith('_s') and isinstance(v,(int,float)) else v) for k,v in r.items()} for r in rows]
            sec+=['### P/D 分段（逐请求均值）','',table(presentation,[(name.replace('（s）','（ms）'),key) for name,key in PDS]),'']
        observations=bases[t]/'observations.md'
        if observations.is_file():sec+=['### 实测观察','',observations.read_text().strip(),'']
        if bases[t].exists():
            put(bases[t]/'RESULT.md','# 长上下文基准\n\n'+'\n'.join(sec));put(bases[t]/'summary.csv',csv_text(rows))
        rel=bases[t].relative_to(ROOT).as_posix()+'/'
        sections.extend(re.sub(r'\]\((?=[A-Za-z0-9_./-]+\))',']('+rel,line) for line in sec)
    passed=sum(bool(r.get('performance_verified')) for t in data.values() for r in t)
    summary=['# Ascend 910C 长上下文基准','',f'完成正式测量并核对 target 计数 {passed}/21 档。每轨计划 330 条正式请求，各档另有两条同长度 warmup。','']
    for f in ('findings.md','incidents-summary.md'):
        if (ROOT/f).is_file():summary.append((ROOT/f).read_text().strip()+'\n')
    summary+=deployments()
    summary+=['## 语料与测量','',
      '语料源自 168 部英文书籍。过滤书籍头尾和排版后按归一化句子去重。352 条输入各带唯一编号，均以权重自带 tokenizer 做文本和 token ID 往返校验。A、B、C 在同一档位逐条复用输入 ID。三个 8K 档各用独立正文和前缀，跨档对照也包含文本样本差异。最长正式序列为 126,950 输入加 1,024 输出。原文、送测文本、ID 和来源范围见[语料清单](corpus/manifest.json)。','',
      '请求成功要求 SSE 正常结束、可读字符非空、输入和输出 usage 精确。输出中连续复制相同词组至少 4 遍且覆盖至少 32 个词，或同一长句出现至少 5 遍且占至少 10% 词数，计入复读附表。逐条证据见各档 formal/text-quality.json。输出原样保留，吞吐计入实际交付的 target token。','',
      '每档两条同长度 warmup 使用 min(2, C) 并发，排空后发 10×C 条正式请求。单请求硬时限 1,800 s，单档时限 3,600 s。C 的每个正式 worker 固定一个副本，C1 使用第一副本，C4/C8 各半。B 的前端先向 P 获取传输契约，再转发 D 的 SSE，吞吐取 D 交付的 target token。','',
      '正式墙钟从第一条请求发出到最后一个 SSE [DONE]。输出计入成功响应的 usage.completion_tokens，并用同批次原生引擎计数核验。B 仅读 D，C 合计两个副本。总吞吐另含输入 tokens。TPOT 为各请求首 token 后时长除以 1,023 的均值。ITL 为全档相邻非空 SSE 文本 chunk 间隔的均值。P50、P95 和 P99 使用线性插值。图次数取正式墙钟内首末两条 rank 0 图日志之间的计数增量，日志至少间隔五秒。B 取 D，C 合计实际接单的副本。','',
      'K5 接受率为 accepted / proposed，平均接受长度为 1 + accepted / rounds。HBM 和 Host RAM 为正式墙钟内采样极值。P 计算取首次调度至首输出的引擎 prefill 时长，包含分块间隔。B 的有效载荷字节来自八 rank 同步回执，每请求有效 GB/s 使用最早传输开始至最晚完成的跨度。D 净排队扣除与生产端等待、计算及传输重叠的时段。','',
      *sections,'## 计划中的参考图数值','','参考输入长度是原图近似值。其余留空项在计划中无直接记录。参考图未提供逐请求语料，A 与参考图的差异同时受文本和软件栈影响。B 与 C 共用输入 token ID。','',table(reference(),COLS),'','## 同 8 卡对照','','下表为 B / C。吞吐比大于 1 表示 B 更高，延迟比小于 1 表示 B 更短。','']
    ratios=[{k:b[k]/c[k] for k in ('output_tok_s','ttft_mean_ms','tpot_mean_ms','itl_mean_ms','latency_p50_s','latency_p99_s') if c.get(k) and b.get(k)} for b,c in zip(data['B'],data['C'])]
    summary+=[table(ratios,[('输出吞吐比','output_tok_s'),('TTFT 比','ttft_mean_ms'),('TPOT 比','tpot_mean_ms'),('ITL 比','itl_mean_ms'),('请求 P50 比','latency_p50_s'),('请求 P99 比','latency_p99_s')]),'','## 现场','']
    restore=get(ROOT/'original-restored/complete.json')
    if restore:summary.append(f"原容器 {restore['cid'][:12]} 于 {restore['utc']}（UTC）完成恢复校准。两条请求合计 {restore['calibration_prompt_delta']} 个输入、{restore['calibration_output_delta']} 个 target 输出。见[恢复收据](original-restored/complete.json)。")
    else:summary.append('恢复核验待完成。')
    site=get(ROOT/'original-restored/closeout.json')
    if site:
        from datetime import datetime,timedelta,timezone
        time_cn=datetime.fromisoformat(site['utc']).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
        exited=sum(v['state']=='exited' and v['release'] for v in site['test_containers'])
        last=site['idle'][-1]['metrics']
        summary+=['',f"北京时间 {time_cn} 最后核验，原容器使用物理卡 4–7，/health 为 HTTP {site['health']}，running={int(last['num_requests_running'])}、waiting={int(last['num_requests_waiting'])}。物理卡 0–3 空闲。{exited} 个实验容器均已停止并释放设备，实验客户端与调度器合计 {len(site['experimental_clients_or_controllers'])} 个，实验端口监听数 {sum(bool(v) for v in site['listeners'].values())}。挂载、磁盘与 Host RAM 的原始读数见[现场复核](original-restored/closeout.json)。"]
    history=get(ROOT/'preflight/historical-integrity-after-run.json').get('checks',[])
    if history and all(not record['errors'] for record in history):
        count=sum(record['verified_files'] for record in history)
        summary+=['',f"既有归档共 {len(history)} 份 SHA256SUMS，收尾逐项核对 {count:,} 个文件摘要，全部匹配。[历史归档校验](preflight/historical-integrity-after-run.json)"]
    put(ROOT/'RESULT.md','\n'.join(summary)+'\n');put(ROOT/'summary.csv',csv_text(sum(data.values(),[])+reference()))
if __name__=='__main__':render()
