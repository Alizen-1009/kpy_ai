"""Recompute/validate local A tables from the retained untouched client artifacts."""
import csv, gzip, json, pathlib, statistics as st
from collections import Counter
R=pathlib.Path(__file__).resolve().parent

def read_rows(directory,name):
    f=directory/name
    if f.is_file(): return [json.loads(x) for x in f.read_text().splitlines()]
    with gzip.open(str(f)+'.gz','rt') as s: return list(map(json.loads,s))
def fields(s): return list(s.values()) if s else []
def one(stage,cdir):
    config=json.loads((cdir/'config.json').read_text()); s=json.loads((cdir/'summary.json').read_text()); requests=read_rows(cdir,'requests.jsonl'); ms=read_rows(cdir,'metrics.jsonl'); c=config['concurrency']
    cal=s['calibration']; good_cal=cal.get('generation_deltas')==[512.] and cal['drained']['successful']==2
    rows=[]
    for rep in s['repeats']:
        tag=f"repeat-{rep['repeat']}"; rr=[r for r in requests if r['run']==tag]; samples=[m for m in ms if m['run']==tag]; ss=rep.get('steady',{}); comp=ss.get('completed',{}); ds=rep.get('drained_all',{}); dr=rep.get('drained_generation_deltas'); ok=[r for r in rr if not r['error']]; err=[r for r in rr if r['error']]; assert all(r['http_status']==200 and r['finish_reason']=='length' and r['usage']['prompt_tokens']==1024 and r['usage']['completion_tokens']==256 for r in ok)
        status = not rep['issues'] and bool(ss) and good_cal and dr==[len(ok)*256.] and not err
        if status:
            assert ss['source']=='generation_counter' and rep['peak_inflight']==c and rep['workers_warmed']==c and ss['inner_successful']>=2*c and ss['common_inner_s']>=config['seconds'] and abs(ss['tok_s']-sum(ss['generation_deltas'])/(ss['end_s']-ss['start_s']))<1e-8
        p=(ss or rep.get('partial_steady',{})).get('sampled_peaks_by_endpoint',[{}])[0]
        def perc(field,q):return comp.get(field,{}).get(q)
        obs=[(m, e['series']) for m in samples if m['phase'].startswith('steady') for e in m['samples'] if not e['error']]
        cp=[m for m,_ in obs]; cpu=(cp[-1]['client_cpu_s']-cp[0]['client_cpu_s'])/(ss['end_s']-ss['start_s']) if ss else None
        rows.append(dict(stage=stage,C=c,repeat=rep['repeat'],repeat_pass=status,level_status=s['status'],inner_s=ss.get('common_inner_s'),inner_ok=ss.get('inner_successful'),source=ss.get('source'),tok_s=ss.get('tok_s'),req_s=comp.get('successful_req_s'),drained_tok_s=ds.get('usage_tok_s'),ttft_p50_s=perc('success_ttft_s','p50'),ttft_p95_s=perc('success_ttft_s','p95'),lat_p50_s=perc('success_elapsed_s','p50'),lat_p95_s=perc('success_elapsed_s','p95'),mean_interval_p50_s=perc('mean_output_interval_proxy_s','p50'),mean_interval_p95_s=perc('mean_output_interval_proxy_s','p95'),peak_inflight=rep.get('peak_inflight'),run_max=p.get('num_requests_running'),wait_max=p.get('num_requests_waiting'),kv_max=p.get('kv_cache_usage_perc'),preempt=(ss.get('preemption_deltas') or [None])[0],steady_ok=comp.get('successful'),all_ok=len(ok),failed=len(err),timeouts=sum(r['error_type']=='TimeoutError' for r in err),error_types=str(dict(Counter(r['error_type'] for r in err))),warmup_s=rep.get('warmup_s'),drain_s=rep.get('drain_s'),client_cpu_cores_steady=cpu,client_socket_peak=max((m['peak_client_sockets'] for m in samples),default=None),watchdog_lag_max_s=max((m['max_watchdog_tick_lag_s'] for m in samples),default=None),issues='; '.join(rep.get('issues',[]))))
    if s['status']=='complete':assert all(r['repeat_pass'] for r in rows) and len(rows)==s['requested_repeats']
    return rows

def main():
    rows=[]; stages=[]
    for stage in ['A-pilot-01','A-measure-01']:
        for c in sorted((R/stage).glob('C[0-9]*'),key=lambda d:int(d.name[1:]) if d.is_dir() else 10000):
            if c.is_dir() and (c/'summary.json').exists(): rows.extend(one(stage,c))
        stages.append((stage,sorted(set(r['C'] for r in rows if r['stage']==stage))))
    with (R/'rounds.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    def num(v):return '—' if v is None else f'{v:.2f}'
    lines=['# A 实测数据表','', '主指标是服务端 target generation 计数除以共同稳态窗口；延迟是该窗内成功完成请求的统计量。正式档只列通过 3 次的中位数；失败档及 pilot 不参与正式排名。`req/s` 按完成落窗；`整轮 tok/s` 包含预热和排空。run/wait 为稳态采样最大值，各自取峰（不要求同一时刻）。','']
    for stage,cs in stages:
        lines.extend([f'## {stage}', '', '| C | 状态 | 稳态 tok/s | 每物理卡 tok/s | req/s | 整轮 tok/s | TTFT P50/P95 (s) | 端到端 P50/P95 (s) | running/waiting | 已验证/失败（全轮） |','|---:|---|---:|---:|---:|---:|---|---|---|---:|'])
        for c in cs:
            rs=[r for r in rows if r['stage']==stage and r['C']==c]; ok=len(rs)==(3 if stage=='A-measure-01' else 1) and all(r['level_status']=='complete' and r['repeat_pass'] for r in rs)
            def md(k):return st.median(r[k] for r in rs) if ok else None
            v=md('tok_s'); pair=lambda field:'/'.join(num(md(field+'_p'+q+'_s')) for q in ('50','95')); peak=lambda k:max((r[k] for r in rs if r[k] is not None),default='—'); counts='/'.join(str(sum(r[k] for r in rs)) for k in ('all_ok','failed'))
            lines.append(f'| {c} | {"通过" if ok else "不完整"} | {num(v)} | {num(v/4 if ok else None)} | {num(md("req_s"))} | {num(md("drained_tok_s"))} | {pair("ttft")} | {pair("lat")} | {peak("run_max")}/{peak("wait_max")} | {counts} |')
        lines.append('')
    (R/'TABLE.md').write_text('\n'.join(lines)+'\n')
if __name__=='__main__':main()
