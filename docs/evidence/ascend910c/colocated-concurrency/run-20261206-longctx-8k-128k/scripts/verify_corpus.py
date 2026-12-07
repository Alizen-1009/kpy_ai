"""Independently re-tokenize every saved prompt, including gate and warmup inputs."""
from pathlib import Path
from collections import Counter
from importlib.metadata import version
import gzip
import hashlib
import json
import datetime
import re
import unicodedata
from tokenizers import Tokenizer
root=Path(__file__).resolve().parents[1]/'corpus'
def sha(x):return hashlib.sha256(x).hexdigest()
m=json.loads((root/'manifest.json').read_text())
tok=Tokenizer.from_file(str(root/'tokenizer.json'))
assert sha((root/'tokenizer.json').read_bytes())==m['tokenizer_json_sha256'] and version('tokenizers')==m['tokenizers_version']
uids=set();prefixes=set();passages=set();sentences={};by={};books=set();audited=0
for key,s in m['sets'].items():
    assert sha((root/s['file']).read_bytes())==s['sha256'] and sha((root/s['texts']).read_bytes())==s['text_file_sha256']
    count=Counter()
    with gzip.open(root/s['file'],'rt') as inp,gzip.open(root/s['texts'],'rt') as tx:
        for l,r,meta in zip(inp,tx,s['records'],strict=True):
            a=json.loads(l);b=json.loads(r);text=b['text'];uid=a['id'];ids=a['prompt'];payload=text.partition('\n\n')[2]
            assert uid==b['id']==meta['id'] and uid not in uids and text.startswith('Collection '+uid+'. ')
            assert len(ids)==meta['prompt_tokens'] and ids==tok.encode(text,add_special_tokens=False).ids and tok.decode(ids,skip_special_tokens=False)==text and '\ufffd' not in text
            assert sha(text.encode())==meta['text_sha256'] and sha(json.dumps(ids,separators=(',',':')).encode())==meta['token_ids_sha256']
            pre=text.partition('\n\n')[0];sig=sha(payload.encode());assert pre not in prefixes and sig not in passages
            uids.add(uid);prefixes.add(pre);passages.add(sig)
            books.update(span[0] for span in meta['source_pg_paragraphs'])
            # A token cut may leave a partial last sentence. Verify all complete interior sentences.
            for para in payload.split('\n\n')[:-1]:
                for sent in re.split(r'(?<=[.!?])\s+|(?<=[.!?]["”’])\s+',para):
                    v=' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',sent).casefold()))
                    if not v:continue
                    h=hashlib.sha256(v.encode()).digest()
                    if h in sentences:raise ValueError((uid,sentences[h],'repeated interior sentence hash',h.hex()))
                    sentences[h]=uid;audited+=1
            count[a['phase']]+=1
    by[key]=dict(count)
assert len(uids)==352
with (root/'tokenizer-verification.json').open('x') as f:
    json.dump(dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),verified_ids=len(uids),unique_header_count=len(prefixes),
                   unique_bodies=len(passages),source_books_used=len(books),interior_sentences_independently_checked=audited,
                   repeated_interior_sentences=0,sets=by,manifest_sha256=sha((root/'manifest.json').read_bytes()),
                   tokenizer_sha256=m['tokenizer_json_sha256'],tokenizers_version=version('tokenizers')),f,indent=2)
    f.write('\n')
print('all 352 exact token sequences verified',audited,'unique interior sentences')
