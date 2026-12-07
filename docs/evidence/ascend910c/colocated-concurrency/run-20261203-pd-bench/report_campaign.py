"""Regenerate the per-stage, per-round and entire-machine comparison from raw receipts."""
import csv
import gzip
import hashlib
import io
import json
import math
import re
from pathlib import Path


def read(path):
    return json.loads(path.read_text())


def write(path,body):
    tmp=path.with_name(path.name+'.tmp')
    tmp.write_text(body)
    tmp.replace(path)


def csv_text(rows):
    out=io.StringIO()
    keys=list(dict.fromkeys(key for row in rows for key in row))
    writer=csv.DictWriter(out,fieldnames=keys)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def stage_receipt(root,stage,rows,rounds):
    closed=root/f'stage-{stage}-closed.json'
    if not closed.is_file():
        return
    points=[r for r in rows if r['stage']==stage]
    ids={r['PD'] for r in points}
    repeats=[r for r in rounds if r['PD'] in ids]
    complete=sum('target_tok_s' in r for r in points)
    heading=f'# 1P1D 并发基准 · 阶段 {stage}'
    out=[heading,'',f"阶段结束于 {read(closed)['utc']}。本阶段 {len(points)} 个计划测点中有 {complete} 个通过三轮校验，共 {len(repeats)} 个有效稳态轮次。",'',
         '| 配置 | 放置 | C | Target tok/s | 同 C 混部 tok/s | 吞吐比 | TTFT P95 s | 请求 P95 s | K5 接受率 | 状态及证据 |',
         '|---|---|---:|---:|---:|---:|---:|---:|---:|---|']
    for r in points:
        path=r.get('evidence')
        link=f"[{r['status']}]({path}/)" if path and (root/path).is_dir() else r['status']
        accept=f"{r['acceptance']*100:.1f}%" if 'acceptance' in r else '—'
        out.append(f"| PD-{r['PD']} | {r['layout']} | {r['C']} | {fmt(r.get('target_tok_s'))} | {fmt(r.get('reference_tok_s'))} | {fmt(r.get('ratio'),3)} | {fmt(r.get('ttft_p95_s'))} | {fmt(r.get('request_p95_s'))} | {accept} | {link} |")
    out+=['',f'本阶段时延拆解、实际 KV 字节与带宽、资源峰值和同并发比值见[逐点 CSV](STAGE-{stage}-comparison.csv)。每轮计数和稳态分母见[三轮明细](STAGE-{stage}-rounds.csv)。']
    for i in sorted(ids):
        row=next(r for r in points if r['PD']==i)
        fault=(root/'repairs/t7-registration-order' if row.get('variant')=='t7-registration-order' else root)/f'PD-{i}-incident.json'
        if fault.is_file():
            out+=['',f'[PD-{i} 故障记录]({fault.relative_to(root)})']
    write(root/f'STAGE-{stage}-rounds.csv',csv_text(repeats))
    write(root/f'STAGE-{stage}.md','\n'.join(out)+'\n')
    write(root/f'STAGE-{stage}-comparison.csv',csv_text(points))


def fmt(value,places=2):
    return '—' if value is None else f'{value:.{places}f}'


def repair_readout(root,rows):
    dest=root/'repairs/t7-registration-order'
    if not (dest/'transition.json').is_file():
        return []
    out=['## 整块连接器登记顺序修复','',
         '原四补丁整块 K5 在独立部署的 C16、C32、C64 丢失完成通知。正式主表的所有整块点使用新增登记顺序修复的 D，并重测配套 SPEC0。P 使用原 t7，逐层使用原 ly7。原栈与修复版分别留存整机原始数据。[原栈实测与故障](ORIGINAL-STACK.md) · [实际补丁](incidents/PD-2-C16/register-before-enqueue.patch) · [设备交接](repairs/t7-registration-order/transition.json)']
    reg=dest/'regression-pass.json'
    if reg.is_file():
        receipt=read(reg)
        marks='、'.join(f"C{c} {v['tok_s']:.2f} target tok/s" for c,v in receipt['cases'].items())
        out+=['',f'独立故障档复验已完成三轮，{marks}。两档 D 日志的登记错误均为零。[独立复验证据](repairs/t7-registration-order/regression-pass.json)']
    old=root/'original-stack-points.csv'
    if old.is_file():
        before={(int(r['PD']),int(r['C'])):r for r in csv.DictReader(old.open())}
        pairs=[(r,before[(r['PD'],r['C'])]) for r in rows if 'target_tok_s' in r and (r['PD'],r['C']) in before]
        if pairs:
            out+=['','| 匹配配置 | C | 原栈 target tok/s | 修复版 target tok/s | 修复/原栈 | 原栈 TTFT P95 s | 修复版 TTFT P95 s |',
                  '|---|---:|---:|---:|---:|---:|---:|']
        for r,b in pairs:
            speed=float(b['target_tok_s']) if b.get('target_tok_s') else None
            prior=f'{speed:.2f}' if speed else f"失败（{b.get('failed','')} 条）"
            latency=f"{float(b['ttft_p95_s']):.2f}" if b.get('ttft_p95_s') else '—'
            out.append(f"| PD-{r['PD']} | {r['C']} | {prior} | {r['target_tok_s']:.2f} | {fmt(r['target_tok_s']/speed if speed else None,3)} | {latency} | {r['ttft_p95_s']:.2f} |")
    return out+['']


def registration_log(point):
    output=point/'registration-log-check.json'
    if output.is_file():return read(output)
    path=point.parent/(point.name+'-D.log.gz')
    with gzip.open(path,'rt',errors='replace') as stream:
        errors=[l.strip() for l in stream if 'finish req not in reqs to process' in l]
    result=dict(log=path.name,compressed_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                tracker_error_count=len(errors),examples=errors[:8])
    write(output,json.dumps(result,indent=2)+'\n')
    return result


def admission_table(root):
    out=['','## 各次部署的准入记录','',
         '页面项按短例、两条 1024 样本、长输入部署的额外 4096 样本排列。P+D 列取模型执行回执中的实际输入 token 数。表内接受率取该次部署的串行 smoke。','',
         '| 部署与证据 | D 连接器 | 页 SHA 匹配项数 | P+D 实算 | D 尾 eager rank | 压测前逐页 SHA | K5 接受 / 提议 |',
         '|---|---|---|---|---:|---|---|']
    for gate in sorted(root.glob('*/accept/pass.json')):
        proof=read(gate)
        dep=gate.parents[1]
        link=f"[{dep.name}]({gate.relative_to(root)})"
        if proof.get('cache_transport')=='co-resident':
            values=[]
            for role,(_,proposed,accepted) in sorted(proof['counts'].items()):
                values.append(f'{role} {accepted:.0f}/{proposed:.0f}（{100*accepted/proposed:.1f}%）')
            out.append(f"| {link} | 混部双副本 | — | 各副本本地 prefill | — | — | {'、'.join(values)} |")
            continue
        assert proof['cache_checked_ranks']==8 and all(not state['verify_on'] for state in proof['sha_off'].values())
        pages=[];work=[];ranks=set()
        for name in proof['cases']:
            folder=gate.parent/name
            receipt=read(folder/'pass.json')
            count=receipt.get('verified_planes_pages',receipt.get('verified_plane_pages'))
            assert count>0
            pages.append(str(count))
            confirmed=read(folder/'request-stats.json')['confirmed_prompt_work']
            p,d=confirmed['p']['tokens'],confirmed['d']['tokens']
            assert d==1
            pair=f'{p}+{d}'
            if pair not in work:work.append(pair)
            obs=read(folder/'tail-graph-evidence.json')
            ranks.update(e['rank'] for e in obs['deployment_first_observations'] if e['tail'] and e['mode']=='NONE')
        k=proof['k5']
        acceptance=f"{k['accepted']:.0f}/{k['proposed']:.0f}（{100*k['acceptance']:.1f}%）" if k else '—'
        stack='逐层 ly7' if dep.name.startswith('ly7') else '整块 t7 原栈'
        attested=dep/'connector-registration-attestation.json'
        if attested.is_file():
            stack=f"[整块 t7 登记修复]({attested.relative_to(root)})"
        out.append(f"| {link} | {stack} | {' / '.join(pages)} | {'、'.join(work)} | {len(ranks)} | 已关闭 | {acceptance} |")
    return out


def comparison_readout(rows):
    """Compare only measured, three-round points at identical global concurrency."""
    by_config={}
    for row in rows:
        if 'target_tok_s' in row:
            by_config.setdefault(row['PD'],{})[row['C']]=row
    if not by_config:
        return []
    out=['## 已测吞吐峰值与时延','',
         '各配置从已完成的并发档取峰值，混部分母取相同并发。TTFT 与请求延迟均为秒。','',
         '| 配置 | 已测档数 | 峰值所在 C | Target tok/s | 同 C 混部 tok/s | 吞吐比 | TTFT P95 | 请求 P95 |',
         '|---|---:|---:|---:|---:|---:|---:|---:|']
    for i,points in by_config.items():
        best=max(points.values(),key=lambda r:r['target_tok_s'])
        out.append(f"| PD-{i} | {len(points)} | {best['C']} | {best['target_tok_s']:.2f} | {fmt(best.get('reference_tok_s'))} | {fmt(best.get('ratio'),3)} | {best['ttft_p95_s']:.2f} | {best['request_p95_s']:.2f} |")
    contrasts=[('跨半机 D 开 K5',2,1),('卡内交错 D 开 K5',3,4),
               ('整块 K5 改卡内交错',3,2),('整块 SPEC0 改卡内交错',4,1),
               ('跨半机 K5 改逐层',5,2),('卡内交错 K5 改逐层',6,3),
               ('长输入整块改卡内交错',9,8)]
    for i,condition,base in ((7,'整块 P 预算从 8192 收紧到 2048',{'split':2,'interleave':3}),
                             (10,'长输入在选定放置改逐层',{'split':8,'interleave':9})):
        if i in by_config:
            layout=next(iter(by_config[i].values()))['layout']
            contrasts.append((condition,i,base[layout]))
    paired=[]
    for name,left,right in contrasts:
        a,b=by_config.get(left,{}),by_config.get(right,{})
        common=sorted(set(a)&set(b))
        if not common:
            continue
        rate='、'.join(f"C{c} {a[c]['target_tok_s']/b[c]['target_tok_s']:.3f}" for c in common)
        # C64 is shared by all planned contrasts and exposes the D queue.
        c=64 if 64 in common else max(common)
        l,r=a[c],b[c]
        paired.append(f"| {name}（PD-{left}/PD-{right}） | {rate} | {c} | "
                      f"{l['ttft_p95_s']:.3f} / {r['ttft_p95_s']:.3f} | "
                      f"{l['request_p95_s']:.3f} / {r['request_p95_s']:.3f} | "
                      f"{l['xfer_wall_s_p95']*1000:.3f} / {r['xfer_wall_s_p95']*1000:.3f} |")
    if paired:
        out+=['','## 同并发消融','',
              '吞吐比为左配置除以右配置。后三列以相同次序给出两个配置的实测 P95。','',
              '| 改动与配置顺序 | 逐档 target 吞吐比 | 时延对照 C | TTFT s | 请求 s | KV 传输 ms |',
              '|---|---|---:|---|---|---|',*paired]
    point=by_config.get(1,{}).get(64)
    if point:
        out+=['',f"跨半机整块 SPEC0 在 C64 的 D 峰值为 {point['D_inner_num_requests_running']:.0f} 个运行、{point['D_inner_num_requests_waiting']:.0f} 个等待。D 净排队 P95 为 {point['d_queue_minus_p_and_xfer_s_p95']:.2f} s，P prefill 为 {point['p_prefill_s_p95']:.2f} s，KV 传输为 {point['xfer_wall_s_p95']*1000:.2f} ms。该档 TTFT P95 为 {point['ttft_p95_s']:.2f} s，混部双副本为 {point['reference_ttft_p95_s']:.2f} s。"]
    k5=by_config.get(2,{})
    if all(k in k5 and 'target_full_replays_observed' in k5[k] for k in (1,64)):
        graph_counts='，'.join(
            f"C{c} 记录 {k5[c]['target_full_replays_observed']} 次 FULL 回放和 {k5[c]['target_direct_none_observed']} 次直接执行"
            for c in (1,64))
        out+=['',f"跨半机整块 K5 的 D 端 target 保留单槽图。三个保守稳态内窗内，rank 0 的图计数器显示，{graph_counts}。各档观测覆盖区间与增量随原始测点保存。[C1 图记录]({k5[1]['evidence']}/graph-window.json) · [C64 图记录]({k5[64]['evidence']}/graph-window.json)"]
    layer_rows=[by_config[i][64] for i in (5,6,10) if 64 in by_config.get(i,{})]
    if layer_rows:
        out+=['','### 逐层传输的实际重叠','',
              '整块路径先完成 P 请求，再把远端 KV 信息送给 D。逐层路径由 D 分配目的页，再由 P 随 40 层计算提交设备写入。因此端到端比较包含两种调度顺序。下表取 C64 稳态请求的中位数。末层提交前完成量来自每个 rank 的同步完成回执，活动时长取八个 rank 同步设备调用的时间并集，首尾跨度还包含层间计算及派发间隔。[请求转发](pd_relay.py) · [逐层写入和完成回执](layer_transport_live.py)','',
              '| 配置 | 输入 | 传输 MB/请求 | 各 rank 末层提交前完成量合计 MB | 占载荷比例 | 同步调用活动时长 ms | 首尾跨度 ms |',
              '|---|---:|---:|---:|---:|---:|---:|']
        for p in layer_rows:
            total=p['xfer_bytes_p50'];early=p['bytes_completed_before_final_layer_submit_p50']
            out.append(f"| PD-{p['PD']} | {p['input_tokens']} | {total/1e6:.2f} | {early/1e6:.2f} | {early/total:.1%} | {1000*p['xfer_active_union_s_p50']:.2f} | {1000*p['xfer_wall_s_p50']:.2f} |")
    budget=by_config.get(7,{}).get(64)
    if budget:
        base_id={'split':2,'interleave':3}[budget['layout']]
        base_point=by_config.get(base_id,{}).get(64)
        if base_point:
            out+=['',f"C64 在同一放置下，P 预算由 8192 调到 2048 后，P 排队 P95 从 {base_point['p_queue_s_p95']:.3f} s 变为 {budget['p_queue_s_p95']:.3f} s，P prefill P95 从 {base_point['p_prefill_s_p95']:.3f} s 变为 {budget['p_prefill_s_p95']:.3f} s，D 净排队 P95 从 {base_point['d_queue_minus_p_and_xfer_s_p95']:.2f} s 变为 {budget['d_queue_minus_p_and_xfer_s_p95']:.2f} s。"]
    if all(64 in by_config.get(i,{}) for i in (8,9,10,11)):
        best=max((by_config[i][64] for i in (8,9,10)),key=lambda r:r['target_tok_s'])
        dual=by_config[11][64]
        out+=['',f"4096/256 的 C64 中，三套 1P1D 配置吞吐最高的是 PD-{best['PD']}，达到 {best['target_tok_s']:.2f} target tok/s。同八卡混部双副本为 {dual['target_tok_s']:.2f}，比值 {best['ratio']:.3f}。两者 TTFT P95 分别为 {best['ttft_p95_s']:.2f} s 和 {dual['ttft_p95_s']:.2f} s，请求 P95 分别为 {best['request_p95_s']:.2f} s 和 {dual['request_p95_s']:.2f} s。"]
    return out+['','## 全部正式测点','']


def measure(point,cfg,row,rounds):
    s=read(point/'summary.json')
    v=read(point/'valid.json')
    assert s['status']=='complete' and len(s['repeats'])==3 and s['median']['source']=='generation_counter'
    mode=cfg['d_mode']; c=row['C']
    for rep in s['repeats']:
        st=rep['steady']
        assert st['common_inner_s']>=60 and st['inner_successful']>=2*c and st['source']=='generation_counter'
        native=[]
        for begin,end in zip(st['start_samples'],st['end_samples']):
            a=begin['series']['generation_tokens_total']
            b=end['series']['generation_tokens_total']
            assert a.keys()==b.keys() and all(b[key]>=v for key,v in a.items())
            native.append(sum(b[key]-v for key,v in a.items()))
        assert native==st['generation_deltas'] and len(native)==(2 if cfg['number']==11 else 1)
        assert math.isclose(st['tok_s'],sum(native)/(st['end_s']-st['start_s']),rel_tol=1e-8)
        assert rep['drained_all']['failed']==0
        counts=[0,0,0]
        for before,after in zip(st['start_samples'],st['end_samples']):
            for j,key in enumerate(('drafts','draft_tokens','accepted_tokens')):
                family='spec_decode_num_'+key+'_total'
                x=before['series'].get(family,{})
                y=after['series'].get(family,{})
                assert x.keys()==y.keys()
                counts[j]+=sum(y[k]-x[k] for k in x)
        rounds.append(dict(PD=row['PD'],C=c,repeat=rep['repeat'],inner_s=st['common_inner_s'],
                           inner_successes=st['inner_successful'],target_delta=sum(st['generation_deltas']),
                           target_tok_s=st['tok_s'],draft_rounds=counts[0],proposed=counts[1],accepted=counts[2]))
    from graph_windows import observed
    graph=observed(point,s)
    if graph['observed_intervals']:
        row.update(target_full_replays_observed=graph['total'].get('replay_FULL',0),
                   target_direct_none_observed=graph['total'].get('direct_NONE',0))
    med=s['median']
    row.update(status='有效',target_tok_s=med['steady_tok_s'])
    for tag,field in [('ttft','success_ttft_s'),('request','success_elapsed_s'),('tpot_proxy','mean_output_interval_proxy_s')]:
        for q in ('p50','p95'):
            row[f'{tag}_{q}_s']=med[field][q]
    count=[sum(x[k] for x in rounds[-3:]) for k in ('draft_rounds','proposed','accepted')]
    r,p,a=count
    if mode=='k5':
        assert r>0 and p>0 and 0<=a<=p<=5*r
        row.update(draft_rounds=r,proposed=p,accepted=a,acceptance=a/p,
                   accepted_draft_per_round=a/r,accept_length=1+a/r)
    for rec in v.get('inner_resource_peaks',[]):
        for eng,peaks in rec['peaks'].items():
            for key in ('num_requests_running','num_requests_waiting','kv_cache_usage_perc'):
                field=f'{eng}_inner_{key}'
                row[field]=max(row.get(field,0),peaks[key])
    if 'steady_quantiles_pooled_requests' in v:
        for field,values in v['steady_quantiles_pooled_requests'].items():
            if field not in ('ttft_s','e2e_s'):
                for q,val in values.items():row[field+'_'+q]=val
        row['steady_wire_GBs']=v['steady_wire_GBs']
        row['host_available_gib_min']=v['host_available_gib_min']
        for role,peaks in v['peak_by_role'].items():
            for key,val in peaks.items():row[role+'_'+key]=val
        row['per_die_hbm_mib']=json.dumps(v['per_die_sampled_peak_mib'],sort_keys=True)
    else:
        host=point.with_suffix('.host.jsonl')
        dies={};available=[]
        for l in host.read_text().splitlines():
            rec=json.loads(l)
            if 'npu' not in rec:continue
            available.append(rec['mem_kib']['MemAvailable']/1024**2)
            for die,used in re.findall(r'^\|\s*[01]\s+(\d+)\s*\|\s*[a-fA-F0-9:.]+\s*\|\s*\d+\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*65536',rec['npu'],re.M):
                dies[die]=max(dies.get(die,0),int(used))
        if available:row['host_available_gib_min']=min(available)
        row['per_die_hbm_mib']=json.dumps(dies,sort_keys=True)
        peaks={}
        for rep in s['repeats']:
            for idx,engine in enumerate(rep['steady']['sampled_peaks_by_endpoint']):
                for field,val in engine.items():
                    if isinstance(val,(int,float)):
                        k=f'replica{idx}_{field}'
                        peaks[k]=max(peaks.get(k,0),val)
        row.update(peaks)


def render(root):
    from matrix_run import MATRIX
    from attempts import resolve
    base={(r['group'],int(r['C'])):r for r in csv.DictReader((root/'points.csv').open())}
    rows=[];rounds=[]
    repair=root/'repairs/t7-registration-order'
    approved=(repair/'transition.json').is_file()
    for i,(stage,transport,layout,budget,mode,n,levels) in MATRIX.items():
        config=root/f'PD-{i}-config.json'
        selected=root/f'PD-{i}-selected-config.json'
        fixed=approved and transport=='whole-block'
        if fixed:
            config=repair/f'PD-{i}-config.json'
            cfg=read(config) if config.is_file() else None
        else:
            cfg=read(selected) if selected.is_file() else read(config) if config.exists() else None
        if cfg:layout=cfg['layout']
        fault=(repair if fixed else root)/f'PD-{i}-incident.json'
        for c in levels:
            row=dict(PD=i,stage=stage,transport=transport,layout=layout,p_budget=budget,d_mode=mode,input_tokens=n,C=c,status='待运行')
            row['variant']='t7-registration-order' if fixed else 'plan'
            rows.append(row)
            if n==1024:
                ref=base[('dual-'+mode,c)]
                for field,src in [('tok_s','throughput'),('ttft_p50_s','ttft50'),('ttft_p95_s','ttft95'),
                                  ('request_p50_s','req50'),('request_p95_s','req95'),('tpot_proxy_p95_s','tpot_proxy95')]:
                    row['reference_'+field]=float(ref[src])
            if not cfg:continue
            path=resolve(root,cfg,c)
            row['evidence']=str(path.relative_to(root))
            row['deployment']=path.parents[1].name
            if (path/'valid.json').exists() and (i==11 or (path/'hash-off.json').exists()):
                if fixed:
                    audit=registration_log(path)
                    row['registration_tracker_errors']=audit['tracker_error_count']
                    if audit['tracker_error_count']:
                        row.update(status='登记错误，已隔离',detail=str((path/'registration-log-check.json').relative_to(root)))
                        continue
                measure(path,cfg,row,rounds)
            elif (path/'summary.json').exists():
                summary=read(path/'summary.json')
                row['detail']=summary.get('error','')
                row['status']='失败' if row['detail'] or path.with_suffix('.exit.json').is_file() else '进行中'
                if row['status']=='失败' and i!=11:
                    from failure_audit import inspect_point
                    audit=inspect_point(path,summary,n)
                    if audit:
                        for key in ('failed','bound','failed_with_complete_p_and_wire_and_no_d_work','same_path_with_tracker_error'):
                            row[key]=audit[key]
            elif fault.exists():
                row['status']='前序或准入失败'
                row['detail']=fault.name
            elif cfg:row['status']='尚无正式数据'
    dual={x['C']:x for x in rows if x['PD']==11 and 'target_tok_s' in x}
    for r in rows:
        if r['input_tokens']==4096 and r['C'] in dual:
            ref=dual[r['C']]
            r['reference_tok_s']=ref['target_tok_s']
            for field in ('ttft_p50_s','ttft_p95_s','request_p50_s','request_p95_s','tpot_proxy_p95_s'):
                r['reference_'+field]=ref[field]
        if 'target_tok_s' in r:
            for field in ('ttft_p50_s','ttft_p95_s','request_p50_s','request_p95_s','tpot_proxy_p95_s'):
                if r.get('reference_'+field):r[field+'_ratio']=r[field]/r['reference_'+field]
        if r.get('reference_tok_s') and 'target_tok_s' in r:r['ratio']=r['target_tok_s']/r['reference_tok_s']
    write(root/'comparison.csv',csv_text(rows))
    write(root/'formal-rounds.csv',csv_text(rounds))
    for stage in (1,2,3):
        if not (root/f'STAGE-{stage}-comparison.csv').is_file():
            stage_receipt(root,stage,rows,rounds)
    valid=sum('target_tok_s' in row for row in rows)
    scope='新版本正式矩阵' if approved else '正式矩阵'
    prior=' 原四补丁栈另有 9 个有效测点、27 个有效稳态轮次及 3 个超时档。[原栈记录](ORIGINAL-STACK.md)' if approved else ''
    out=['# 910C 单机 1P1D 正式并发基准','',
         f'计划基点 `15a3cfb`。{scope}已核验 {valid}/{len(rows)} 个三轮测点，共 {len(rounds)} 个有效稳态轮次。'+prior,'',
         '固定发布混合 W4A8、P/D 各 TP8/EP8，PREFIX=0、每引擎最多 32 序列，target 单槽图，K5 draft eager。吞吐取 D 的 generation 计数增量；混部取两副本计数之和。每个有效轮次的共同保守内窗不少于 60 秒、成功数不少于 2C。','',
         '吞吐及端到端分位取三轮中位数。传输与阶段分解使用各稳态窗内结束请求的合并分位。1024 对照按相同 C 和模式读旧双副本实测；4096 对照来自 PD-11。CSV 同列给出混部 TTFT、请求延迟和 TPOT 的同并发分母与比值。','',
         '| 配置 | 协议 / 放置 | P 预算 | D | 输入 | C | Target tok/s | 混部 tok/s | PD/混部 | TTFT P50/P95 s | 请求 P50/P95 s | 接受率 | 状态 |',
         '|---|---|---:|---|---:|---:|---:|---:|---:|---|---|---:|---|']
    for r in rows:
        q=lambda name:fmt(r.get(name+'_p50_s'))+' / '+fmt(r.get(name+'_p95_s'))
        source=r.get('evidence')
        link=f"[{r['status']}]({source}/)" if source and (root/source).exists() else r['status']
        out.append(f"| PD-{r['PD']} | {r['transport']} / {r['layout']} | {r['p_budget']} | {r['d_mode']} | {r['input_tokens']} | {r['C']} | {fmt(r.get('target_tok_s'))} | {fmt(r.get('reference_tok_s'))} | {fmt(r.get('ratio'),3)} | {q('ttft')} | {q('request')} | {fmt(r['acceptance']*100,1)+'%' if 'acceptance' in r else '—'} | {link} |")
    out+=['','## 时延与资源','',
          '[完整指标 CSV](comparison.csv) 列出 P 排队和 prefill、八 rank 同步传输首尾时长与并集、实际字节、每请求有效 GB/s、共同窗口整机传输 GB/s、扣除与 P/传输重叠的 D 排队、D 解码、TPOT、P/D 队列、KV 峰值、各 die 采样 HBM 与 Host 可用内存最低值。[三轮计数与分母](formal-rounds.csv) 保留草稿提议、接受和轮数。','',
          '## 准入与现场','',
          '每个 P/D 配置的 accept/ 保留 P、D 实算位置、全部 8 rank 的页面指纹与 SHA 对照、输出正文及人工语义核验。正式点的 hash-off.json 对照两侧指纹文件，逐页 SHA 已关闭。']
    split=['','## 分段时延及传输','',
           '按请求给出 P50/P95。KV 墙钟从最早 rank 同步传输开始到最后 rank 同步完成，逐层时包括层间间隔。KV 有效 GB/s 使用该请求所有 rank 的实际同步字节除以这段墙钟。D 净排队扣除与 P 等待、计算及传输重叠的区间并集。分位数和有重叠的阶段不能直接相加。','',
           '| 配置 | C | P 排队 s | P prefill s | KV MB/请求 | KV 墙钟 ms | KV GB/s | 窗内整机线速 GB/s | D 净排队 s | D 解码 s | TPOT 代理 ms |',
           '|---|---:|---|---|---:|---|---|---:|---|---|---|']
    resources=['','## 实测资源','',
               '| 配置 | C | 稳态 P 或左副本 running/waiting | 稳态 D 或右副本 running/waiting | 稳态 KV 峰值 P/D 或左/右 | 单 die HBM 最高 MiB | Host 可用内存最低 GiB | 平均接受长度 |',
               '|---|---:|---|---|---|---:|---:|---:|']
    for r in rows:
        if 'target_tok_s' not in r:continue
        def pair(a,b,factor=1,places=3):
            return ' / '.join(fmt(r.get(k)*factor if r.get(k) is not None else None,places) for k in (a,b))
        def q(key,factor=1,places=3):
            return pair(key+'_p50',key+'_p95',factor,places)
        ident=f"| PD-{r['PD']} | {r['C']} |"
        if r['PD']!=11:
            split.append(f"{ident} {q('p_queue_s')} | {q('p_prefill_s')} | {fmt(r.get('xfer_bytes_p50',0)/1e6,2)} | {q('xfer_wall_s',1000)} | {q('xfer_GBs')} | {fmt(r.get('steady_wire_GBs'),3)} | {q('d_queue_minus_p_and_xfer_s')} | {q('d_decode_s')} | {pair('tpot_proxy_p50_s','tpot_proxy_p95_s',1000)} |")
            runp=pair('P_inner_num_requests_running','P_inner_num_requests_waiting',1,0);rund=pair('D_inner_num_requests_running','D_inner_num_requests_waiting',1,0)
            kv=pair('P_inner_kv_cache_usage_perc','D_inner_kv_cache_usage_perc',100,2)
        else:
            runp=pair('0_inner_num_requests_running','0_inner_num_requests_waiting',1,0)
            rund=pair('1_inner_num_requests_running','1_inner_num_requests_waiting',1,0)
            kv=pair('0_inner_kv_cache_usage_perc','1_inner_kv_cache_usage_perc',100,2)
        dies=json.loads(r.get('per_die_hbm_mib','{}'))
        resources.append(f"{ident} {runp} | {rund} | {kv} % | {fmt(max(dies.values()) if dies else None,0)} | {fmt(r.get('host_available_gib_min'))} | {fmt(r.get('accept_length'),3)} |")
    out[8:8]=repair_readout(root,rows)+comparison_readout(rows)
    out+=split+resources+admission_table(root)
    failed=[r for r in rows if r.get('failed')]
    if failed:
        out+=['','## 失败请求与传输边界','',
              '按请求 ID 关联 P 模型执行、八个 rank 的实际传输、D 末 token 执行及 tracker 错误。下表计入各档客户端实录的失败请求。','',
              '| 配置 | C | 失败请求 | 已关联到引擎 | P 完整且八 rank 传完、未见 D 末 token | 其中有登记错误 |',
              '|---|---:|---:|---:|---:|---:|']
        for r in failed:
            out.append(f"| PD-{r['PD']} | {r['C']} | [{r['failed']}]({r['evidence']}/failed-request-audit.json) | {r['bound']} | {r['failed_with_complete_p_and_wire_and_no_d_work']} | {r['same_path_with_tracker_error']} |")
    stages=[i for i in (1,2,3) if (root/f'STAGE-{i}.md').is_file()]
    if stages:
        out+=['','阶段封存记录见 '+'、'.join(f'[阶段 {i}](STAGE-{i}.md)' for i in stages)+'。']
    out+=['','实验口径、准入及设备恢复依据见[协议](PROTOCOL.md)。同并发 1024 对照取自[八卡混部双副本原始结果](../run-20261202T031025Z-a-patched/RESULT.md)。']
    for incident in sorted(root.glob('PD-*-incident.json')):
        if approved and incident.name=='PD-3-incident.json':
            out+=['',f'原栈控制进程在 C128 验收空闲点按批准的换版安排退出。[控制进程退出记录]({incident.name})']
        else:
            out+=['',f'[{incident.stem}]({incident.name}) 记录该次失败的退出码及诊断。']
    for detail in sorted((root/'incidents').glob('*/RESULT.md')):
        out+=['',f'[{detail.parent.name} 请求级故障记录]({detail.relative_to(root)})']
    if (root/'point-attempts').is_dir():
        out+=['','一次部署中的正式测点失败后，在新 CID 上重新完成准入，再测其余并发。各次使用的目录、并发和失败详情见[部署及测点索引](point-attempts/)。']
    recovery=root/'original-restored/complete.json'
    if recovery.exists():
        end=read(recovery)
        out+=['',f"原 A 已于 {end['utc']} 通过同 CID、健康、模型、两条 1024/256 校准和空闲检查。target 增量 {end['calibration_output_delta']}。[恢复证据](original-restored/complete.json)"]
    write(root/'RESULT.md','\n'.join(out)+'\n')
    return valid


if __name__=='__main__':
    print(render(Path(__file__).resolve().parent))
