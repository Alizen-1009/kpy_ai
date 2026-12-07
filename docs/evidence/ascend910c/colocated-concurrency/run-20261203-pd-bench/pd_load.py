#!/usr/bin/env python3
"""Closed-loop, loopback-only /v1/completions load client. Python 3.9+, stdlib only."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import gzip
import hashlib
import http.client
import ipaddress
import json
import math
from pathlib import Path
import re
import resource
import socket
import statistics
import threading
import time
from urllib.parse import urlsplit


CORPUS = Path(__file__).resolve().parents[2] / 'docs/evidence/ascend910c/colocated-concurrency/corpus/prompts.jsonl.gz'
import os
INPUT, OUTPUT = int(os.environ.get('PD_INPUT_TOKENS','1024')), 256
assert INPUT in (1024,4096)
FAMILIES = {'generation_tokens_total', 'num_requests_running', 'num_requests_waiting',
            'kv_cache_usage_perc', 'gpu_cache_usage_perc', 'num_preemptions_total', 'request_success_total'}
FAMILIES.update({'spec_decode_num_drafts_total', 'spec_decode_num_draft_tokens_total',
                 'spec_decode_num_accepted_tokens_total', 'spec_decode_num_accepted_tokens_per_pos_total'})
GEN = 'generation_tokens_total'
SAMPLE = re.compile(r'^vllm[:_](\w+)(?:\{((?:[^"}]|"(?:[^"\\]|\\.)*")*)\})?\s+(\S+)')
GAUGES = ('num_requests_running', 'num_requests_waiting', 'kv_cache_usage_perc', 'gpu_cache_usage_perc')


def endpoint(url, model):
    p = urlsplit(url)
    host = '127.0.0.1' if p.hostname == 'localhost' else p.hostname
    if (p.scheme != 'http' or not host or not ipaddress.ip_address(host).is_loopback or not p.port
            or p.path not in ('', '/') or p.query or p.fragment or p.username is not None or not model.strip()):
        raise ValueError('endpoint must be a loopback http://IP:PORT and nonempty served model')
    return (host, p.port, model)


def corpus(path):
    rows, digest = [], hashlib.sha256()
    with gzip.open(path, 'rb') as f:
        for line in f:
            digest.update(line)
            row = json.loads(line)
            ids = row['prompt']
            if not isinstance(ids, list) or len(ids) != INPUT or any(type(i) is not int or i < 0 for i in ids):
                raise ValueError('invalid 1024-token ID prompt')
            # Serialize once, outside timed requests; do not tokenize or add a BOS.
            rows.append((row['id'], json.dumps(ids, separators=(',', ':')).encode()))
    if not rows:
        raise ValueError('empty corpus')
    h = digest.hexdigest()
    manifest_path = Path(path).with_name('manifest.json')
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding='utf8'))
        if manifest['uncompressed_jsonl_sha256'] != h or manifest['prompts'] != len(rows):
            raise ValueError('corpus differs from its manifest')
    return rows, h


class Deadlines:
    """Socket timeouts alone do not bound a trickling SSE stream/HTTP header.

    One watchdog for all workers. Keep the socket even if HTTPConnection hands
    ownership of it to a close-delimited HTTPResponse.
    """
    def __init__(self, now):
        self.now = now
        self.lock = threading.Lock()
        self.active = {}
        self.peak = 0
        self.max_tick_lag = 0.
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.watch, name='io-deadlines')
        self.thread.start()

    def watch(self):
        last = self.now()
        while not self.done.wait(.05):
            t = self.now()
            with self.lock:
                self.max_tick_lag = max(self.max_tick_lag, t - last - .05)
                for sock, deadline in self.active.items():
                    if t >= deadline():
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
            last = t

    def stats(self):
        with self.lock:
            return dict(active_client_sockets=len(self.active), peak_client_sockets=self.peak,
                        max_watchdog_tick_lag_s=self.max_tick_lag)

    def close(self):
        self.done.set()
        self.thread.join()

    @contextmanager
    def connection(self, ep, deadline, connect_limit=math.inf):
        host, port, _ = ep
        left = deadline() - self.now()
        if left <= 0:
            raise TimeoutError('deadline before connect')
        conn = http.client.HTTPConnection(host, port, timeout=left)
        with socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET, socket.SOCK_STREAM) as sock:
            # A not-yet-connected socket may not respond to shutdown() on all OSes.
            sock.settimeout(min(left, connect_limit))
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self.lock:
                self.active[sock] = deadline
                self.peak = max(self.peak, len(self.active))
            try:
                # Keep our fd independent of http.client (may close its copy at headers).
                sock.connect((host, port))
                sock.settimeout(left)
                conn.sock = sock.dup()
                try:
                    yield conn
                finally:
                    conn.close()
            finally:
                with self.lock:
                    self.active.pop(sock)
                if self.now() >= deadline():
                    raise TimeoutError('wall-clock deadline exceeded')


class UsageMismatch(ValueError):
    pass


def consume(response, rec, now):
    size, data, nonblank = 0, [], False
    done = False
    while True:
        line = response.readline(65537)
        if not line:
            break
        size += len(line)
        if size > 4 << 20 or len(line) > 65536 or not line.endswith(b'\n'):
            raise ValueError('truncated/oversized SSE')
        line = line.rstrip(b'\r\n')
        if line:
            field, _, value = line.partition(b':')
            if field == b'data':
                data.append(value[1:] if value.startswith(b' ') else value)
            continue
        if not data:
            continue
        event, data = b'\n'.join(data), []
        if done:
            raise ValueError('data after DONE')
        if event == b'[DONE]':
            done = True
            continue
        arrived = now()
        msg = json.loads(event)
        if 'error' in msg:
            raise ValueError('SSE error: ' + str(msg['error'])[:300])
        if msg.get('usage') is not None:
            rec['usage'] = msg['usage']
        for choice in msg.get('choices', []):
            if choice.get('index', 0) != 0:
                raise ValueError('unexpected choice index')
            text = choice.get('text')
            if text:
                if not isinstance(text, str):
                    raise ValueError('non-text completion')
                if rec['ttft_s'] is None:
                    rec['ttft_s'] = arrived - rec['start_s']
                nonblank |= bool(text.strip())
            if choice.get('finish_reason') is not None:
                rec['finish_reason'] = choice['finish_reason']
    if data or not done or not nonblank or rec['finish_reason'] != 'length':
        raise ValueError('missing DONE/text or finish_reason != length')
    u = rec['usage']
    if not isinstance(u, dict) or any(type(u.get(k)) is not int or u[k] != v for k, v in
                                      [('prompt_tokens', INPUT), ('completion_tokens', OUTPUT)]):
        raise UsageMismatch('usage != configured input/output')
    if 'total_tokens' in u and (type(u['total_tokens']) is not int or u['total_tokens'] != INPUT + OUTPUT):
        raise UsageMismatch('incorrect total_tokens')


def parse_metrics(body):
    series = {}
    for line in body.decode().splitlines():
        if not line.startswith(('vllm:', 'vllm_')):
            continue
        family = line[5:].split('{', 1)[0].split(None, 1)[0]
        if family not in FAMILIES:
            continue
        match = SAMPLE.match(line)
        if not match:
            raise ValueError('malformed metric: ' + family)
        key = match[2] or ''
        v = float(match[3])
        group = series.setdefault(family, {})
        if not math.isfinite(v) or v < 0 or key in group:
            raise ValueError('invalid or duplicate sample: ' + family)
        group[key] = v
    return series


def delta(before, after, family):
    a, b = before['series'].get(family), after['series'].get(family)
    if a is None and b is None:
        return None
    if not a or not b or a.keys() != b.keys() or any(b[k] < a[k] for k in a):
        raise ValueError(f'counter reset or series changed: endpoint {before["endpoint"]} {family}')
    return sum(b[k] - a[k] for k in a)


def percentiles(values):
    if not values:
        return dict(p50=None, p95=None)
    v = sorted(values)
    return {f'p{p}': v[math.ceil(p / 100 * len(v)) - 1] for p in (50, 95)}


def summarize(rows, duration):
    ok = [r for r in rows if r['error'] is None]
    tokens = sum(r['usage']['completion_tokens'] for r in ok)
    errors = Counter(r['error_type'] for r in rows if r['error'])
    return dict(attempted=len(rows), successful=len(ok), failed=len(rows)-len(ok), timed_out=errors['TimeoutError'], errors=dict(errors),
                success_fraction=len(ok) / len(rows) if rows else None, duration_s=duration, usage_tokens=tokens,
                usage_tok_s=tokens / duration if duration else None, successful_req_s=len(ok) / duration if duration else None,
                success_ttft_s=percentiles([r['ttft_s'] for r in ok]),
                success_elapsed_s=percentiles([r['elapsed_s'] for r in ok]),
                all_elapsed_s=percentiles([r['elapsed_s'] for r in rows]),
                mean_output_interval_proxy_s=percentiles([r['mean_output_interval_proxy_s'] for r in ok]))


def drained(rows):
    start = min((r['start_s'] for r in rows), default=None)
    end = max((r['end_s'] for r in rows), default=None)
    return dict(start_s=start, end_s=end, **summarize(rows, end - start if rows else None))


class Client:
    def __init__(self, args, eps, prompts, files):
        self.args, self.eps, self.prompts = args, eps, prompts
        self.prefixes = [json.dumps(dict(model=ep[2], stream=True, stream_options={'include_usage': True},
                             ignore_eos=True, min_tokens=OUTPUT, max_tokens=OUTPUT, temperature=0,
                             add_special_tokens=False), separators=(',', ':')).encode()[:-1] + b',"prompt":' for ep in eps]
        self.index = self.prompt_origin = 0
        self.io_lock = threading.Lock()
        self.requests, self.metrics = files[:2]
        self.admissions = files[2] if len(files)>2 else None
        self.origin = time.monotonic()
        self.origin_unix_s = time.time()
        self.cpu_origin = time.process_time()
        self.guard = Deadlines(self.now)
        self.pool = ThreadPoolExecutor(max_workers=len(eps), thread_name_prefix='metrics')

    def now(self):
        return time.monotonic() - self.origin

    def close(self):
        self.pool.shutdown()
        self.guard.close()

    def request(self, tag, worker, i, cutoff):
        with self.io_lock:
            seq = self.index
            self.index += 1
        prompt_id, prompt = self.prompts[(seq - self.prompt_origin) % len(self.prompts)]
        rec = dict(run=tag, seq=seq, worker=worker, endpoint=i, prompt_id=prompt_id, start_s=self.now(),
                   usage=None, ttft_s=None, finish_reason=None, http_status=None, error=None, error_type=None)
        if self.admissions is not None:
            with self.io_lock:
                self.admissions.write(json.dumps({k:rec[k] for k in ('run','seq','worker','endpoint','prompt_id','start_s')}) + '\n')
        end_by = rec['start_s'] + self.args.request_timeout
        try:
            with self.guard.connection(self.eps[i], lambda: min(end_by, cutoff()), self.args.drain_timeout) as conn:
                conn.request('POST', '/v1/completions', self.prefixes[i] + prompt + b'}',
                             {'Content-Type': 'application/json', 'Accept': 'text/event-stream', 'X-Bench-Seq': str(seq)})
                with conn.getresponse() as resp:
                    rec['http_status'] = resp.status
                    if resp.status != 200:
                        raise ValueError(f'HTTP {resp.status}: {resp.read(512).decode(errors="replace")}')
                    if resp.getheader('Content-Type', '').partition(';')[0].strip().lower() != 'text/event-stream':
                        raise ValueError('expected text/event-stream')
                    consume(resp, rec, self.now)
        except Exception as exc:
            kind = 'TimeoutError' if isinstance(exc, (TimeoutError, socket.timeout)) else type(exc).__name__
            if rec['http_status'] not in (None, 200) and kind != 'TimeoutError':
                kind = f'HTTP{rec["http_status"]}'
            rec.update(error=str(exc)[:512] or repr(exc), error_type=kind)
        rec['end_s'] = self.now()
        rec['elapsed_s'] = rec['end_s'] - rec['start_s']
        # Includes final protocol overhead; chunks are not individual tokens.
        rec['mean_output_interval_proxy_s'] = ((rec['elapsed_s'] - rec['ttft_s']) / (OUTPUT - 1)
                                              if rec['error'] is None else None)
        with self.io_lock:
            self.requests.write(json.dumps(rec) + '\n')
        return rec

    def scrape(self, i):
        s = dict(endpoint=i, start_s=self.now(), series={}, error=None)
        try:
            with self.guard.connection(self.eps[i], lambda: s['start_s'] + self.args.metrics_timeout) as conn:
                conn.request('GET', '/metrics')
                with conn.getresponse() as resp:
                    if resp.status != 200:
                        raise ValueError(f'/metrics HTTP {resp.status}')
                    body = resp.read((16 << 20) + 1)
            s['end_s'] = self.now()  # Bound collection, not Prometheus text parsing time.
            if len(body) > 16 << 20:
                raise ValueError('/metrics too large')
            s['series'] = parse_metrics(body)
        except Exception as exc:
            s['error'] = repr(exc)
        s.setdefault('end_s', self.now())
        return s

    def snapshot(self, tag, phase):
        samples = list(self.pool.map(self.scrape, range(len(self.eps))))
        frame = dict(run=tag, phase=phase, samples=samples, client_cpu_s=time.process_time() - self.cpu_origin,
                     **self.guard.stats())
        self.metrics.write(json.dumps(frame) + '\n')
        errors = [s['error'] for s in samples if s['error']]
        if errors:
            raise ValueError(f'metrics scrape failed: {errors}')
        return samples

    def idle(self, tag, phase, base=None, expected=None):
        """Require two idle samples and stable counters; tolerate delayed publication after drain."""
        limit = self.now() + self.args.settle_timeout
        prev = None
        while True:
            ss = self.snapshot(tag, phase)
            for s in ss:
                if not all(s['series'].get(k) for k in ('num_requests_running', 'num_requests_waiting')):
                    raise ValueError('cannot verify server idle: missing running/waiting gauges')
            idle = not any(sum(s['series'][k].values()) for s in ss for k in ('num_requests_running', 'num_requests_waiting'))
            stable = prev and all(delta(a, b, GEN) in (0, None) for a, b in zip(prev, ss))
            ds = None if base is None else [delta(a, b, GEN) for a, b in zip(base, ss)]
            matches = expected is None or all(d is None or d == n for d, n in zip(ds, expected))
            if idle and stable and matches:
                return ss, ds
            if self.now() >= limit:
                raise ValueError(f'idle/settle timeout: idle={idle}, counter_delta={ds}, expected_usage={expected}')
            prev = ss if idle else None
            time.sleep(max(0, min(self.args.metrics_period, limit - self.now())))

    def check(self, report):
        tag = 'counter-check'
        before, _ = self.idle(tag, 'before')
        rows = []
        for i in range(len(self.eps)):
            for _ in range(2):  # serial even in the two-engine case
                rows.append(self.request(tag, 0, i, lambda: math.inf))
                if rows[-1]['error']:
                    break
            if rows[-1]['error']:
                break
        report['drained'] = drained(rows)
        report['drained_by_endpoint'] = [drained([r for r in rows if r['endpoint'] == i]) for i in range(len(self.eps))]
        expected = [sum(r['usage']['completion_tokens'] for r in rows if r['endpoint'] == i and not r['error'])
                    for i in range(len(self.eps))]
        report.update(before=before, usage_by_endpoint=expected)
        after, ds = self.idle(tag, 'after', before, expected if not report['drained']['errors'] else None)
        report.update(after=after, generation_deltas=ds)
        if report['drained']['errors']:
            raise ValueError('C=1 calibration request failed')
        supported = [d is not None for d in ds]
        if not all(supported) and not self.args.allow_usage_fallback:
            raise ValueError('generation counter absent; explicitly opt into completion-usage fallback')
        return supported


def middle(samples):
    return (min(s['start_s'] for s in samples) + max(s['end_s'] for s in samples)) / 2


def round_run(client, rep, supported, report):
    args, now, c = client.args, client.now, client.args.concurrency
    tag = f'repeat-{rep}'
    before, _ = client.idle(tag, 'before')
    client.prompt_origin = client.index  # same corpus sequence across A/B and each repeat
    rows, warmed = [], set()
    cv = threading.Condition()
    go, stop = threading.Event(), threading.Event()
    issues = report['issues']
    live = peak = good = 0
    start = deadline = stopped = None

    def halt(reason=None):  # under cv
        nonlocal stopped
        if reason and reason not in issues:
            issues.append(reason)
        if not stop.is_set():
            stopped = min(now(), deadline)
            stop.set()
        cv.notify_all()

    def worker(w):
        nonlocal live, peak, good
        go.wait()
        while True:
            with cv:
                if now() >= deadline and not stop.is_set():
                    halt('round deadline')
                if stop.is_set():
                    return
                live += 1
                peak = max(peak, live)
            r = client.request(tag, w, w % len(client.eps),
                               lambda: (deadline if stopped is None else stopped) + args.drain_timeout)
            with cv:
                live -= 1
                rows.append(r)
                if r['error']:
                    halt('request failure (see requests.jsonl)')
                else:
                    warmed.add(w)
                    good += 1
                cv.notify_all()

    def wait_until(condition, phase):
        nxt = now() + args.metrics_period
        while True:
            with cv:
                if now() >= deadline:
                    halt('round deadline')
                if stop.is_set():
                    return False
                if condition():
                    return True
                delay = min(deadline, nxt) - now()
                if delay > 0:
                    cv.wait(min(delay, .2))
                    continue
            record_snapshot(phase)
            nxt = now() + args.metrics_period

    previous = before
    peaks = [{} for _ in client.eps]

    def record_snapshot(phase):
        nonlocal previous
        ss = client.snapshot(tag, phase)
        for a, b, expected in zip(previous, ss, supported):
            if (delta(a, b, GEN) is not None) != expected:
                raise ValueError('generation counter availability changed since C=1 check')
        if phase.startswith('steady'):
            for p, s in zip(peaks, ss):
                for k in GAUGES:
                    if k in s['series']:
                        agg = sum if k.startswith('num_requests_') else max
                        p[k] = max(p.get(k, 0), agg(s['series'][k].values()))
        previous = ss
        return ss

    first = last = None
    with ThreadPoolExecutor(max_workers=c, thread_name_prefix='load') as pool:
        futures = []
        try:
            for w in range(c):
                futures.append(pool.submit(worker, w))
            start = now()
            deadline = start + args.round_timeout
            go.set()
            if wait_until(lambda: len(warmed) == c and peak == c and now() - start >= args.warmup, 'warmup'):
                first = record_snapshot('steady-start')
                # Only count completions AFTER all start scrapes returned. Taking the
                # baseline here (after parsing) is conservative, never counts warmup.
                safe_start = max(s['end_s'] for s in first)
                with cv:
                    baseline = good
                if wait_until(lambda: now() >= safe_start + args.seconds and good - baseline >= 2*c, 'steady'):
                    last = record_snapshot('steady-end')  # continue dispatch throughout both scrapes
        except Exception as exc:
            issues.append(repr(exc))
        finally:
            with cv:
                if deadline is None:  # e.g. OS failed to create C threads
                    start = deadline = now()
                halt('round deadline' if now() >= deadline else None)
                go.set()
            for f in futures:
                f.result()  # drain; do not cancel or discard slow workers

    report.update(peak_inflight=peak, workers_warmed=len(warmed), warmup_start_s=start, admission_stop_s=stopped,
                  drained_all=drained(rows), drained_by_endpoint=[drained([r for r in rows if r['endpoint'] == i])
                                                                  for i in range(len(client.eps))])
    if first:
        report.update(warmup_s=middle(first) - start,
                      drained_admitted_after_start=drained([r for r in rows if r['start_s'] >= middle(first)]))
    if rows:
        report['drain_s'] = max(0, report['drained_all']['end_s'] - stopped)
    if first and last:
        steady_summary(report, rows, first, last, supported, peaks, c, args.seconds)
    elif first:
        # Last *observed* sample under load, not a completed measurement window.
        report['partial_steady'] = dict(start_samples=first, last_observed=previous, sampled_peaks_by_endpoint=peaks,
                                        generation_deltas=[delta(a, b, GEN) for a, b in zip(first, previous)])
    target = [s['usage_tokens'] for s in report['drained_by_endpoint']]
    after, ds = client.idle(tag, 'after', before, target if not report['drained_all']['errors'] else None)
    report['drained_generation_deltas'] = ds
    for a, b, expected in zip(previous, after, supported):
        if (delta(a, b, GEN) is not None) != expected:
            raise ValueError('generation counter availability changed')


def steady_summary(report, rows, first, last, supported, peaks, c, seconds):
    # Midpoint timestamps approximate one common boundary per parallel scrape.
    # Keep actual brackets and a conservative intersection for auditability.
    t0, t1 = middle(first), middle(last)
    safe_start, safe_end = max(s['end_s'] for s in first), min(s['start_s'] for s in last)
    steady_rows = [r for r in rows if t0 < r['end_s'] <= t1]
    guaranteed = sum(r['error'] is None and safe_start < r['end_s'] <= safe_end for r in rows)
    if safe_end - safe_start < seconds or guaranteed < 2*c:
        report['issues'].append('insufficient common steady window/completions')
    deltas = [delta(a, b, GEN) for a, b in zip(first, last)]
    if any(d == 0 and any(r['endpoint'] == i and not r['error'] for r in steady_rows)
           for i, d in enumerate(deltas)):
        report['issues'].append('generation counter stalled during traffic')
    source = 'generation_counter' if all(supported) else 'completed_usage_fallback'
    usage = summarize(steady_rows, t1-t0)
    report['steady'] = dict(source=source, tok_s=sum(deltas) / (t1-t0) if all(supported) else usage['usage_tok_s'],
                            start_s=t0, end_s=t1, common_inner_s=safe_end-safe_start, inner_successful=guaranteed,
                            sampled_peaks_by_endpoint=peaks, start_samples=first, end_samples=last, generation_deltas=deltas,
                            preemption_deltas=[delta(a, b, 'num_preemptions_total') for a, b in zip(first, last)],
                            completed=usage, completed_by_endpoint=[summarize([r for r in steady_rows if r['endpoint'] == i], t1-t0)
                                                                     for i in range(len(supported))])


def save(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf8')
    tmp.replace(path)


def run(args):
    eps = [endpoint(*e) for e in args.endpoint]
    if not 1 <= len(eps) <= 2 or len({(e[0], e[1]) for e in eps}) != len(eps):
        raise ValueError('supply one or two distinct --endpoint URL MODEL pairs')
    prompts, digest = corpus(args.corpus)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    save(out / 'config.json', dict(vars(args), corpus=str(args.corpus), out=str(out), prompts=len(prompts),
                                   started_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                                   client_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                   corpus_uncompressed_sha256=digest, expected_usage=[INPUT, OUTPUT]))
    result = dict(status='incomplete', mode=args.mode, calibration={}, repeats=[],
                  requested_repeats={'check': 0, 'pilot': 1, 'measure': 3}[args.mode])
    save(out / 'summary.json', result)
    with ExitStack() as stack:
        try:
            soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
            if soft != resource.RLIM_INFINITY and soft < 2 * (args.concurrency + len(eps)) + 16:
                raise ValueError(f'file descriptor soft limit {soft} too small; raise ulimit -n')
            files = [stack.enter_context((out / name).open('x', buffering=1, encoding='utf8'))
                     for name in ('requests.jsonl', 'metrics.jsonl', 'admissions.jsonl')]
            client = Client(args, eps, prompts, files)
            stack.callback(client.close)
            result["client_origin_unix_s"] = client.origin_unix_s
            result["client_origin_monotonic_s"] = client.origin
            counters = client.check(result['calibration'])
            result['calibration']['source_by_endpoint'] = ['generation_counter' if x else 'completed_usage_fallback' for x in counters]
            save(out / 'summary.json', result)
            for rep in range(1, result['requested_repeats'] + 1):
                report = dict(repeat=rep, issues=[])
                result['repeats'].append(report)
                round_run(client, rep, counters, report)
                if report['issues'] or 'steady' not in report:
                    raise ValueError(f'repeat {rep} incomplete; subsequent repeats not started')
                save(out / 'summary.json', result)
            if result['repeats']:
                steady = [r['steady'] for r in result['repeats']]
                completed = [s['completed'] for s in steady]
                med = dict(source=steady[0]['source'], steady_tok_s=statistics.median(s['tok_s'] for s in steady),
                           steady_successful_req_s=statistics.median(m['successful_req_s'] for m in completed),
                           drained_all_tok_s=statistics.median(r['drained_all']['usage_tok_s'] for r in result['repeats']))
                for name in ('success_ttft_s', 'success_elapsed_s', 'mean_output_interval_proxy_s'):
                    med[name] = {q: statistics.median(m[name][q] for m in completed) for q in ('p50', 'p95')}
                result['median'] = med
            result['status'] = 'complete'
        except Exception as exc:
            result['error'] = repr(exc)
        finally:
            save(out / 'summary.json', result)
    print(f"{result['status']}: {out / 'summary.json'}")
    return 0 if result['status'] == 'complete' else 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--endpoint', action='append', nargs=2, metavar=('URL', 'MODEL'), required=True)
    p.add_argument('--corpus', type=Path, default=CORPUS)
    p.add_argument('--out', type=Path, required=True, help='new directory, never overwrite')
    p.add_argument('--mode', choices=('check', 'pilot', 'measure'), default='measure',
                   help='C=1 calibration only / one pilot / three formal repeats (all calibrate first)')
    p.add_argument('-c', '--concurrency', type=int, default=1)
    for name, default in [('warmup', 10), ('seconds', 60), ('round-timeout', 900), ('drain-timeout', 180),
                          ('request-timeout', 300), ('metrics-period', 2), ('metrics-timeout', 5), ('settle-timeout', 30)]:
        p.add_argument('--' + name, type=float, default=default, metavar='SEC')
    p.add_argument('--allow-usage-fallback', action='store_true', help='allow absent, NOT mismatched/reset counters')
    args = p.parse_args(argv)
    if not 1 <= args.concurrency <= 256 or args.mode == 'check' and args.concurrency != 1:
        p.error('require C=1..256 (check: C=1)')
    if any(not math.isfinite(v) or v <= 0 for v in vars(args).values() if isinstance(v, float)):
        p.error('durations must be finite and positive')
    if args.mode == 'measure' and args.seconds < 60:
        p.error('formal runs require --seconds >= 60; use --mode pilot for a short protocol check')
    try:
        return run(args)
    except (ValueError, OSError, KeyError, TypeError, EOFError) as e:
        p.error(str(e))


if __name__ == '__main__':
    raise SystemExit(main())
