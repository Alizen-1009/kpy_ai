"""Loopback protocol fixtures ONLY: no device, model, remote host or real benchmark."""
from argparse import Namespace
from contextlib import redirect_stdout, redirect_stderr
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import colocated_load as load


class Engine(ThreadingHTTPServer):
    def __init__(self, model, **kw):
        super().__init__(('127.0.0.1', 0), Handler)
        self.model = model
        self.url = f'http://127.0.0.1:{self.server_port}'
        self.lock = threading.Lock()
        self.posts = []
        self.running = self.tokens = self.peak = 0
        self.waiting = 0
        self.counter = True
        self.delta = 256
        self.failure = None
        self.fail_at = 1
        self.get_delay = self.publish_delay = 0.
        self.pending_tokens = []
        self.get_status = 200
        self.__dict__.update(kw)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # client aborting a failed/expired keep-alive connection

    def log_message(self, *args):
        pass

    def do_GET(self):
        e = self.server
        if self.path != '/metrics':
            return self.send_error(404)
        time.sleep(e.get_delay)
        if e.get_status != 200:
            return self.send_error(e.get_status)
        label = '{model_name="%s",engine="0"}' % e.model
        with e.lock:
            t = time.monotonic()
            e.tokens += sum(n for at, n in e.pending_tokens if at <= t)
            e.pending_tokens = [(at, n) for at, n in e.pending_tokens if at > t]
            metrics = dict(num_requests_running=e.running, num_requests_waiting=e.waiting,
                           kv_cache_usage_perc=0.45, num_preemptions_total=2)
            if e.counter:
                metrics[load.GEN] = e.tokens
        body = ''.join(f'vllm:{name}{label} {value}\n' for name, value in metrics.items()).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def chunk(self, data):
        self.wfile.write(f'{len(data):x}\r\n'.encode() + data + b'\r\n')
        self.wfile.flush()

    def frame(self, event):
        if not isinstance(event, str):
            event = json.dumps(event)
        self.chunk(b'data: ' + event.encode() + b'\r\n\r\n')

    def do_POST(self):
        e = self.server
        if self.path != '/v1/completions':
            return self.send_error(404)
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        with e.lock:
            e.posts.append(req)
            fault = e.failure if len(e.posts) == e.fail_at else None
            e.running += 1
            e.peak = max(e.peak, e.running)
        try:
            if fault == 'http':
                return self.send_error(503, 'mock unavailable')
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            self.chunk(b': keepalive\r\n\r\n')
            self.frame({'choices': [{'text': '', 'index': 0}]})
            if fault == 'trickle':
                for _ in range(250):  # socket remains readable but wall-clock deadline must still fire
                    self.chunk(b': heartbeat\n\n')
                    time.sleep(.005)
            time.sleep(.008)
            self.frame({'choices': [{'text': 'hello', 'index': 0}]})
            time.sleep(.008)
            self.frame({'choices': [{'text': ' world', 'index': 0, 'finish_reason': 'length'}]})
            if fault == 'sse':
                self.frame({'error': {'message': 'mock error'}})
                return self.chunk(b'')
            with e.lock:
                e.pending_tokens.append((time.monotonic() + e.publish_delay, e.delta))
            if fault != 'missing_usage':
                self.frame({'choices': [], 'usage': {'prompt_tokens': 1024, 'completion_tokens': 255 if fault == 'usage' else 256}})
            if fault != 'missing_done':
                self.frame('[DONE]')
            self.chunk(b'')
        except (BrokenPipeError, ConnectionResetError):
            pass  # client deadline is intentional in these tests
        finally:
            with e.lock:
                e.running -= 1


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.corpus = self.root / 'fixture.jsonl.gz'
        with gzip.open(self.corpus, 'wt') as f:
            for i in range(11):
                print(json.dumps(dict(id=i, prompt=[i]*1024)), file=f)
        self.invocation = 0

    def engine(self, model='fixture-a', **kw):
        e = Engine(model, **kw)
        thread = threading.Thread(target=e.serve_forever, args=(.02,), daemon=True)
        thread.start()
        def close():
            e.shutdown()
            thread.join()
            e.server_close()
        self.addCleanup(close)
        return e

    def invoke(self, engines, **options):
        # Exercise the real coordinator and artifact writers using a compressed
        # test clock budget. Public CLI rejects these short windows for measure.
        self.invocation += 1
        self.out = self.root / str(self.invocation)
        args = dict(endpoint=[[e.url, e.model] for e in engines], corpus=self.corpus, out=self.out, mode='pilot',
                    concurrency=1, seconds=.08, warmup=.03, metrics_period=.025, metrics_timeout=.5,
                    settle_timeout=.18, request_timeout=1, round_timeout=2, drain_timeout=.5, allow_usage_fallback=False)
        with redirect_stdout(io.StringIO()):
            code = load.run(Namespace(**dict(args, **options)))
        return code, self.read('summary.json')

    def read(self, name):
        text = (self.out / name).read_text()
        return [json.loads(l) for l in text.splitlines()] if name.endswith('.jsonl') else json.loads(text)

    def test_two_engines_three_repeats_fixed_workers_windows_and_drain(self):
        es = [self.engine(), self.engine('fixture-b', get_delay=.014)]
        code, result = self.invoke(es, mode='measure', concurrency=3)
        self.assertEqual(code, 0, result)
        self.assertEqual(len(result['repeats']), 3)
        self.assertEqual(result['calibration']['generation_deltas'], [512, 512])
        records = self.read('requests.jsonl')
        metric_frames = self.read('metrics.jsonl')
        self.assertEqual(len(records), sum(len(e.posts) for e in es))
        for i, e in enumerate(es):
            self.assertGreaterEqual(e.peak, 2-i)
            for req in e.posts:
                prompt = req.pop('prompt')
                self.assertEqual(prompt, [prompt[0]] * 1024)
                self.assertEqual(req, dict(model=e.model, stream=True, stream_options={'include_usage':True},
                                 temperature=0, add_special_tokens=False, ignore_eos=True, min_tokens=256, max_tokens=256))
        for report in result['repeats']:
            rr = [r for r in records if r['run'] == f'repeat-{report["repeat"]}']
            self.assertEqual({(r['worker'], r['endpoint']) for r in rr}, {(0,0), (1,1), (2,0)})
            for w in range(3):
                serial = sorted((r for r in rr if r['worker'] == w), key=lambda r: r['start_s'])
                self.assertTrue(all(a['end_s'] <= b['start_s'] for a, b in zip(serial, serial[1:])))
            for r in rr:
                self.assertLess(0, r['ttft_s'])
                self.assertLess(r['ttft_s'], r['elapsed_s'])
                self.assertAlmostEqual(r['elapsed_s'], r['end_s']-r['start_s'])
            self.assertEqual(report['peak_inflight'], 3)
            self.assertGreaterEqual(report['workers_warmed'], 3)
            d = report['drained_all']
            self.assertEqual(d['usage_tokens'], len(rr)*256)
            self.assertAlmostEqual(d['usage_tok_s'], len(rr)*256 / (max(r['end_s'] for r in rr)-min(r['start_s'] for r in rr)))
            self.assertGreater(d['end_s'], report['admission_stop_s'])
            s = report['steady']
            self.assertGreaterEqual(s['inner_successful'], 6)
            self.assertGreaterEqual(s['common_inner_s'], .08)
            self.assertEqual(s['source'], 'generation_counter')
            self.assertEqual(s['preemption_deltas'], [0,0])
            self.assertAlmostEqual(s['tok_s'], sum(s['generation_deltas']) / (s['end_s'] - s['start_s']))
            self.assertGreater(s['start_samples'][1]['end_s']-s['start_samples'][1]['start_s'], .011)
            self.assertEqual(sum(v['attempted'] for v in s['completed_by_endpoint']), s['completed']['attempted'])
        self.assertTrue(any(f['phase'] == 'steady' for f in metric_frames))
        for f in metric_frames:
            self.assertIn('peak_client_sockets', f)
            for s in f['samples']:
                self.assertIn('kv_cache_usage_perc', s['series'])

    def test_c_one_both_calibrated_only_first_loaded(self):
        code, result = self.invoke([self.engine(), self.engine('fixture-b')])
        self.assertEqual(code, 0, result)
        self.assertEqual(result['calibration']['usage_by_endpoint'], [512,512])
        r = result['repeats'][0]
        self.assertEqual(r['drained_by_endpoint'][1]['attempted'], 0)
        self.assertEqual(r['steady']['generation_deltas'][1], 0)

    def test_absent_counter_explicit_whole_run_fallback(self):
        es = [self.engine(), self.engine('fixture-b', counter=False)]
        code, result = self.invoke(es)
        self.assertEqual(code, 1)
        self.assertEqual(result['calibration']['generation_deltas'], [512, None])
        self.assertFalse(result['repeats'])
        code, result = self.invoke(es, allow_usage_fallback=True, concurrency=2)
        self.assertEqual(code, 0, result)
        s = result['repeats'][0]['steady']
        self.assertEqual(s['source'], 'completed_usage_fallback')
        self.assertEqual(s['generation_deltas'][1], None)
        self.assertEqual(s['tok_s'], s['completed']['usage_tok_s'])

    def test_delayed_counter_publication_waits_for_drained_usage(self):
        code, result = self.invoke([self.engine(publish_delay=.10)], mode='check', settle_timeout=.5)
        self.assertEqual(code, 0, result)
        after = [sum(f['samples'][0]['series'][load.GEN].values()) for f in self.read('metrics.jsonl') if f['phase'] == 'after']
        self.assertLess(after[0], 512)
        self.assertEqual(after[-1], 512)

    def test_known_counter_mismatch_cannot_fallback(self):
        code, result = self.invoke([self.engine(delta=512)], allow_usage_fallback=True)
        self.assertEqual(code, 1)
        self.assertIn('expected_usage=[512]', result['error'])
        self.assertIn('counter_delta=[1024.0]', result['error'])
        self.assertEqual(len(self.read('requests.jsonl')), 2)
        self.assertFalse(result['repeats'])

    def test_http_stream_and_usage_errors_are_not_success(self):
        for fault in ['http', 'sse', 'usage', 'missing_usage', 'missing_done']:
            with self.subTest(fault=fault):
                code, result = self.invoke([self.engine(failure=fault)], mode='check')
                self.assertEqual(code, 1)
                self.assertEqual(result['calibration']['drained']['successful'], 0)
                [r] = self.read('requests.jsonl')
                self.assertTrue(r['error'])
                if fault == 'usage':
                    self.assertEqual(r['usage']['completion_tokens'], 255)
                if fault == 'http':
                    self.assertEqual(r['http_status'], 503)
                if fault == 'sse':
                    self.assertIn('mock error', r['error'])

    def test_timeout_stops_and_drains_trickling_worker_without_retry(self):
        e = self.engine(failure='trickle', fail_at=3)
        code, result = self.invoke([e], concurrency=2, round_timeout=.16, drain_timeout=.08)
        self.assertEqual(code, 1, result)
        d = result['repeats'][0]
        self.assertIn('round deadline', d['issues'])
        self.assertGreater(d['drain_s'], .04)
        self.assertEqual(d['drained_all']['errors'], {'TimeoutError':1})
        rows = self.read('requests.jsonl')
        self.assertEqual(len(rows), len(e.posts))
        [failure] = [r for r in rows if r['error']]
        self.assertGreater(failure['end_s'], d['admission_stop_s'])
        self.assertLess(failure['elapsed_s'], .7)
        self.assertNotIn('median', result)

    def test_failure_after_warmup_preserves_partial_window_and_attempts(self):
        e = self.engine(failure='usage', fail_at=9)
        code, result = self.invoke([e], seconds=.8)
        self.assertEqual(code, 1, result)
        r = result['repeats'][0]
        self.assertIn('partial_steady', r)
        self.assertEqual(r['drained_all']['attempted'], 7)
        self.assertEqual(r['drained_all']['successful'], 6)
        self.assertEqual(r['drained_generation_deltas'], [7*256])
        self.assertEqual(len(self.read('requests.jsonl')), 9)
        self.assertNotIn('median', result)

    def test_busy_or_metrics_failure_does_not_send_traffic(self):
        for kw in [dict(waiting=1), dict(get_status=503), dict(get_delay=.18)]:
            with self.subTest(kw=kw):
                e = self.engine(**kw)
                code, result = self.invoke([e], metrics_timeout=.07)
                self.assertEqual(code, 1)
                self.assertFalse(e.posts)
                self.assertTrue(self.read('metrics.jsonl'))

    def test_cli_check_and_protocol_guardrails(self):
        e = self.engine()
        out = self.root / 'check'
        argv = ['--endpoint', e.url, e.model, '--corpus', str(self.corpus), '--out', str(out), '--mode', 'check',
                '--metrics-period', '.02']
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(load.main(argv), 0)
            for extra in [[], ['--mode','measure','--seconds','59.9'], ['--concurrency','256'],
                          ['--request-timeout','nan']]:
                with self.subTest(extra=extra), self.assertRaises(SystemExit) as ex:
                    load.main(argv+extra)
                self.assertEqual(ex.exception.code, 2)
        self.assertEqual(len(e.posts), 2)
        for url in ['http://192.0.2.1:8000', 'https://127.0.0.1:443', 'http://127.0.0.1:8000/path', 'http://example.org:8000']:
            with self.assertRaises(ValueError):
                load.endpoint(url, 'model')

    def test_reset_cannot_be_hidden_by_other_engine_series(self):
        a = dict(endpoint=0, series={load.GEN:{'rank="0"':100, 'rank="1"':100}})
        b = dict(endpoint=0, series={load.GEN:{'rank="0"':0, 'rank="1"':300}})
        with self.assertRaisesRegex(ValueError, 'counter reset'):
            load.delta(a, b, load.GEN)


if __name__ == '__main__':
    unittest.main()
