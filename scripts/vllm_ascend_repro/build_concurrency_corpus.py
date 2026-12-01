"""Build reproducible /v1/completions token-ID prompts from PSF Python docs.

Uses only the local standard library pydoc topic text and the release tokenizer.
Each passage comes from one topic; windows may overlap. No chat template/BOS.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import platform
from pydoc_data import topics
import random
import tokenizers


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('tokenizer', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    tok = tokenizers.Tokenizer.from_file(str(args.tokenizer))
    enc = lambda text: tok.encode(text, add_special_tokens=False).ids
    prefix = enc('Read the following Python documentation excerpt:\n\n')
    suffix = enc('\n\nExplain the main ideas in the excerpt and give an example:\n')
    width = 1024 - len(prefix) - len(suffix)
    by_topic = {k: enc(v) for k, v in sorted(topics.topics.items())}
    candidates = [(k,i) for k, ids in by_topic.items() for i in range(0,len(ids)-width+1,29)]
    rng = random.Random(9102026)
    rng.shuffle(candidates)
    seen, rows = set(), []
    for k,start in candidates:
        ids = prefix + by_topic[k][start:start+width] + suffix
        assert len(ids) == 1024
        digest = sha(json.dumps(ids,separators=(',',':')).encode())
        if digest in seen:
            continue
        seen.add(digest)
        rows.append(dict(id=len(rows), topic=k, start=start, token_sha256=digest, prompt=ids))
        if len(rows)==1024:
            break
    assert len(rows)==1024, 'Not enough distinct prompt windows'
    data = ''.join(json.dumps(r,separators=(',',':'))+'\n' for r in rows).encode()
    args.out.mkdir(parents=True,exist_ok=True)
    (args.out/'prompts.jsonl.gz').write_bytes(gzip.compress(data,compresslevel=6,mtime=0))
    manifest = dict(corpus='CPython pydoc_data.topics (Python Software Foundation License)',
                    source_version=platform.python_version(), source_sha256=sha(Path(topics.__file__).read_bytes()),
                    tokenizer_json_sha256=sha(args.tokenizer.read_bytes()), tokenizers_version=tokenizers.__version__,
                    seed=9102026, prompts=len(rows), distinct_topics=len(set(r['topic'] for r in rows)),
                    protocol='POST /v1/completions with prompt=int[], add_special_tokens=false; verify server usage=1024/256',
                    input_tokens=1024, output_budget=256, uncompressed_jsonl_sha256=sha(data),
                    scope='Controlled English technical-text load; not representative of all traffic.')
    (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__':
    main()
