"""One short, drained token-ID diagnostic on the failed graph-on instance."""
import gzip
import json
import urllib.error
import urllib.request

import deploy as d

d.mount()
candidate = d.ROOT / "k5"
cid = d.find_cid(candidate)
name = "colocated-k5-20261202"
d.save(candidate / "post-failure-idle.json", d.idle(d.PORT, name))
d.save(candidate / "post-failure-metrics.txt", d.http(d.PORT, "/metrics"))
with gzip.open(d.ROOT / "prompts.jsonl.gz", "rt") as f:
    row = json.loads(f.readline())
tokens = row["token_ids"]
body = dict(model=name, prompt=tokens, max_tokens=8, min_tokens=8, temperature=0,
            ignore_eos=True, add_special_tokens=False, return_token_ids=True,
            skip_special_tokens=False, logprobs=1)
request = urllib.request.Request(f"http://127.0.0.1:{d.PORT}/v1/completions",
    json.dumps(body).encode(), {"Content-Type": "application/json"})
try:
    with d.OPENER.open(request, timeout=60) as response:
        result = {"status": response.status, "body": json.loads(response.read())}
except urllib.error.HTTPError as exc:
    result = {"status": exc.code, "body": exc.read().decode()}
d.save(candidate / "post-failure-token-ids.json", result)
d.save(candidate / "post-probe-idle.json", d.idle(d.PORT, name))
d.save(candidate / "post-probe-metrics.txt", d.http(d.PORT, "/metrics"))
