"""Download and archive identified English-language source books for the fixed corpus."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen
import gzip
import hashlib
import json
import time

ROOT = Path(__file__).resolve().parents[1] / 'corpus'
# Gutenberg eBook IDs. Title, language, source and content hash are taken from each actual file.
IDS = tuple(dict.fromkeys(map(int, '''
1342 158 161 141 105 121 946 145 550 668 408 507 7469 821 967 969 1200
766 1400 730 1023 580 786 883 963 564 968 821 700 914 917 882 675 653
98 19337 1260 768 969 767 599 863 1253 110 174 120 43 10007 14195 421
135 1184 1257 2413 1259 2609 1258 965 1399 2600 28054 2554 1450 2638
2814 7178 2892 2197 1622 1769 1897 2701 11 12 74 76 86 1837 3176
3178 119 102 84 345 36 35 5230 159 524 718 696 164 8492 83 18857
103 215 28885 848 3796 11231 11224 11228 11225 1661 108 244 2097 2852 834
2853 2870 2350 863 143 144 31547 31100 146 148 155 160 208 209 218 232
500 1161 1375 1376 1377 1378 1379 1380 1381 1382 1383 1384 1385 1386
2046 3409 4363 4599 2866 619 624 541 676 1751 3722 432 3825 1750 1250
2021 217 2383 2489 558 2723 577 270 140 416 643 2610 29 30 33 55 514
'''.split())))
def fetch(gid):
    dest=ROOT/'sources'/f'pg{gid}.txt.gz'
    url=f'https://www.gutenberg.org/cache/epub/{gid}/pg{gid}.txt'
    try:
        if dest.is_file():
            data=gzip.decompress(dest.read_bytes())
        else:
            for attempt in range(3):
                try:
                    with urlopen(Request(url,headers={'User-Agent':'long-context-text-corpus/1.0'}),timeout=35) as response:
                        data=response.read(15_000_001)
                    break
                except OSError:
                    if attempt==2: raise
                    time.sleep(3+attempt*4)
            assert 5000<len(data)<=15_000_000,'unexpected size'
        txt=data.decode('utf-8-sig');head=txt[:10000]
        if not any(l.strip().lower()=='language: english' for l in head.splitlines()):
            return dict(id=gid,url=url,excluded='language not English')
        title=next(l.partition(':')[2].strip() for l in head.splitlines() if l.startswith('Title:'))
        if '*** START OF' not in txt or '*** END OF' not in txt: raise ValueError('missing text boundaries')
        if not dest.exists():
            tmp=dest.with_suffix('.tmp');tmp.write_bytes(gzip.compress(data,compresslevel=5,mtime=0));tmp.replace(dest)
        return dict(id=gid,title=title,url=url,source_file=str(dest.relative_to(ROOT)),
                    bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
    except Exception as exc:
        return dict(id=gid,url=url,excluded=str(exc))
def main():
    (ROOT/'sources').mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(fetch,IDS))
    path=ROOT/'source-index.json';path.write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
    print('books',sum('source_file' in r for r in results),'bytes',sum(r.get('bytes',0) for r in results),flush=True)
if __name__=='__main__':main()
