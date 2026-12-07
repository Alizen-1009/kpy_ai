"""Replay a fast completion against the actual t7 worker and tracker, without devices."""
import ast
import collections
import difflib
import hashlib
import json
import logging
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / 'mooncake_seeded.py'


def register_first(source):
    cls = next(n for n in ast.parse(source).body if getattr(n, 'name', '') == 'MooncakeConnectorWorker')
    method = next(n for n in cls.body if getattr(n, 'name', '') == 'start_load_kv')
    body = method.body
    registration = next(n for n in body if isinstance(n, ast.For) and ast.unparse(n.iter) == 'metadata.reqs_in_batch')
    dispatch = next(n for n in body if isinstance(n, ast.For) and ast.unparse(n.iter) == 'metadata.requests.items()')
    assert dispatch.end_lineno < registration.lineno
    lines = source.splitlines(keepends=True)
    original = lines[registration.lineno-1:registration.end_lineno+1]
    assert original[-1].strip() == ''
    del lines[registration.lineno-1:registration.end_lineno+1]
    lines[dispatch.lineno-1:dispatch.lineno-1] = original
    return ''.join(lines)


def replay(source):
    module = ast.parse(source)
    tracker = next(n for n in module.body if getattr(n, 'name', '') == 'KVCacheTaskTracker')
    worker = next(n for n in module.body if getattr(n, 'name', '') == 'MooncakeConnectorWorker')
    start = next(n for n in worker.body if getattr(n, 'name', '') == 'start_load_kv')
    logger = logging.Logger('registration-replay')
    logger.addHandler(logging.NullHandler())
    env = dict(threading=threading, OrderedDict=collections.OrderedDict, time=time, logger=logger,
               audit=SimpleNamespace(prepare_draft=lambda *args: None))
    definitions = ast.get_source_segment(source, tracker) + '\n' + ast.unparse(start)
    exec('from __future__ import annotations\n' + textwrap.dedent(definitions), env)
    state = env['KVCacheTaskTracker']()
    in_queue = []
    def enqueue(**task):
        # Let two reads finish before the model thread dispatches the entire batch.
        # The final control request completes after start_load_kv returns.
        if task['request_id'] in {'fast-1', 'fast-2'}:
            state.update_done_task_count(task['request_id'])
        else:
            in_queue.append(task['request_id'])
    recv = SimpleNamespace(task_tracker=state, add_request=enqueue)
    live = SimpleNamespace(kv_recv_thread=recv, kv_send_thread=None, use_mamba=False,
                           _prefill_tp_size=8, _prefill_pp_size=1, _get_tp_num_need_pulls=lambda size: 1,
                           _get_remote_rank=lambda rid,size: [0],
                           _get_remote_host_info_by_port=lambda *args: ('localhost','P'))
    ids = ('fast-1','fast-2','after-return')
    reqs = {k:SimpleNamespace(remote_engine_id='P',local_block_ids=[[1]],remote_block_ids=[[2]],
                              remote_request_id=k,remote_port=18780,remote_host='localhost',
                              remote_multi_nodes_meta_mapping={}) for k in ids}
    env['start_load_kv'](live, SimpleNamespace(requests=reqs,reqs_in_batch=set(ids),requests_to_send={}))
    for k in in_queue:
        state.update_done_task_count(k)
    return dict(finished=sorted(state.get_and_clear_finished_requests()),
                still_registered=sorted(state.reqs_to_process),
                duplicate_notifications=sorted(state.get_and_clear_finished_requests()))


if __name__ == '__main__':
    source = SOURCE.read_text()
    fixed = register_first(source)
    before,after = replay(source),replay(fixed)
    assert before == dict(finished=['after-return'],still_registered=['fast-1','fast-2'],duplicate_notifications=[])
    assert after == dict(finished=['after-return','fast-1','fast-2'],still_registered=[],duplicate_notifications=[])
    diff = difflib.unified_diff(source.splitlines(True),fixed.splitlines(True),'a/mooncake_seeded.py','b/mooncake_seeded.py')
    (HERE/'register-before-enqueue.patch').write_text(''.join(diff))
    result = dict(scope='CPU event-order replay of the extracted original worker method and tracker; KV enqueue and completion timing are controlled.',
                  original_sha256=hashlib.sha256(source.encode()).hexdigest(), candidate_sha256=hashlib.sha256(fixed.encode()).hexdigest(),
                  original=before, registration_before_dispatch=after)
    (HERE/'registration-replay.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))
