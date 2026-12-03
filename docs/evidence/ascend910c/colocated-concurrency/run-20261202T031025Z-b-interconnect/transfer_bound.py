"""Calculate a bandwidth-only lower-bound estimate using actual allocated request pages."""
import csv,json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
samples=list(csv.DictReader((ROOT/'links.csv').open()))
selected=json.loads((ROOT/'attempt-counts.json').read_text())['measurement_trial']
if not selected or not (ROOT/selected/'complete.json').is_file() or {r['trial'] for r in samples}!={selected}:
    raise RuntimeError('one complete physical interconnect trial required')
marker=json.loads((ROOT/'B-cache-complete.json').read_text())
cache_probe=Path(marker['directory']).parent.name
if not cache_probe.startswith('deploy-'):raise RuntimeError('invalid model probe directory')
sets=json.loads((ROOT/cache_probe/'request-cache/bytes.json').read_text())
if sorted(v['prompt_tokens_computed'] for v in sets)!=[23,1023,1024,4095,4096]:
    raise RuntimeError('request-cache boundary coverage')
rows=[]
for query in sets:
    for family in ('cross','intra','same'):
        picked=[x for x in samples if x['family']==family and int(x['n_pairs'])==8 and x['layout']=='block' and x['direction']=='forward']
        if len(picked)!=7:continue
        peak=max(picked,key=lambda r:float(r['aggregate_GBs']))
        actual=query['all_rank_slot_bytes'];card_bytes=query['all_rank_plane_bytes']
        rows.append(dict(link_trial=selected,request_cache_probe=cache_probe,prompt_computed=query['prompt_tokens_computed'],family=family,padded_payload_bytes=actual,
            logical_plane_bytes=card_bytes,measured_max_8pair_GBs=float(peak['aggregate_GBs']),peak_message_bytes=int(peak['bytes_per_direction']),
            bandwidth_only_lower_bound_ms=actual/(float(peak['aggregate_GBs'])*1e6),
            logical_plane_bandwidth_only_lower_bound_ms=card_bytes/(float(peak['aggregate_GBs'])*1e6)))
with (ROOT/'transfer-bound.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
md=['## 实际请求缓存与带宽下界估算','',f'互联带宽来自 {selected}，请求缓存来自 {cache_probe}。','',
    '使用真实单体权重、已完成请求的 block table、各 rank 实际 tensor shape、dtype 与 slot stride 计算。长和短输入分别保留完整 prefill 与固定连接器 N−1 边界。只计请求占用的非空页。逻辑 plane 按内容字节计，传输分子按物理 slot 整页计并去除 KV/Indexer 的同槽重复。','',
    '| P 已计算 token | 路径 | 全 rank 整页 MiB | 其中逻辑 plane MiB | 八对最佳实测 GB/s | 整页下界 ms | 有效 plane 下界 ms |','|---:|---|---:|---:|---:|---:|---:|']
for r in rows:
    if r['prompt_computed'] in (1023,4095):md.append(f"| {r['prompt_computed']} | {r['family']} | {r['padded_payload_bytes']/2**20:.3f} | {r['logical_plane_bytes']/2**20:.3f} | {r['measured_max_8pair_GBs']:.2f} | {r['bandwidth_only_lower_bound_ms']:.3f} | {r['logical_plane_bandwidth_only_lower_bound_ms']:.3f} |")
md+=['','下界估算取本次同一放置方向七档整块测量的最佳八对总带宽，忽略启动、分块、握手和调度开销。实际 PD 传输时间需要引擎实测。']
md+=['','| 已计算 token | SWA MiB | C2/C1 long KV MiB | Indexer K/scale MiB | FP32 state ring MiB |',
     '|---:|---:|---:|---:|---:|']
for query in sets:
    if query['prompt_tokens_computed'] not in (1023,4095):continue
    families=('DeepseekV41SWASpec','DeepseekV41FullSpec','DeepseekV41IndexerSpec','DeepseekV41CompressorStateSpec')
    totals=[sum(rank['logical_plane_page_bytes'][k] for rank in query['ranks']) for k in families]
    if sum(totals)!=query['all_rank_plane_bytes']:raise RuntimeError('four-class byte count differs')
    md.append('| '+str(query['prompt_tokens_computed'])+' | '+' | '.join(f'{v/2**20:.3f}' for v in totals)+' |')
(ROOT/'request-bound.md').write_text('\n'.join(md)+'\n')
