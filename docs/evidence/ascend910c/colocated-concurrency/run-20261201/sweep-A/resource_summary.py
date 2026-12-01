"""Aggregate archived host samples by stage wall-clock bracket; no extrapolation across samples."""
import collections,csv,gzip,pathlib,re
R=pathlib.Path(__file__).resolve().parent
LINE=r'(?m)^\|\s+[01]\s+(\d+)\s+\|\s+[0-9A-Fa-f:]+\.[0-9]\s+\|\s+(\d+)\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*(\d+)'

def main():
    out=[]
    for stage in ['A-pilot-01','A-measure-01']:
        d=R/stage; f=d/'host-samples.log.gz'
        if not f.exists(): continue
        parts=re.split(r'(?m)^(20[0-9-]{8}T[0-9:]{8}Z)\n',gzip.open(f,'rt').read()); times=parts[1::2]; obs=parts[2::2]
        status=(d/'status.txt').read_text();starts={int(c):t for t,c in re.findall(r'(\S+) START \w+ C=(\d+)',status)}
        for end,c in re.findall(r'(\S+) EXIT \d+ C=(\d+)',status):
            c=int(c); data=[b for t,b in zip(times,obs) if starts[c]<=t<end]; mem=[int(m[1]) for b in data if (m:=re.search(r'MemAvailable:\s+(\d+) kB',b))]; dies=collections.defaultdict(list);ai=[]
            for b in data:
                for di,util,used,cap in re.findall(LINE,b):
                    if 8<=int(di)<=15:
                        assert cap=='65536';dies[int(di)].append(int(used));ai.append(int(util))
            row=dict(stage=stage,C=c,host_samples=len(data),npu_samples_per_die_min=min(map(len,dies.values()),default=0),host_available_min_gib=min(mem)/1024**2 if mem else None,peak_HBM_MB=max(map(max,dies.values()),default=None),peak_AICore_pct=max(ai,default=None));row.update({f'die{i}_peak_MB':max(dies[i],default=None) for i in range(8,16)});out.append(row)
    with (R/'resources.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
if __name__=='__main__':main()
