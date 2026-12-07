"""Final accounting across the same logical inputs, streaming evidence, and physical PD receipts."""
import json
import math
import datetime
from pathlib import Path
import long_load as lc
import report_longctx as report

ROOT=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text())
def main():
    manifest=read(ROOT/'corpus/manifest.json')
    sel=report.get(ROOT/'selected-attempts.json')
    groups={};point_count=output=success=0
    for t in 'ABC':
        root=ROOT/('track-'+t)/sel.get(t,'initial')
        dep=report.get(root/'deployment.json');spans={}
        for i,(length,c) in enumerate(lc.CASES,1):
            key=f'LC-{i}';point=root/key;done=point/'complete.json'
            if not done.is_file():
                note=report.get(root/'terminal-state.json').get('points',{}).get(key)
                assert note,('unresolved point',t,key)
                spans[key]=dict(status=note);continue
            ids={r['id'] for r in manifest['sets'][key]['records'] if r['phase']=='formal'}
            phases={}
            warmup_end=read(point/'warmup/result.json')['last_done_ns']
            formal_start=read(point/'formal/result.json')['first_send_ns']
            assert warmup_end<formal_start,(t,key,'overlapping warmup')
            for idle_file in (point/'idle-before.json',point/'warmup/idle-after.json',point/'formal/idle-after.json'):
                samples=read(idle_file)
                assert len(samples)==len(dep['cids'])
                for observations in samples.values():
                    assert len(observations)>=2
                    for observation in observations:
                        m=observation['metrics']
                        assert observation['health_http_status']==200 and m['num_requests_running']==m['num_requests_waiting']==0
            for phase,n in [('warmup',2),('formal',10*c)]:
                f=point/phase;v=read(f/'result.json');audit=read(f/'independent-audit.json');quality=read(f/'text-quality.json')
                plan=read(f/'plan.json')
                assert plan['C']==(min(c,2) if phase=='warmup' else c) and plan['requests']==n
                assert plan['client_options']==dict(stream=True,ignore_eos=True,min_tokens=1024,max_tokens=1024,temperature=0,
                                                     add_special_tokens=False,include_usage=True,request_timeout=1800,point_timeout=3600)
                hit=read(f/'prefix-cache-counters.json')
                assert len(hit)==len(dep['cids'])
                for counter in hit.values():
                    assert counter['before'] and counter['before']==counter['after'] and all(x==0 for x in counter['after'])
                assert v['status']=='pass' and v['successful']==v['attempted']==v['planned']==audit['checked_streams']==quality['checked']==n
                assert v['native_target']==v['target_tokens']==n*1024 and v['prompt_tokens']==n*length
                assert math.isclose(v['total_tok_s'],(n*(length+1024))/v['wall_s']) and math.isclose(v['output_tok_s'],v['metrics_target_tok_s'])
                assert v['resources']['host_available_min_gib']>0 and len(v['resources']['per_die_peak_mib'])==16 and v['resources']['errors']==[]
                assert v['rounds']>0 and v['proposed']>0 and v['accepted']<=v['proposed']<=5*v['rounds']
                if phase=='formal':assert {x['id'] for x in audit['visible_outputs']}==ids
                if t=='B':
                    h=read(f/'hash-off.json');q=read(f/'pd-breakdown.json')
                    assert h['before']==h['after'] and not any(r['verify_on'] for r in h['after'].values())
                    assert q['requests']==n and q['sum_wire_bytes']>0
                phases[phase]=dict(count=n,target=v['target_tokens'],all_usage_verified=True,output_tok_s=v['output_tok_s'],
                                   sustained_repetition=quality['sustained_repetition'],additional_lexical_flags=quality['other_lexical_review'])
            spans[key]=dict(status='measured',idle_verified=True,prefix_hits_zero=True,warmup_to_formal_gap_s=(formal_start-warmup_end)/1e9,**phases);point_count+=1;output+=10*c*1024;success+=10*c
        groups[t]=dict(labels=dep.get('labels'),cids=dep.get('cids'),points=spans)
        if t=='B' and any(v.get('status')=='measured' for v in spans.values()):
            a=root/'admission';g=read(a/'pass.json');assert g['lengths']==[64,8405,126950]
            for n in g['lengths']:
                gate=read(a/f'gate-{n}/pass.json')
                assert len(gate['rank_checks'])==8 and gate['match_fraction']==1. and gate['output_tokens']==1024
                assert gate['model_work']['p']['tokens']==n-1 and gate['model_work']['d']['tokens']==1
                for rank,r in enumerate(gate['rank_checks']):
                    assert r['rank']==rank and r['checked_pages']==r['matches']>0 and len(r['four_classes'])==4
    close=read(ROOT/'original-restored/closeout.json');assert close['health']==200 and not any(close['listeners'].values())
    report.put(ROOT/'matrix-verification.json',json.dumps(dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),measured_points=point_count,planned_points=21,
               formal_successes_in_admitted_points=success,formal_target_tokens_in_admitted_points=output,tracks=groups,post_restore_closeout=close['utc']),ensure_ascii=False,indent=2)+'\n')
if __name__=='__main__':main()
