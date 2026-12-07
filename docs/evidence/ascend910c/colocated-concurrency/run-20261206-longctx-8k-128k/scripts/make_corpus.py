"""Build disjoint, real-text inputs using the tokenizer from the measured weights."""
import gzip
import hashlib
import json
import re
import unicodedata
from collections import Counter, deque
from pathlib import Path
from importlib.metadata import version
from tokenizers import Tokenizer

ROOT=Path(__file__).resolve().parents[1]/'corpus'
CASES=[(8405,1),(8405,4),(8405,8),(16734,8),(31805,4),(63517,4),(126950,4)]
def sha(data):
    return hashlib.sha256(data).hexdigest()

def packed(obj):
    return json.dumps(obj,separators=(',',':'),ensure_ascii=False).encode()

def write_json(f,obj):
    f.write(packed(obj)+b'\n')

def passages(index):
    seen=set()
    counts=Counter()
    books=[]
    for src in index:
        if 'source_file' not in src:continue
        raw=gzip.decompress((ROOT/src['source_file']).read_bytes())
        assert sha(raw)==src['sha256']
        s=raw.decode('utf-8-sig').replace('\r\n','\n')
        body=re.split(r'(?im)^\*{3}\s*START OF[^\n]*\n',s,maxsplit=1)[1]
        body=re.split(r'(?im)^\*{3}\s*END OF[^\n]*',body,maxsplit=1)[0]
        book=deque()
        for i,para in enumerate(re.split(r'\n\s*\n',body)):
            para=' '.join(para.split())
            if len(para)<65 or sum(c.isalpha() for c in para)<len(para)*.54:continue
            if re.search(r'project gutenberg|transcriber|illustration:|produced by|www\.|gutenberg\.org|e-?book|isbn',para,re.I):continue
            keep=[]
            for sent in re.split(r'(?<=[.!?])\s+|(?<=[.!?]["”’])\s+',para):
                norm=' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',sent).casefold()))
                if not norm:continue
                sig=hashlib.sha256(norm.encode()).digest()
                if sig in seen:
                    counts['duplicates_removed']+=1
                    continue
                seen.add(sig);keep.append(sent);counts['unique_source_sentences']+=1
            if keep:book.append((src['id'],i,' '.join(keep)))
        if book:books.append(book)
    return deque(books),counts

def plans():
    for i,(size,c) in enumerate(CASES,1):
        key=f'LC-{i}'
        yield key,[(f'{key}-warmup-{j+1:03}',size,'warmup') for j in range(2)]+[(f'{key}-formal-{j+1:03}',size,'formal') for j in range(10*c)]
    yield 'probe',[(f'probe-{n+1:03}',126950,'probe') for n in range(5)]
    yield 'admission',[(f'gate-{n}',n,'admission') for n in (64,8405,126950)]

def main():
    index=json.loads((ROOT/'source-index.json').read_text())
    tok=Tokenizer.from_file(str(ROOT/'tokenizer.json'))
    assert version('tokenizers')=='0.22.2'
    assert sha((ROOT/'tokenizer.json').read_bytes())=='c90dfa01249db1be4245780a052ede752e1361c612ac6d08e2bdada7d599476b'
    books,counts=passages(index)
    print('source paragraphs',sum(map(len,books)),'chars',sum(len(p[2]) for b in books for p in b),counts,flush=True)
    textdir=ROOT/'texts';textdir.mkdir(exist_ok=True)
    manifest={'model_repo':'chiro2001/DeepSeek-V4.1-Flash-w4a8-Ascend','model_revision':'50029772e7757c3d9cec50481661091b369af901','tokenizer_json_sha256':sha((ROOT/'tokenizer.json').read_bytes()),'tokenizers_version':version('tokenizers'),'add_special_tokens':False,'source_index_sha256':sha((ROOT/'source-index.json').read_bytes()),'public_source_books':len(books),'source_filter_counts':dict(counts),'selection':'English Project Gutenberg body paragraphs in original order, normalized sentence SHA-256 globally deduplicated before allocation. Each logical ID has disjoint paragraphs, a unique leading ID, and model-tokenizer round-trip-verified IDs. Same logical IDs replayed across deployments. No artificial padding. Source paragraph numbers are zero-based after the START marker.','sets':{},'max_model_len':131072,'formal_output_tokens':1024}
    used_ids=set();used_payloads=set()
    for key,items in plans():
        out=ROOT/(key+'.jsonl.gz');txt=textdir/(key+'.jsonl.gz');records=[]
        assert not out.exists() and not txt.exists()
        with gzip.open(out.with_suffix('.tmp'),'wb',compresslevel=3) as of,gzip.open(txt.with_suffix('.tmp'),'wb',compresslevel=3) as tf:
            for uid,size,phase in items:
                assert uid not in used_ids;used_ids.add(uid)
                header=f'Collection {uid}. Continue the narrative or discussion in fluent English, drawing on the following reading.\n\n'
                ps=[];chars=0
                # Rotate books between requests. Long samples move to another source when a book ends.
                if books:books.rotate(-1)
                goal=int(size*4)
                while True:
                    while chars<goal:
                        assert books,'source exhausted'
                        if not books[0]:
                            books.popleft()
                            continue
                        par=books[0].popleft();ps.append(par);chars+=len(par[2])+2
                    body='\n\n'.join(par[2] for par in ps)
                    complete=False
                    for pre in (header, header.replace('reading.','original reading.'),header.replace('reading.','selected original reading.'),header.replace('reading.','selected passages of original writing.')):
                        full=pre+body
                        enc=tok.encode(full,add_special_tokens=False)
                        if len(enc.ids)<size:break
                        ids=enc.ids[:size];beg,end=enc.offsets[size-1]
                        cut=full[:end]
                        if tok.encode(cut,add_special_tokens=False).ids==ids and tok.decode(ids,skip_special_tokens=False)==cut and '\ufffd' not in cut:
                            complete=True;break
                    if complete:break
                    if len(enc.ids)>=size:
                        # Advance the actual passage on a token/character boundary; no synthetic filler.
                        if len(ps)>1:
                            chars-=len(ps[0][2])+2;ps.pop(0)
                        else:
                            par=ps[0];ps[0]=(par[0],par[1],par[2][len(par[2])//4:])
                            chars=len(ps[0][2])+2
                        goal=max(chars+1,goal)
                    else:goal=chars+max(300,int((size-len(enc.ids))*4.5))
                span=[];offset=len(pre);leftovers=[]
                for par in ps:
                    if offset>=len(cut):leftovers.append(par)
                    else:
                        book,num,t=par
                        if span and span[-1][0]==book and num==span[-1][-1]+1:span[-1][-1]=num
                        else:span.append([book,num,num])
                    offset+=len(par[2])+2
                # Entire paragraphs beyond the slice have never been used.
                if leftovers:
                    books.appendleft(deque(leftovers))
                digest=sha(packed(ids));assert digest not in used_payloads;used_payloads.add(digest)
                row=dict(id=uid,phase=phase,prompt_tokens=size,token_ids_sha256=digest,text_sha256=sha(cut.encode()),source_pg_paragraphs=span)
                write_json(of,dict(row,prompt=ids));write_json(tf,dict(id=uid,text=cut))
                records.append(row)
        out.with_suffix('.tmp').replace(out);txt.with_suffix('.tmp').replace(txt)
        manifest['sets'][key]=dict(file=out.name,sha256=sha(out.read_bytes()),texts=str(txt.relative_to(ROOT)),text_file_sha256=sha(txt.read_bytes()),counts=dict(Counter(r['phase'] for r in records)),lengths=sorted({r['prompt_tokens'] for r in records}),records=records)
        print(key,len(records),'complete',flush=True)
    assert len(used_ids)==352 and 126950+1024<130000<131072
    manifest['unique_prompts']=len(used_ids);manifest['max_input_plus_formal_output']=126950+1024
    with (ROOT/'manifest.json').open('x') as f:json.dump(manifest,f,indent=1);f.write('\n')
if __name__=='__main__':main()
