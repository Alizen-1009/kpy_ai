"""Screen complete target texts for corruption and observable, sustained word/sentence repetition."""
from collections import Counter
import gzip
import json
import re
from pathlib import Path
import unicodedata
import report_longctx as report

ROOT=Path(__file__).resolve().parent
def words(text):
    return re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?",unicodedata.normalize('NFKC',text).casefold())

def screen(text):
    w=words(text);best=None
    for period in range(1,min(96,len(w)//4)+1):
        span=0
        for i in range(period,len(w)):
            if w[i]!=w[i-period]:span=0;continue
            span+=1;covered=span+period
            if covered<max(32,4*period) or (best and covered<=best['words_covered']):continue
            first=i+1-covered
            best=dict(period_words=period,words_covered=covered,complete_repeats=covered//period,
                      first_word=first,example=' '.join(w[first:first+min(period,24)]))
    sentences=Counter()
    for line in text.splitlines():
        for seq in re.split(r'(?<=[.!?])\s+|(?<=[.!?]["”’])\s+',line):
            v=words(seq)
            if len(v)>=6:sentences[' '.join(v)]+=1
    many=sorted(((k,n) for k,n in sentences.items() if n>=5 and n*len(k.split())>=.1*len(w)),key=lambda x:x[1]*len(x[0].split()),reverse=True)
    has_text=bool(text.strip()) and '\ufffd' not in text and all(c.isprintable() or c.isspace() for c in text)
    tri=list(zip(w,w[1:],w[2:]));diversity=len(set(tri))/max(1,len(tri))
    return dict(visible_unicode=has_text,words=len(w),trigram_diversity=round(diversity,5),
                sustained_repetition=bool(best or many),consecutive_pattern=best,
                recurrent_sentence={'times':many[0][1],'example':many[0][0][:175]} if many else None,
                lexical_review=diversity<.5 or len(w)<30)

def main():
    for track in 'ABC':
        for done in sorted((ROOT/('track-'+track)).glob('*/LC-*/complete.json')):
            for name in ('formal','warmup'):
                phase=done.parent/name;receipt=phase/'text-quality.json'
                if receipt.exists():continue
                ledger=[json.loads(l) for l in (phase/'requests.jsonl').read_text().splitlines() if l]
                records=[]
                for r in ledger:
                    with gzip.open(phase/'streams'/(r['id']+'.json.gz'),'rt') as f:text=json.load(f)['text']
                    records.append(dict(id=r['id'],source_text_sha256=r['text_sha256'],**screen(text)))
                assert len(ledger)==len(records) and all(r['visible_unicode'] for r in records)
                report.put(receipt,json.dumps(dict(checked=len(records),visible_unicode=len(records),
                    sustained_repetition=sum(r['sustained_repetition'] for r in records),
                    other_lexical_review=sum(r['lexical_review'] and not r['sustained_repetition'] for r in records),
                    criteria='Normalized words. An exact contiguous cycle up to 96 words repeated at least four times and covering at least 32 words, or one sentence of >=6 words seen >=5 times and covering >=10% of words. A low trigram-diversity flag alone does not establish a repetition incident.',
                    requests=records),indent=2,ensure_ascii=False)+'\n')
if __name__=='__main__':main()
