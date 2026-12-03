"""Aggregate unique host completion spans. Shared eight-link spans are counted once."""
import csv,json,math,re,statistics,sys
from collections import Counter,defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parent
MED=statistics.median
def p95(xs):return sorted(xs)[math.ceil(.95*len(xs))-1]
def firmware_matrix(path):
    physical={}
    ids=[]
    for line in path.read_text().splitlines():
        fields=line.split()
        if not fields or not re.fullmatch(r'Phy-ID\d+',fields[0]):continue
        if all(re.fullmatch(r'Phy-ID\d+',t) for t in fields):
            ids=[int(t[6:]) for t in fields]
            continue
        src=int(fields[0][6:])
        if len(fields)!=len(ids)+1:raise ValueError(('topology width',src,fields))
        for dst,kind in zip(ids,fields[1:]):physical[src,dst]=kind
    if sorted(ids)!=list(range(16)) or len(physical)!=256 or any(physical[i,i]!='X' for i in ids):
        raise ValueError('incomplete 16-die firmware matrix')
    return physical
def output_csv(path,rows):
    if rows:
        with path.open('w') as f:
            w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    elif path.exists():
        path.write_text('')
def main():
    groups=defaultdict(dict);hbm=[];hbm_seen=set();skipped=[]
    candidates=sorted(ROOT.glob('trial*/work'),key=lambda p:int(p.parent.name.removeprefix('trial')))
    complete=[p for p in candidates if (p.parent/'complete.json').is_file()]
    partial=[p for p in candidates if (p/'hbm.jsonl').is_file() or any(p.glob('*.csv'))]
    chosen=(complete or partial)[-1:] if complete or partial else []
    chosen_trial=chosen[0].parent.name if chosen else None
    matrix=firmware_matrix(chosen[0].parent/'npu-topo.txt') if chosen else {}
    output_csv(ROOT/'firmware-links.csv',[dict(trial=chosen_trial,source_die=s,destination_die=t,firmware_path=k)
               for (s,t),k in sorted(matrix.items())])
    for folder in chosen:
        for path in sorted(folder.glob('*.csv')):
            for row in csv.DictReader(path.open()):
                if not row.get('end1_ns'):continue
                identity=tuple(row[k] for k in ('family','pairs','direction','layout','bytes_per_dir','chunk','stride','parts'))
                key=(path.parent.parent.name,*identity)
                rep=int(row['repeat'])
                obs=groups[key].setdefault(rep,dict(spans=[],pair_ids=[],begins=[],ends=[],first=int(row['first_ns']),last=int(row['last_ns']),bytes=int(row['completed_bytes'])))
                obs['spans'].append(max(int(row['end0_ns']),int(row['end1_ns']))-min(int(row['start0_ns']),int(row['start1_ns'])))
                obs['begins'].append(min(int(row['start0_ns']),int(row['start1_ns'])))
                obs['ends'].append(max(int(row['end0_ns']),int(row['end1_ns'])))
                obs['pair_ids'].append((int(row['die0']),int(row['die1'])))
        if (folder/'hbm.jsonl').exists():
            hs=defaultdict(dict)
            for line in (folder/'hbm.jsonl').read_text().splitlines():
                v=json.loads(line)
                reps=hs[v['die'],v['op'],v['input_bytes'],v['read_bytes'],v['write_bytes']]
                if v['repeat'] in reps:raise ValueError(('duplicate HBM sample',folder,v))
                reps[v['repeat']]=v['wall_ns']
            for key,reps in hs.items():
                if set(reps)!=set(range(1,22)) or key in hbm_seen:
                    skipped.append([['HBM',folder.parent.name,*key],'incomplete or already verified'])
                    continue
                hbm_seen.add(key)
                die,op,size,r,w=key
                vals=list(reps.values())
                hbm.append(dict(trial=folder.parent.name,die=die,operation=op,input_bytes=size,median_ms=MED(vals)/1e6,p95_ms=p95(vals)/1e6,read_GBs=r/MED(vals),write_GBs=w/MED(vals),sum_GBs=(r+w)/MED(vals)))
    rows=[]; pairs_raw=[]; seen={}
    for key,reps in groups.items():
        trial,family,pairs,dir_s,layout,n_s,chunk,stride,parts=key
        pair_names=pairs.split('+'); count=len(pair_names);n=int(n_s);direction=int(dir_s)
        if set(reps)!=set(range(1,22)) or any(len(x['spans'])!=count for x in reps.values()):skipped.append([key,'incomplete']);continue
        if key[1:] in seen:skipped.append([key,'previous valid matched run retained']);continue
        elapsed=[v['last']-v['first'] for v in reps.values()]
        payload=n*count*(2 if direction==2 else 1)
        assert all(v['bytes']==payload and len(set(v['pair_ids']))==count for v in reps.values())
        all_overlap=[max(0,min(v['ends'])-max(v['begins']))/(v['last']-v['first']) for v in reps.values()]
        row=dict(trial=trial,family=family,pairs=pairs,n_pairs=count,direction=['forward','reverse','bidirectional'][direction],
                 layout=layout,bytes_per_direction=n,chunk_bytes=int(chunk),stride_bytes=int(stride),chunks=int(parts),repeats=21,
                 payload_bytes_completed_per_repeat=payload,p50_ms=MED(elapsed)/1e6,p95_ms=p95(elapsed)/1e6,
                 aggregate_GBs=payload/MED(elapsed),per_pair_GBs=payload/MED(elapsed)/count,
                 host_overlap_fraction_median=MED(all_overlap),isolated_sum_GBs=None,concurrent_efficiency=None)
        row['firmware_paths']=','.join(sorted({matrix[tuple(map(int,p.split('-')))] for p in pair_names}))
        seen[key[1:]]=row;rows.append(row)
        for pair in pair_names:
            dies=tuple(int(v) for v in pair.split('-'))
            own=[v['spans'][v['pair_ids'].index(dies)] for v in reps.values()]
            pair_bytes=n*(2 if direction==2 else 1)
            pairs_raw.append(dict(trial=trial,family=family,simultaneous_pairs=pairs,n_pairs=count,pair=pair,
                                  direction=row['direction'],layout=layout,bytes_per_direction=n,chunk_bytes=int(chunk),
                                  stride_bytes=int(stride),payload_bytes_completed_per_pair=pair_bytes,
                                  own_pair_p50_ms=MED(own)/1e6,own_pair_p95_ms=p95(own)/1e6,own_pair_GBs=pair_bytes/MED(own),
                                  firmware_path=matrix[dies],isolated_pair_GBs=None,concurrent_over_isolated_GBs=None))
    for r in rows:
        if r['n_pairs']<=1:continue
        matches=[v for v in rows if v['n_pairs']==1 and v['pairs'] in r['pairs'].split('+') and all(v[k]==r[k] for k in ('family','direction','layout','bytes_per_direction','chunk_bytes','stride_bytes'))]
        if len(matches)==r['n_pairs']:
            r['isolated_sum_GBs']=sum(v['aggregate_GBs'] for v in matches)
            r['concurrent_efficiency']=r['aggregate_GBs']/r['isolated_sum_GBs']
    match_fields=('family','pair','direction','layout','bytes_per_direction','chunk_bytes','stride_bytes')
    isolated={tuple(v[k] for k in match_fields):v['own_pair_GBs'] for v in pairs_raw if v['n_pairs']==1}
    for r in pairs_raw:
        if r['n_pairs']>1:
            ref=isolated.get(tuple(r[k] for k in match_fields))
            if ref is not None:
                r['isolated_pair_GBs']=ref
                r['concurrent_over_isolated_GBs']=r['own_pair_GBs']/ref
    output_csv(ROOT/'links.csv',rows);output_csv(ROOT/'hbm.csv',hbm)
    output_csv(ROOT/'links-by-pair.csv',pairs_raw)
    (ROOT/'omissions.json').write_text(json.dumps(skipped,indent=2)+'\n')
    trials=[]
    for trial in sorted(p for p in ROOT.glob('trial*') if p.is_dir()):
        exit_path=trial/'exit.json'
        state=json.loads(exit_path.read_text())['State'] if exit_path.is_file() else {}
        code=state.get('ExitCode')
        valid=(trial/'complete.json').is_file()
        protocol=trial/'protocol.json'
        trials.append(dict(trial=trial.name,exit_code=code,oom_killed=state.get('OOMKilled'),validated=valid,
                           selected_for_report=trial.name==chosen_trial,
                           protocol_id=json.loads(protocol.read_text())['id'] if protocol.is_file() else None,
                           container_failure=code is not None and (code!=0 or bool(state.get('OOMKilled')))))
    probes=[]
    for deploy in sorted(p for p in ROOT.glob('deploy-*') if p.is_dir()):
        path=deploy/'request-cache/bytes.json'
        errors=deploy/'request-cache/failed-requests.jsonl'
        probes.append(dict(deployment=deploy.name,request_sizes_verified=len(json.loads(path.read_text())) if path.is_file() else 0,
                           http_failures=len(errors.read_text().splitlines()) if errors.is_file() else 0))
    counts=dict(trials=trials,measurement_trial=chosen_trial,failed_containers=sum(t['container_failure'] for t in trials),
                run_driver_error=(ROOT/'stage-driver-error.txt').is_file(),request_cache_probes=probes,
                valid_link_configs=len(rows),possible_link_configs=1827,valid_hbm_configs=len(hbm),possible_hbm_configs=144)
    (ROOT/'attempt-counts.json').write_text(json.dumps(counts,indent=2)+'\n')
    md=['# 910C HCCL 点对点与 HBM 实测','',f'已验证 {len(rows)} 个链路配置和 {len(hbm)} 个 HBM 配置。每个配置 3 次预热、21 次测量。每次传输前，发送端在首尾写入本次与本方向独有的标记。计时至所有流同步完成为止，接收端随后逐次核对两个标记。每组 21 次测量结束后，另外逐字节核验各目标有效载荷，并在每个跨步空隙抽查 64 个保护字节。attempt-counts.json 保留试次数和失败计数。','',
        '三种布局为整块、固定粒度分块、八块间隔一个空块的跨步传输。单次字节数为 64 KiB、256 KiB、1 MiB、4 MiB、16 MiB、64 MiB、256 MiB。方向按 pairs 字段左到右、右到左和并发双向。GB/s 使用十进制。八对整机分母取最早 rank 开始至最后 rank 同步完成的共同墙钟区间，吞吐分子为 HCCL 成功传递并校验的应用层字节。','',
        '| 256 MiB 整块，两端 | 方向 | 同时链路 | 有效 GB/s | P50 / P95 ms | 并发 / 单链路带宽之和 |',
        '|---|---|---:|---:|---:|---:|']
    for r in rows:
        if r['layout']=='block' and r['bytes_per_direction']==256<<20 and (r['n_pairs']==8 or r['pairs'] in ('0-1','0-2','0-8','0-4','0-6')):
            et='—' if r['concurrent_efficiency'] is None else f"{r['concurrent_efficiency']:.3f}"
            md.append(f"| {r['pairs']} | {r['direction']} | {r['n_pairs']} | {r['aggregate_GBs']:.2f} | {r['p50_ms']:.3f} / {r['p95_ms']:.3f} | {et} |")
    if chosen_trial:
        md+=['',f'本表及三个带宽 CSV 均取自同一次 {chosen_trial}。每次试验独立保存编译与测试源码、镜像及协议摘要。[协议记录]({chosen_trial}/protocol.json)']
        links=Counter(v for (s,t),v in matrix.items() if s<t)
        md+=['',f"固件实际报告 {', '.join(f'{n} 对 {k}' for k,n in sorted(links.items()))}。firmware-links.csv 逐方向保留全部 16×16 个单元。"]
    md+=['','links.csv 保留全部布局、尺寸、方向及同步计时。links-by-pair.csv 单独使用每对 die 自身的收发完成时间，列出八对并发时各对的 P50/P95、有效 GB/s 及相对该对独跑的带宽比。host_overlap_fraction_median 描述各对主机提交至完成区间的交集，设备内核重叠程度需要设备时间线。hbm.csv 的 copy/add 分别列读、写及两者之和，sum 含归约开销。','']
    if hbm:
        md+=['| HBM，1 GiB 输入 | die 间中位读 GB/s | die 间中位写 GB/s | 读写合计 GB/s |','|---|---:|---:|---:|']
        for op in ('copy','add','sum'):
            v=[r for r in hbm if r['operation']==op and r['input_bytes']==1<<30]
            if v:md.append(f"| {op} | {MED(r['read_GBs'] for r in v):.1f} | {MED(r['write_GBs'] for r in v):.1f} | {MED(r['sum_GBs'] for r in v):.1f} |")
    if (ROOT/'request-bound.md').exists():md+=['',(ROOT/'request-bound.md').read_text()]
    if probes:
        md+=['','## 真实请求字节探针与补丁验收','',
             '| 探针 | 只读修复模块 | 实核 rank | 本部署新编译 IR | 已取得字节数的输入长度数 | 失败请求 |',
             '|---|---|---:|---:|---:|---:|']
        for probe in probes:
            dep=ROOT/probe['deployment']
            if not (dep/'ready.json').is_file():continue
            ready=json.loads((dep/'ready.json').read_text())
            module=[m for m in ready['container']['Mounts'] if m['Destination'].endswith('/compressor_triton.py')]
            proof=json.loads((dep/'compiled.json').read_text()) if (dep/'compiled.json').is_file() else {}
            ranks={r['rank'] for r in ready['rank_overlay'] if r['sha256']==proof.get('sha256')}
            ir=sum(bool(v['patched_kernel_location'] and v['one_dimensional_patch_locs']) for v in proof.get('entries',[]))
            ro=len(module)==1 and not module[0]['RW']
            md.append(f"| [{dep.name}]({dep.name}/ready.json) | {'已核实' if ro else '待核实'} | {len(ranks)}/8 | [{ir}]({dep.name}/compiled.json) | {probe['request_sizes_verified']} | {probe['http_failures']} |")
        if (ROOT/'deploy-bytes01/request-cache/failed-requests.jsonl').is_file() and (ROOT/'deploy-bytes02/request-cache/bytes.json').is_file():
            md+=['','第一次 23-token 请求返回 HTTP 500。探针把 DeepseekV41FullSpec 当成含有 kv_cache_specs 的组合对象。修复类型处理后，新容器完成五种输入长度的实际页表采集。[首轮原始日志](deploy-bytes01/engine.log.gz) · [成功请求的逐 rank 字节](deploy-bytes02/request-cache/bytes.json)']
    for path in sorted(ROOT.glob('trial*/pci-numa.json')):
        rows_numa=json.loads(path.read_text())
        status_path=path.parent/'npu-topo-status.json'
        status=json.loads(status_path.read_text()) if status_path.is_file() else {}
        md+=['',f"## {path.parent.name} 的设备放置",'',
             f"npu-smi 拓扑命令退出码为 {status.get('exit','未知')}。设备互联矩阵和固件图例保存在 {path.parent.name}/npu-topo.txt，lspci 树与主机 CPU 信息保存在 {path.parent.name}/topology.jsonl。",'',
             '| 物理卡 | die | PCI BDF | NUMA | 本地 CPU |','|---:|---:|---|---:|---|']
        for key,v in sorted(rows_numa.items(),key=lambda kv:int(kv[0])):
            md.append(f"| {v['card']} | {key} | {v['bus']} | {v['numa_node']} | {v['local_cpulist']} |")
        if all(v['numa_node']=='-1' for v in rows_numa.values()):
            topo=[json.loads(l) for l in (path.parent/'topology.jsonl').read_text().splitlines()]
            cpu=next(r['stdout'] for r in topo if r['argv']==['lscpu'])
            node_lines=[l.strip() for l in cpu.splitlines() if re.match(r'NUMA node\d+ CPU\(s\):',l)]
            md+=['','所有设备的内核 PCI numa_node 都为 −1，表示内核未公布设备所属 NUMA 节点。主机 lscpu 的 CPU 分组为 '+', '.join(' '.join(l.split()) for l in node_lines)+'。']
    ancestry=ROOT/'pci-ancestry.json'
    if ancestry.is_file():
        tree=json.loads(ancestry.read_text())
        exposed={n['kernel']['numa_node'] for die in tree['dies'].values() for n in die['chain'][1:]}-{None,'-1'}
        md+=['',f"已沿 16 个设备的 sysfs 路径复核 PCI 上游与固件节点。上游公布的非负 NUMA 编号为 {', '.join(sorted(exposed)) if exposed else '零个'}。附有 CPU 列表和节点距离矩阵。[核验记录](pci-ancestry.json)"]
    (ROOT/'RESULT.md').write_text('\n'.join(md)+'\n')
if __name__=='__main__':main()
