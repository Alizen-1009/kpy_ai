"""Cross-check request ledgers, raw SSE, counters, graph observations and lexical output flags."""
import ast
from collections import Counter
from datetime import datetime
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import time
import long_load as lc
import report_longctx as report
R=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text())
def write(p,x):report.put(p,json.dumps(x,indent=2,ensure_ascii=False)+'\n')
def graph(case,phase):
    if not (phase/'clock-sync.json').exists():return {}
    c=read(phase/'clock-sync.json');s=read(phase/'result.json')
    offset=c['wall_epoch_ns']-(c['monotonic_before']+c['monotonic_after'])//2
    lo=(s['first_send_ns']+offset)/1e9;hi=(s['last_done_ns']+offset)/1e9
    out={}
    for log in sorted(case.glob('*.log.gz')):
        matched=[]
        with gzip.open(log,'rt') as f:
            for line in f:
                if 'RUN_GRAPH_COUNTS role=' not in line:continue
                m=re.search(r'RUN_GRAPH_COUNTS role=(\w+)\s+(\{.*\})',line)
                if not m:continue
                ts=datetime.fromisoformat(line.partition(' ')[0].replace('Z','+00:00')).timestamp()
                if not lo<=ts<=hi:continue
                vals={str(k):v for k,v in ast.literal_eval(m[2]).items()}
                matched.append(dict(wall_s=ts,role=m[1],counts=vals))
        roles={}
        for role in sorted({m['role'] for m in matched}):
            events=[m for m in matched if m['role']==role]
            first=events[0]['counts'];last=events[-1]['counts']
            increments={k:v-first.get(k,0) for k,v in last.items()}
            assert all(v>=0 for v in increments.values())
            roles[role]=dict(snapshots=len(events),observed_increments_between_logged_samples=increments,first=events[0],last=events[-1])
        out[log.name]=roles
    return out

def audit(phase,formal,expected):
    res=read(phase/'result.json');ledger=[json.loads(l) for l in (phase/'requests.jsonl').read_text().splitlines()]
    good=Counter();flags=[];lines=[];intervals=[];tt=[];tpot=[];lat=[]
    assert {v['id'] for v in ledger}==set(expected)
    for r in ledger:
        with gzip.open(phase/'streams'/(r['id']+'.json.gz'),'rt') as f:q=json.load(f)
        assert not r['error'] and q['id']==r['id'] and r['prompt_sha256']==expected[r['id']]['token_ids_sha256']
        ev=q['events'];assert ev[-1]==[r['end_ns'],'[DONE]']
        content=[(ns,c['text']) for ns,m in ev[:-1] for c in m.get('choices',[]) if c.get('text')]
        text=''.join(v for _,v in content)
        assert content and text==q['text'] and text.strip() and '\ufffd' not in text and hashlib.sha256(text.encode()).hexdigest()==r['text_sha256']
        us=[m['usage'] for _,m in ev[:-1] if m.get('usage')]
        assert us[-1]==r['usage'] and us[-1]['completion_tokens']==1024 and us[-1]['prompt_tokens']==expected[r['id']]['prompt_tokens']
        ttft=(content[0][0]-r['start_ns'])/1e6;elapsed=(ev[-1][0]-r['start_ns'])/1e9
        assert math.isclose(ttft,r['ttft_ms']) and math.isclose(elapsed,r['latency_s'])
        tt.append(ttft);lat.append(elapsed);tpot.append((1000*elapsed-ttft)/1023)
        intervals.extend((b[0]-a[0])/1e6 for a,b in zip(content,content[1:]))
        good[r['model']]+=us[-1]['completion_tokens']
        words=re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?",text.casefold())
        trigrams=Counter(zip(words,words[1:],words[2:]))
        diversity=len(trigrams)/max(1,len(words)-2)
        alpha=sum(c.isalpha() for c in text)/len(text)
        flagged=len(words)<30 or diversity<.5 or alpha<.40 or re.search(r'(.)\1{30}',text,re.S)
        if flagged:flags.append(dict(id=r['id'],unique_trigram_ratio=round(diversity,4),words=len(words),alpha_fraction=round(alpha,4),head=text[:350],tail=text[-300:]))
        lines.append(dict(id=r['id'],words=len(words),trigram_diversity=round(diversity,4),alpha_fraction=round(alpha,4),head=text[:120],tail=text[-100:],text_sha256=r['text_sha256']))
    wall=(max(r['end_ns'] for r in ledger)-min(r['start_ns'] for r in ledger))/1e9
    assert math.isclose(res['wall_s'],wall) and res['native_target']==res['target_tokens']==sum(good.values())
    for actual,key in [(sum(good.values())/wall,'output_tok_s'),(lc.avg(intervals),'itl_mean_ms'),(lc.avg(tt),'ttft_mean_ms'),(lc.avg(tpot),'tpot_mean_ms'),(lc.quant(lat,.99),'latency_p99_s')]:
        assert math.isclose(actual,res[key],rel_tol=1e-10),(phase,key,actual,res[key])
    assert res['successful']==len(expected) and math.isclose(res['accept_rate'],res['accepted']/res['proposed'])
    write(phase/'independent-audit.json',dict(phase='formal' if formal else 'warmup',checked_streams=len(ledger),verified_target_tokens=sum(good.values()),direct_text_review_flags=flags,
                                              target_by_client_endpoint=good,visible_outputs=lines,graph_counts_within_client_window=graph(phase.parent,phase)))
def prefix_evidence():
    for ready in R.glob('deploy-*/long-context-ready.json'):
        deploy=ready.parent;out=deploy/'prefix-runtime.json'
        if out.exists() and 'observed_value' in read(out):continue
        with gzip.open(deploy/'startup.log.gz','rt') as f:lines=[line.strip() for line in f if 'enable_prefix_caching=' in line]
        values=[v for line in lines for v in re.findall(r'enable_prefix_caching=(True|False)',line)]
        assert values and set(values)=={'False'},(deploy,values)
        write(out,dict(observed_value=False,config_field='enable_prefix_caching',startup_config_lines=lines))
    for done in R.glob('track-*/*/LC-*/complete.json'):
        for phase in ['warmup','formal']:
            base=done.parent/phase;out=base/'prefix-cache-counters.json'
            if out.exists():continue
            obj={}
            for before in (base/'metrics-before').glob('*.prom.gz'):
                def hit(p):
                    with gzip.open(p,'rt') as f:return [float(l.split()[-1]) for l in f if l.startswith('vllm:prefix_cache_hits_total{')]
                b=hit(before);a=hit(base/'metrics-after'/before.name)
                assert b==a and all(v==0 for v in b),(base,b,a)
                obj[before.name]=dict(before=b,after=a)
            assert obj;write(out,obj)

def main():
    prefix_evidence()
    manifest=read(R/'corpus/manifest.json')
    for t in 'ABC':
        for done in sorted((R/('track-'+t)).glob('*/*/complete.json')):
            case=done.parent
            if case.name not in manifest['sets'] or not case.name.startswith('LC-'):continue
            for phase in ('warmup','formal'):
                where=case/phase
                if (where/'independent-audit.json').is_file():continue
                expected={v['id']:v for v in manifest['sets'][case.name]['records'] if v['phase']==phase}
                audit(where,phase=='formal',expected)
if __name__=='__main__':
    main()
    import output_quality
    output_quality.main()
