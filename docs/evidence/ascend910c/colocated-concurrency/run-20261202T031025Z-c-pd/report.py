"""Report only PD points with validated real peer transfers and paired target counts."""
import csv,json,re,statistics
from pathlib import Path
ROOT=Path(__file__).resolve().parent
A=ROOT.with_name(ROOT.name.replace('-c-pd','-a-patched'))
def read(p):return json.loads(p.read_text())
def communication():
    coverage=[];grouped={}
    for cfg_path in sorted([*ROOT.glob('*/collective-profile/configuration.json'),*ROOT.glob('*/diagnostic-collective-profile/configuration.json')]):
        folder=cfg_path.parent
        cfg=read(cfg_path)
        generation=int(re.match(r'^(?:t|ly)(\d+)b',folder.parent.name)[1])
        phase='after formal sweeps' if cfg['formal_points_completed'] else 'after correctness rejection'
        comparison=read(folder/'output-comparison.json') if (folder/'output-comparison.json').is_file() else {}
        for role in cfg['profile_roles']:
            role_dir=folder/role
            states=read(role_dir/'coverage.json') if (role_dir/'coverage.json').is_file() else []
            coverage.append(dict(scenario=folder.parent.name,phase=phase,role=role,placement=cfg['layout'],decode_mode=cfg['decode_mode'],
                                 measured_ranks=sum(s['status']=='measured' for s in states),expected_ranks=8,
                                 captured_request_matches=bool(comparison.get('token_ids_equal') and comparison.get('text_equal'))))
            source=role_dir/'communication-families.csv'
            if not source.is_file():continue
            with source.open() as f:
                for r in csv.DictReader(f):
                    key=(generation,phase,role,cfg['decode_mode'],int(r['rank']),r['family'])
                    grouped.setdefault(key,{})[cfg['layout']]=r
    paired=[]
    for (generation,phase,role,mode,rank,family),layouts in sorted(grouped.items()):
        if set(layouts)!={'split','interleave'}:continue
        a,b=layouts['split'],layouts['interleave']
        row=dict(execution_generation=generation,phase=phase,profile_role=role,decode_mode=mode,rank=rank,family=family,
                 split_physical_die=int(a['physical_die']),interleaved_physical_die=int(b['physical_die']))
        for key in ('tasks','sum_task_us','task_p50_us','task_p95_us','union_us','compute_overlap_us','uncovered_us'):
            row['split_'+key]=a[key];row['interleaved_'+key]=b[key]
        row['interleaved_over_split_task_p50']=float(b['task_p50_us'])/float(a['task_p50_us'])
        row['interleaved_over_split_union_for_equal_task_counts']=(float(b['union_us'])/float(a['union_us'])
            if a['tasks']==b['tasks'] and a['union_us'] and b['union_us'] and float(a['union_us'])>0 else None)
        paired.append(row)
    if paired:
        with (ROOT/'collective-pairs.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=paired[0]);w.writeheader();w.writerows(paired)
    return coverage,paired

def main():
    a={(r['group'],int(r['C'])):float(r['throughput']) for r in csv.DictReader((A/'points.csv').open())} if (A/'points.csv').exists() else {}
    rows=[];attempts=[]
    for p in sorted(path for path in ROOT.glob('*/*x256/C*') if path.is_dir()):
        path=p/'requests.jsonl'
        req=[json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []
        summary=p/'summary.json'
        attempts.append(dict(path=str(p.relative_to(ROOT)),total=len(req),success=sum(r['error'] is None for r in req),
                             failed=sum(r['error'] is not None for r in req),status=read(summary)['status'] if summary.is_file() else 'partial'))
    # Broad enough to include both 1024x256 and 4096x256.
    for file in sorted(ROOT.glob('*/*x256/C*/valid.json')):
        p=file.parent;stage=p.parent.parent.name
        result=read(file); length=int(p.parent.name.partition('x')[0]);c=int(p.name[1:])
        mode='k5' if stage.endswith('dk5') else 'spec0'
        q=result['steady_quantiles_pooled_requests']
        n,prop,acc=result['draft_rounds_proposed_accepted']
        transfer='layerwise' if stage.startswith('ly') else 'whole-request hybrid'
        shape=re.search(r'-(split|interleave)-p(\d+)-d(?:spec0|k5)$',stage)
        if shape is None:raise ValueError(('unknown deployed configuration',stage))
        revision=re.match(r'^(?:t|ly)(\d+)b',stage)
        if revision is None:raise ValueError(('unknown PD execution generation',stage))
        row=dict(stage=stage,execution_generation=int(revision[1]),input_tokens=length,output_tokens=256,C=c,mode=mode,transfer=transfer,placement=shape[1],
                 prefill_budget=int(shape[2]),
                 target_tok_s=result['target_tok_s'],target_tok_s_per_card=result['target_tok_s']/8,
                 aggregate_steady_completed_wire_GBs=result['steady_wire_GBs'],
                 successful=result['successful'],failed=result['failed'],acceptance_rate=acc/prop if prop else None,
                 acceptance_length=1+acc/n if n else None)
        for key,qs in q.items():row.update({key+'_'+k:v for k,v in qs.items()})
        row['host_available_gib_min']=result.get('host_available_gib_min')
        for role,peaks in result.get('peak_by_role',{}).items():
            for k,v in peaks.items():row[role+'_'+k]=v
        baseline=a.get(('dual-'+mode,c)) if length==1024 and '-p8192-' in stage else None
        row['dual_baseline_tok_s']=baseline
        row['vs_dual_sameC_ratio']=row['target_tok_s']/baseline if baseline else None
        rows.append(row)
    if not rows:
        with (ROOT/'points.csv').open('w') as f:
            csv.writer(f).writerow(['stage','execution_generation','input_tokens','output_tokens','C','mode','transfer',
                                    'placement','prefill_budget','target_tok_s','target_tok_s_per_card','aggregate_steady_completed_wire_GBs',
                                    'successful','failed','acceptance_rate','acceptance_length','ttft_s_p50','ttft_s_p95',
                                    'e2e_s_p50','e2e_s_p95','dual_baseline_tok_s','vs_dual_sameC_ratio'])
    if rows:
        with (ROOT/'points.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
        keys=('execution_generation','transfer','placement','prefill_budget','mode','input_tokens','C')
        index={tuple(r[k] for k in keys):r for r in rows}
        paired=[]
        for r in rows:
            for dimension,first,second in [('placement','split','interleave'),('transfer','whole-request hybrid','layerwise'),
                                            ('prefill_budget',8192,2048),('mode','spec0','k5')]:
                if r[dimension]!=first:continue
                match=tuple(second if k==dimension else r[k] for k in keys)
                if match not in index:continue
                other=index[match]
                item=dict(dimension=dimension,first_config=r['stage'],second_config=other['stage'],input_tokens=r['input_tokens'],
                          output_tokens=256,C=r['C'],first_target_tok_s=r['target_tok_s'],second_target_tok_s=other['target_tok_s'],
                          second_over_first_target_tok_s=other['target_tok_s']/r['target_tok_s'])
                for key in ('ttft_s_p95','e2e_s_p95','xfer_bytes_p50','xfer_wall_s_p50','xfer_GBs_p50',
                            'p_queue_s_p95','p_prefill_s_p95','d_queue_minus_p_and_xfer_s_p95','d_decode_s_p95','d_tpot_s_p95'):
                    item['first_'+key]=r[key];item['second_'+key]=other[key]
                paired.append(item)
        if paired:
            with (ROOT/'paired.csv').open('w') as f:
                w=csv.DictWriter(f,fieldnames=paired[0]);w.writeheader();w.writerows(paired)
    (ROOT/'counts.json').write_text(json.dumps(attempts,indent=2)+'\n')
    gates=[]
    diagnostic_timings=[]
    gate_paths=[*ROOT.glob('*/accept/*'),*ROOT.glob('*/*x256/oracle/*')]
    for p in sorted(gate_paths):
        if p.is_dir():
            entry=dict(path=str(p.relative_to(ROOT)),result='pass' if (p/'pass.json').exists() else 'incomplete',
                       producer_response=(p/'p-response.json').exists(),decoder_response=(p/'d-response.json').exists())
            if (p/'output-comparison.json').is_file():
                diff=read(p/'output-comparison.json')
                entry.update(token_ids_equal=diff['token_ids_equal'],text_equal=diff['text_equal'],first_different_index=diff['first_different_index'])
                if not (diff['token_ids_equal'] and diff['text_equal']):entry['result']='output-divergence'
                entry['monolithic_token_at_difference']=diff['monolithic_token_at_first_difference']
                entry['pd_token_at_difference']=diff['pd_token_at_first_difference']
            if (p/'cache-byte-accounting.json').is_file():
                sizes=read(p/'cache-byte-accounting.json')
                entry.update(prefix=sizes['prefix_tokens'],wire_bytes=sizes['all_rank_wire_bytes'],logical_bytes=sizes['all_rank_logical_bytes'])
            if (p/'verified-pages.json').is_file():entry['matched_pages']=len(read(p/'verified-pages.json'))
            if (p/'prompt-work.json').is_file():
                entry['executed_prompt_tokens']={role:sum(r['end']-r['start'] for r in events) for role,events in read(p/'prompt-work.json').items()}
            if (p/'engram-boundary.json').is_file():
                records=read(p/'engram-boundary.json')
                entry['engram_ranks']=len({r['rank'] for r in records})
                entry['engram_lookup_buckets_changed']=sum(r['changed_buckets'] for r in records)
                entry['engram_lookup_buckets_checked']=sum(r['total_buckets'] for r in records)
            if (p/'request-stats.json').is_file() and (p/'transfers.json').is_file():
                st,wire=read(p/'request-stats.json'),read(p/'transfers.json')
                pw,dw=st['p']['finished'][0],st['d']['finished'][0]
                first=min(r['sync_start_ns'] for r in wire)
                last=max(r['sync_end_ns'] for r in wire)
                nbytes=sum(sum(r['bytes_by_target_group']) for r in wire)
                diagnostic_timings.append(dict(request=entry['path'],result=entry['result'],rank_receipts=len(wire),
                        wire_bytes=nbytes,wire_wall_ms=(last-first)*1e-6,wire_GBs=nbytes/(last-first),
                        p_queue_s=pw['queue_s'],p_schedule_to_first_output_s=pw['prefill_s'],d_queue_s=dw['queue_s'],
                        d_schedule_to_first_output_s=dw['prefill_s'],d_decode_s=dw['decode_s'],d_tpot_s=dw['tpot_s']))
            gates.append(entry)
    if diagnostic_timings:
        with (ROOT/'diagnostic-timings.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=diagnostic_timings[0]);w.writeheader();w.writerows(diagnostic_timings)
    control=[]
    for f in sorted([*ROOT.glob('*/direct-controls/*/output-comparison.json'),*ROOT.glob('*/p-first-diagnostics/*/output-comparison.json'),
                     *ROOT.glob('*/seeded-diagnostics/*/output-comparison.json')]):
        data=read(f)
        control.append(dict(path=str(f.parent.relative_to(ROOT)),token_ids_equal=data['token_ids_equal'],text_equal=data['text_equal'],
                       first_different_index=data['first_different_index'],reference_token=data['monolithic_token_at_first_difference'],
                       actual_token=data['pd_token_at_first_difference']))
    if control:(ROOT/'diagnostic-controls.json').write_text(json.dumps(control,indent=2)+'\n')
    (ROOT/'acceptance-status.json').write_text(json.dumps(gates,indent=2)+'\n')
    coverage=[]
    for transfer,stem in (('whole-block','t'),('layerwise','ly')):
        for placement in ('split','interleave'):
            for budget in (8192,2048):
                for mode in ('spec0','k5'):
                    stages=sorted(p for p in ROOT.glob(f'{stem}[0-9]*b{budget}*-{placement}-p{budget}-d{mode}') if p.is_dir())
                    for stage in stages or [None]:
                        cases=[g for g in gates if stage and g['path'].startswith(stage.name+'/accept/')]
                        valid=[r for r in rows if stage and r['stage']==stage.name]
                        rejected=sum(r['result']=='output-divergence' for r in cases)
                        accepted=sum(r['result']=='pass' for r in cases)
                        accepted_all=bool(stage and (stage/'accept/pass.json').exists())
                        state=('not deployed' if stage is None else 'formal complete' if len(valid)==18 else
                               'correctness rejected' if rejected else 'formal in progress or interrupted' if accepted_all else
                               'integrity or transport gate incomplete' if cases else 'deployment or gate pending')
                        incident=stage/'isolated-failure.json' if stage else None
                        isolated=read(incident) if incident and incident.is_file() else {}
                        if isolated and not cases:state=isolated['cause']
                        coverage.append(dict(transfer=transfer,placement=placement,prefill_budget=budget,decode_mode=mode,
                                             stage=stage.name if stage else '',status=state,expected_formal_points=18,
                                             recorded_error=isolated.get('cause',''),producer_healthy_after_error=isolated.get('producer_healthy'),
                                             accepted_oracles=accepted,rejected_output_oracles=rejected,
                                             measured_1024=sum(r['input_tokens']==1024 for r in valid),
                                             measured_4096=sum(r['input_tokens']==4096 for r in valid)))
    with (ROOT/'configuration-coverage.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=coverage[0]);writer.writeheader();writer.writerows(coverage)
    failed_gates=[v['path'] for v in gates if v['result']=='output-divergence']
    backend_errors=ROOT/'failed-http.jsonl'
    telemetry={}
    for deploy in sorted(ROOT.glob('deploy-*')):
        options=[deploy/'telemetry/failures.jsonl',deploy/'runtime/workspace/pd-audit/failures.jsonl']
        failure_file=next((f for f in options if f.exists()),None)
        if failure_file:telemetry[deploy.name]=len(failure_file.read_text().splitlines())
    stats=dict(valid_formal_points=len(rows),planned_formal_points=2*2*2*2*2*9,
               formal_http_requests_completed=sum(a['success'] for a in attempts),formal_http_requests_failed=sum(a['failed'] for a in attempts),
               failed_nonstream_backend_http_calls=len(backend_errors.read_text().splitlines()) if backend_errors.is_file() else 0,
               failed_transport_or_integrity_events_by_deployment=telemetry,
               isolated_configuration_failures={str(f.parent.relative_to(ROOT)):read(f)['cause'] for f in sorted(ROOT.glob('*/isolated-failure.json'))},
               producer_unavailable_for_k5=[f.name for f in sorted(ROOT.glob('*-k5-producer-unavailable.json'))],
               startup_waiters_ended_after_observed_native_failure=[str(f.parent.relative_to(ROOT)) for f in sorted(ROOT.glob('*/startup-waiter-stop.json'))],
               completed_output_controls=len(control),divergent_output_controls=sum(not(v['token_ids_equal'] and v['text_equal']) for v in control),
               completed_gates=sum(v['result']=='pass' for v in gates),divergent_output_gates=failed_gates,
               incomplete_gate_paths=[v['path'] for v in gates if v['result']=='incomplete'],
               window_errors=[p.name for p in sorted(ROOT.glob('pd-window*-error.txt'))],
               stage_driver_error=(ROOT/'stage-driver-error.txt').is_file())
    (ROOT/'attempt-counts.json').write_text(json.dumps(stats,indent=2)+'\n')
    md=['# 910C 单机 1P1D 实测','',f'通过真实传输和冻结单体输出校验后完成的正式点共 {len(rows)} 个。[镜像与 CED 审计](reference-audit.md) · [逐请求验收](acceptance-status.json)','',
        '| 放置与预算 | 长度 | C | target tok/s | 同 8 卡混部比 | TTFT P50/P95 s | 请求 P50/P95 s | KV MiB/P50 ms | P 排队 / prefill P95 s | D 净排队 / decode P95 s | 接受率 |','|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    if gates:
        heading=md[-2:]
        md=md[:-2]+['| 验收请求 | 输出 | 首个差异位置 | 单体 / PD token | 同步完成字节 | 已匹配的页与 plane 数 | P / D 实算提示词 token |',
                    '|---|---|---:|---:|---:|---:|---:|']
        for v in gates:
            diff=v.get('first_different_index')
            ids='—' if diff is None else f"{v.get('monolithic_token_at_difference')} / {v.get('pd_token_at_difference')}"
            work=v.get('executed_prompt_tokens',{})
            status={'pass':'一致','output-divergence':'有差异','incomplete':'验收未完成'}[v['result']]
            md.append(f"| {v['path']} | {status} | {diff if diff is not None else '—'} | {ids} | {v.get('wire_bytes','—')} | {v.get('matched_pages','—')} | {work.get('p','—')} / {work.get('d','—')} |")
        md+=['']+heading
    for r in rows:
        ratio='—' if r['vs_dual_sameC_ratio'] is None else f"{r['vs_dual_sameC_ratio']:.3f}×"
        acc='—' if r['acceptance_rate'] is None else f"{r['acceptance_rate']*100:.2f}%"
        md.append(f"| {r['stage']} | {r['input_tokens']}/256 | {r['C']} | {r['target_tok_s']:.2f} | {ratio} | {r['ttft_s_p50']:.2f}/{r['ttft_s_p95']:.2f} | {r['e2e_s_p50']:.2f}/{r['e2e_s_p95']:.2f} | {r['xfer_bytes_p50']/2**20:.2f}/{1000*r['xfer_wall_s_p50']:.3f} | {r['p_queue_s_p95']:.3f}/{r['p_prefill_s_p95']:.3f} | {r['d_queue_minus_p_and_xfer_s_p95']:.3f}/{r['d_decode_s_p95']:.3f} | {acc} |")
    md+=['','目标吞吐取 D 引擎 generation counter。整块由 D 发起同步读，逐层由 P 在真实设备事件完成后发起同步写。表中传输时间覆盖所有 rank 的首个同步调用至最后一个调用完成。points.csv 另列各 rank 同步调用区间的并集时长、按并集计算的有效带宽，以及 P 提交最后一层前已完成的传输字节。P 计算取引擎 SCHEDULED 至首 token 的时间，包含派发开销。D 排队保留调度器原始值、扣除实际传输调用重叠后的值，以及再扣除 P 排队和执行重叠后的值。表中 D 净排队为第三种口径，重叠区间先合并再扣除。逐请求分解保存在 request-breakdown.jsonl。','',
        '只有匹配相同输入输出、并发、投机模式和主 batch 预算时才计算同 8 卡双副本比值。表中延迟分位数在各点全部有效稳态请求上计算，逐轮中位口径另保存在 valid.json。']
    if (ROOT/'paired.csv').is_file():md+=['','paired.csv 在相同输入输出长度和闭环并发下分别配对放置、传输方式、P 预算和 D 投机模式。每一对保留两侧实际传输量、传输时延、P 计算和 D 解码等分项。交错放置同时改变两个 TP/EP 组的成员和 P 到 D 的物理链路，表中角色耗时可与传输耗时一并核对。']
    if rows:md+=['','points.csv 的 aggregate_steady_completed_wire_GBs 把公共稳态内窗中实际同步完成的所有 rank 字节相加，再除以内窗墙钟时长，最后取三轮中位数。逐请求 xfer_GBs 另用该请求自身的传输区间作为分母。']
    if diagnostic_timings:
        md+=['','diagnostic-timings.csv 单列验收请求的实机同步字节、传输时延以及两端调度和生成时间。此时逐页 SHA 正在运行，正式稳态吞吐另按三轮公共窗口采集。']
    md+=['','configuration-coverage.csv 逐项列出两种传输协议、两种物理放置、两档 P 预算和两种 D 模式，分别统计 1024/256 与 4096/256 的九档正式点。每次独立部署均有单独一行。']
    if control:
        md+=['','diagnostic-controls.json 列出同一实验副本上完整单体、同进程两段 prefill 以及 P 产生首 token 后真实移交缓存的逐请求输出比对。路径对应各对照的原始输入、响应与模型执行位置。']
    from repeatability_report import report as repeats
    repeated,histories=repeats(ROOT)
    if repeated:
        md+=['','monolithic-repeatability.csv 以完整 CID、模式、输入 token IDs 和采样参数配对，列出每一对单体以及每次 PD 对直接单体的首个分叉位置和 token。索引从 0 开始。到达同一 CID 单体之间已出现分叉的位置后，后续差异的归因仍不确定。']
        within=[r for r in repeated if r['comparison']=='same-CID monoliths']
        if within:
            md+=['','| 同一运行进程的容器 CID（前 12 位） | 角色 / 模式 | 语料 | 直接单体次数 | 各对单体的首个分叉下标 |',
                 '|---|---|---|---:|---|']
            for k in sorted({(r['direct_cid'],r['started_at'],r['direct_role'],r['mode'],r['case']) for r in within}):
                values=[r for r in within if (r['direct_cid'],r['started_at'],r['direct_role'],r['mode'],r['case'])==k]
                diffs=', '.join('一致' if v['first_diff_zero_based'] is None else str(v['first_diff_zero_based']) for v in values[:12])
                md.append(f"| {k[0][:12]} | {k[2]} / {k[3]} | {k[4]} | {values[0]['direct_runs']} | {diffs} |")
    if histories:
        md+=['','forwarded-token-history.json 给出 P 的首个采样 token、D 请求中对应的原始 ID 和最近四个 token、D 模型实际执行位置及八个 rank 的 Engram 覆盖。received_as 字段区分 D 末提示词与已经生成的首个输出；后者另存每个 rank 实际送入模型的 token ID、解码模式和调度记录。']
    if any('engram_ranks' in v for v in gates):
        md+=['','acceptance-status.json 的 engram_lookup_buckets_changed 与 engram_lookup_buckets_checked 按真实 rank 和边界位置汇总实际查表桶。每条 engram-boundary.json 另存原镜像和该请求对应的真实 token 历史。']
    rank_links=[]
    b=ROOT.with_name(ROOT.name.replace('-c-pd','-b-interconnect'))
    source=b/'firmware-links.csv'
    physical={}
    if source.is_file():
        with source.open() as data:
            physical={(r['trial'],int(r['source_die']),int(r['destination_die'])):r['firmware_path'] for r in csv.DictReader(data)}
    for f in sorted(ROOT.glob('*/rank-links.json')):
        core=read(f)
        trial=Path(core['topology_source']).parent.name
        for pair in core['pairs']:
            left,right=pair['p_die'],pair['d_die']
            rank_links.append(dict(scenario=f.parent.name,layout=core['layout'],P=core['P'],D=core['D'],
                                   firmware_P_to_D=physical.get((trial,left,right)),firmware_D_to_P=physical.get((trial,right,left)),**pair))
    if rank_links:
        with (ROOT/'rank-links.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=rank_links[0]);w.writeheader();w.writerows(rank_links)
        md+=['','rank-links.csv 按部署列出八对 P/D worker 的宿主 PID、物理卡/die、PCI BDF、NUMA、固件双方向链路类型和握手端口。实际传输回执逐请求核对两端的 rank 端口。']
    traces,comm_pairs=communication()
    if traces:
        md+=['','## 两种放置下的模型集合通信','','原生 torch_npu CPU/NPU Level1 采集固定 1024/256 请求。P 执行 1023 个输入 token。D 包含远端 KV 就绪、末 token 和初始解码。每个 worker 最多采八次调度迭代。表中区分吞吐轮次结束后的采集与数值门槛受阻后的诊断采集。按设备任务名称归类，融合 dispatch/combine 的时间包含算术。','',
             '| 放置 | D 模式 | 角色 | 采集时机 | 含通信设备任务的 rank | 采集请求与单体 token 一致 |',
             '|---|---|---|---|---:|---|']
        for t in traces:
            md.append(f"| {t['placement']} | {t['decode_mode']} | {t['role']} | {t['phase']} | {t['measured_ranks']}/8 | {'是' if t['captured_request_matches'] else '有差异或无回包'} |")
    if comm_pairs:
        md+=['','collective-pairs.csv 按相同角色、D 模式、rank 和算子族配对。各 rank 的原生 trace、设备任务明细和名称分别在 collective-profile 目录。区间并集处理了不同流的重叠。uncovered_us 表示与已识别计算流忙时的差集。','',
             '| 角色 | D 模式 | 设备任务族 | 匹配 rank 数 | 交错/半机的单任务 P50 比值，rank 间中位数 |','|---|---|---|---:|---:|']
        for role,mode,op in sorted({(x['profile_role'],x['decode_mode'],x['family']) for x in comm_pairs}):
            v=[x['interleaved_over_split_task_p50'] for x in comm_pairs if (x['profile_role'],x['decode_mode'],x['family'])==(role,mode,op)]
            md.append(f'| {role} | {mode} | {op} | {len(v)} | {statistics.median(v):.3f}× |')
    from diagnostic_links import measure
    n_transfers,n_placements,n_control_pairs=measure(ROOT)
    if n_transfers:
        md+=['',f'verified-transfer-diagnostics.csv 汇总 {n_transfers} 条完成八 rank 实际传输和逐页哈希校验的请求。每条均列出逻辑和传输字节、实际同步调用的首尾跨度和区间并集、各 rank 的 P50/P95，以及两侧引擎时间。逐层协议另列 40 层的实际完成次数和最后一层提交前已完成的字节。逐层首尾跨度包含层间计算、派发及哈希间隔；区间并集只累计至少一个同步传输调用在执行的时间。']
    if (ROOT/'layerwise-validation.md').is_file():
        md+=['','逐层启动与 SWA 页表问题的实机记录、分配器公式和修复版本见[逐层设备传输验收](layerwise-validation.md)。']
    from k5_counter_report import summarize as k5_diagnostic
    k5_observed,k5_valid=k5_diagnostic(ROOT)
    from patch_matrix_report import summarize as patch_diagnostic
    patch_rows=patch_diagnostic(ROOT)
    if patch_rows:
        md+=['','replica-patch-evidence.csv 按完整 CID 列出只读挂载、真正核对过模块的 rank 数及本部署新编译的修复 IR。启动中断的实例单列实际取得的证据。']
    if (ROOT/'k5-counter-observation-repair.json').is_file() and (ROOT/'serial-retry-window07-split-k5/complete.json').is_file():
        md+=['','一次跨半机 K5 部署的空闲核验捕获了本次异步指标采样器的连接。按完整 CID、源端口及原生 HTTP 日志定位到该次 GET /metrics，改为独立请求前后同步采样后，以新部署完成所有语料的重跑。[连接与修复](k5-counter-observation-repair.json) · [重跑记录](serial-retry-window07-split-k5/complete.json)']
    if k5_observed:
        md+=['',f'k5-diagnostic-acceptance.csv 收录 {k5_observed} 条 K5 短例、单体或正确性请求，其中 {k5_valid} 条在单独请求前后排空，target 计数增量与响应吻合，可以计算提议接受率。表中保留实际提议轮数、提议 token 和接受 token。']
        primary={}
        for row in csv.DictReader((ROOT/'k5-diagnostic-acceptance.csv').open()):
            loc=Path(row['request_evidence'] or '')
            if len(loc.parts)==3 and loc.parts[1]=='accept' and loc.name in ('1024-0','1024-1') and row['valid_isolated_counter']=='True':
                primary.setdefault(loc.parts[0],{})[loc.name]=row
        if primary:
            md+=['','| K5 正确性请求的部署 | 1024-0 接受/提议及接受率 | 1024-1 接受/提议及接受率 |',
                 '|---|---:|---:|']
            for scenario,items in sorted(primary.items()):
                values=[]
                for label in ('1024-0','1024-1'):
                    r=items.get(label)
                    values.append(f"{int(float(r['accepted_tokens']))}/{int(float(r['proposed_tokens']))}（{100*float(r['accepted_over_proposed']):.2f}%）" if r else '—')
                md.append('| '+' | '.join([scenario,*values])+' |')
    if n_placements:
        md+=['',f'verified-placement-diagnostics.csv 按部署轮次、传输协议、预算、D 模式、语料和实际字节配对，列出 {n_placements} 组跨半机与卡内传输观察。每行单列两个部署的输出验收结果。']
    if n_control_pairs:
        md+=['',f'另有 {n_control_pairs} 对实机验收请求分别改变传输协议、P 预算或 D 投机模式。配对要求输入 token IDs、采样参数、目标输出长度、已校验逻辑字节和其余部署维度相同，表中给出两端各自的物理字节、真实 P 分块、时延与输出结果。[协议、预算及投机的诊断对照](verified-diagnostic-comparisons.csv)']
    from diagnostic_resources import summarize as resources
    resource_windows=resources(ROOT)
    if resource_windows:
        md+=['',f'{resource_windows} 个验收窗口保留了主机 MemAvailable 最低值及 P、D 八 die 在同次 npu-smi 采样中的 HBM 合计峰值。两角色的 KV 分配器使用率取各自实际引擎日志中落在同一时间窗的采样最大值，空值表示没有对应采样。短暂峰值可能落在采样之间。[资源采样表](diagnostic-resources.csv)']
    measured_cases={tuple(r[k] for k in ('transfer','placement','prefill_budget','decode_mode')) for r in coverage
                    if r['stage'] and (ROOT/r['stage']/'rank-links.json').is_file()}
    summary=['',f'已取得 {len(measured_cases)}/16 种放置、传输协议、P 预算和 D 模式组合的双端 rank 映射。下表包括各次独立部署，逐请求数据见后表。','',
             '| 冻结语料 | 收到完整输出 | 完成八 rank 传输及页校验 | 逐 token、文本及传输均通过 |',
             '|---|---:|---:|---:|']
    for name,labels in [('23/16 短例',{'short'}),('1024/256 两条',{'1024-0','1024-1'}),('4096/256 长例',{'4096-0'})]:
        chosen=[r for r in gates if Path(r['path']).name in labels]
        summary.append(f"| {name} | {sum('token_ids_equal' in r for r in chosen)} | {sum(bool(r.get('matched_pages') and r.get('wire_bytes')) for r in chosen)} | {sum(r['result']=='pass' for r in chosen)} |")
    current={}
    if n_transfers:
        with (ROOT/'verified-transfer-diagnostics.csv').open() as file:
            for item in csv.DictReader(file):
                if int(item['generation'])>=7:
                    current.setdefault(item['scenario'],{})[item['request']]=item
    if current:
        required={'short','1024-0','1024-1','4096-0'}
        completed=[items for items in current.values() if required<=set(items)]
        rejected=sum(any(case[k]['exact_output']!='True' for k in ('short','1024-0','1024-1')) for case in completed)
        equal_long=sum(case['4096-0']['exact_output']=='True' for case in completed)
        divergent_main=sum(case[k]['exact_output']!='True' for case in completed for k in ('1024-0','1024-1'))
        lead=(f'本轮 {len(completed)} 个独立配置取得全部四条语料的双端响应和八 rank 逐页校验。'
              f'{2*len(completed)} 条 1024/256 主验收中有 {divergent_main} 条相对冻结单体出现分叉。'
              f'{equal_long}/{len(completed)} 个配置的 4096/256 长例全部 token 与文本一致。')
        if completed and rejected==len(completed) and not rows:
            lead+='因此 PD 整机吞吐、C1–C256 请求分位数和同八卡双副本吞吐比仍待正确性验收通过后测量。'
        lead+=' [逐个配置的门槛与测点](configuration-coverage.csv)'
        summary[0:0]=['',lead]
        if histories and (ROOT/'tail-diagnosis.md').is_file():
            history='在相同 CID、输入 IDs 和贪心设置下，直接单体的重复输出也有分叉。逐对记录给出每次 PD 对各次单体的首个差异位置。首 token 交接试验另核对 P 采样 ID、D 在生成位置实际消费的 ID、其前序 token 和 D 本地实算提示词量。'
            summary[2:2]=['',history+' [同 CID 重复与交接位置](tail-diagnosis.md) · [全部逐对比较](monolithic-repeatability.csv) · [八 rank 的首 token 历史](forwarded-token-history.json)']
        summary+=['','## 物理放置、协议与分块预算的同轮验收','',
                  '下表纳入已返回四条完整响应、八个 rank 全部通过缓存校验的每次部署。输出一栏为相对冻结单体的首个差异下标，从 0 开始。P/D 列取 4096 请求的真实模型执行区间，右端位置不包含在该区间。','',
                  '| 协议 | P/D 放置 | P 预算 | D 模式 | 短例 | 1024-0 | 1024-1 | 4096-0 | 长请求的 P / D 实算区间 |',
                  '|---|---|---:|---|---:|---:|---:|---:|---|']
        for stage,items in sorted(current.items()):
            labels=('short','1024-0','1024-1','4096-0')
            if any(key not in items for key in labels):continue
            long=items['4096-0']
            outcomes=['一致' if items[k]['exact_output']=='True' else items[k]['first_difference'] or '仅文本不同' for k in labels]
            protocol='逐层' if long['transfer']=='layerwise' else '整块'
            layout='卡内交错' if long['placement']=='interleave' else '跨半机'
            ranges=f"{long['p_confirmed_prompt_ranges']} / {long['d_confirmed_prompt_ranges']}"
            summary.append('| '+' | '.join([protocol,layout,long['budget'],long['decode_mode'],*outcomes,ranges])+' |')
        summary+=['','逐请求的 P 排队与计算、D 原始和扣除 P/传输重叠后的排队、解码、TPOT，以及从两端首次入队到 D 首/末 token 的耗时均以同一宿主单调时钟记录。验收请求使用非流式接口，后两列是引擎时间。正式流式客户端 TTFT 和端到端分位数需通过验收后测量。[传输、执行区间与耗时明细](verified-transfer-diagnostics.csv)']
    md[3:3]=summary
    (ROOT/'RESULT.md').write_text('\n'.join(md)+'\n')
if __name__=='__main__':main()
