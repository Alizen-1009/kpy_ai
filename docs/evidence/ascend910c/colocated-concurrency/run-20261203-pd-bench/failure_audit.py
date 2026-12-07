"""Bind failed closed-loop requests to the producer, eight wire receipts, and the D logs."""
import gzip
import json
import re
from collections import Counter, defaultdict


TRACE = re.compile(r'pb-[0-9a-f]{32}')
RANK = re.compile(r'Worker_TP(\d+)')
TRACKER = 'finish req not in reqs to process'


def lines(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt', errors='replace') as src:
        for line in src:
            if line.strip():
                yield line


def inspect_point(point, summary, input_tokens):
    saved = point/'failed-request-audit.json'
    if saved.is_file():
        return json.loads(saved.read_text())
    log = point.parent/(point.name+'-D.log.gz')
    front = point.parent/'frontend-admissions.jsonl'
    all_files = [point/'requests.jsonl',front,log,point/'p-prompt-work.jsonl.gz',point/'d-prompt-work.jsonl.gz']
    all_files.extend(point/f'x{r}.jsonl.gz' for r in range(8))
    if not all(f.is_file() for f in all_files) or not point.with_suffix('.exit.json').is_file():
        return None
    requests = [json.loads(l) for l in lines(point/'requests.jsonl')]
    errors = [r for r in requests if r.get('error')]
    failed_seqs = {r['seq'] for r in errors}
    admissions = defaultdict(list)
    for l in lines(front):
        r = json.loads(l)
        if r['seq'] in failed_seqs:
            admissions[r['seq']].append(r)
    events = {}
    unbound = []
    for r in errors:
        start = summary['client_origin_monotonic_s'] + r['start_s']
        possible = [e for e in admissions[r['seq']] if -.01 <= e['start_ns']/1e9 - start < 60]
        if len(possible) != 1:
            unbound.append(r['seq'])
            continue
        rid = possible[0]['rid']
        events[rid] = dict(seq=r['seq'],run=r['run'],error=r['error'],elapsed_s=r['elapsed_s'],
                           p_work=[],d_work=[],wire_bytes_by_rank={},tracker_error_ranks=[])
    for role in ('p','d'):
        for line in lines(point/(role+'-prompt-work.jsonl.gz')):
            r = json.loads(line)
            m = TRACE.search(r['rid'])
            if m and m[0] in events:
                events[m[0]][role+'_work'].append([r['start'],r['end']])
    for rank in range(8):
        for line in lines(point/f'x{rank}.jsonl.gz'):
            r = json.loads(line)
            m = TRACE.search(r['p_request'])
            if m and m[0] in events and r['rank'] == rank:
                counts = r['bytes_by_target_group']
                if len(counts)==12 and min(counts)>0:
                    events[m[0]]['wire_bytes_by_rank'][str(rank)] = sum(counts)
    for line in lines(log):
        if TRACKER in line:
            m,rank = TRACE.search(line),RANK.search(line)
            if m and rank and m[0] in events:
                events[m[0]]['tracker_error_ranks'].append(int(rank[1]))
    for e in events.values():
        e['tracker_error_ranks'] = sorted(set(e['tracker_error_ranks']))
    def full_producer(e):
        cursor = 0
        for lo,hi in sorted(e['p_work']):
            if cursor!=lo or hi<=lo:
                return False
            cursor = hi
        return cursor == input_tokens-1
    def stopped_after_wire(e):
        return full_producer(e) and len(e['wire_bytes_by_rank'])==8 and not e['d_work']
    result = dict(success=sum(not r.get('error') for r in requests),failed=len(errors),
                  errors_by_type=dict(Counter(r['error_type'] for r in errors)),
                  bound=len(events),unbound_seqs=unbound,
                  failed_with_complete_p_and_wire_and_no_d_work=sum(stopped_after_wire(e) for e in events.values()),
                  same_path_with_tracker_error=sum(stopped_after_wire(e) and bool(e['tracker_error_ranks']) for e in events.values()),
                  requests=events,scope='Client file includes calibration and attempts. Raw point D event and wire logs end at driver shutdown.')
    tmp = saved.with_suffix('.tmp')
    tmp.write_text(json.dumps(result,indent=2)+'\n')
    tmp.replace(saved)
    return result
