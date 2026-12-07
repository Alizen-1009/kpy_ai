"""Continue independent formal levels after a failed measurement, in fresh deployments."""
import json
import traceback
from pathlib import Path

import site_guard as g


def book_path(root,cfg):
    base=root/'point-attempts'
    if cfg.get('variant'):
        base=base/cfg['variant']
    return base/f"PD-{cfg['number']}"


def resolve(root, cfg, c):
    alias = book_path(root,cfg)/f'C{c}.json'
    if alias.is_file():
        return root / json.loads(alias.read_text())['path']
    deployments = alias.parent / 'deployments.jsonl'
    if deployments.is_file():
        for line in reversed(deployments.read_text().splitlines()):
            record = json.loads(line)
            if c in record['levels']:
                path = root / record['directory'] / f"{cfg['input_tokens']}x256" / f'C{c}'
                if started(path):
                    return path
    return root / cfg['directory'] / f"{cfg['input_tokens']}x256" / f'C{c}'


def started(path):
    return path.is_dir() or path.with_suffix('.argv.json').is_file()


def formal(cfg, continue_only=False):
    import run_pd
    from matrix_run import cleanup
    g.volume()
    n = cfg['number']
    size = cfg['input_tokens']
    base = g.ROOT / cfg['directory'] / f'{size}x256'
    remaining = [c for c in cfg['levels'] if not started(resolve(g.ROOT,cfg,c))]
    if not remaining:
        return all((resolve(g.ROOT,cfg,c)/'valid.json').is_file() and
                   (resolve(g.ROOT,cfg,c)/'hash-off.json').is_file() for c in cfg['levels'])
    if continue_only and not any(started(base/f'C{c}') for c in cfg['levels']):
        return False
    book = book_path(g.ROOT,cfg)
    book.mkdir(parents=True,exist_ok=True)
    failures = [c for c in cfg['levels'] if c not in remaining and
                not (resolve(g.ROOT,cfg,c)/'hash-off.json').is_file()]
    initial = not continue_only and remaining == cfg['levels']
    while remaining:
        suffix = '' if initial else 'r'+str(remaining[0])
        tag = cfg['tag'] + suffix
        directory = f"{tag}-{cfg['layout']}-p{cfg['p_budget']}-d{cfg['d_mode']}"
        case = g.ROOT/directory/f'{size}x256'
        if not initial:
            g.need(not (g.ROOT/directory).exists(),('retry path already used',directory))
        g.append(book/'deployments.jsonl',dict(utc=g.now(),tag=tag,levels=remaining,
                 directory=directory,transport=cfg['transport'],variant=cfg.get('variant','plan'),
                 host_driver_sha256={p.name:g.sha(p) for p in g.ROOT.glob('*.py')},
                 entry='fresh deployment and full admission'))
        initial = False
        error = None
        try:
            run_pd.run(cfg['layout'],cfg['p_budget'],cfg['d_mode'],[(size,remaining)],tag,cfg['transport'])
        except Exception:
            error = traceback.format_exc()
        attempted = []
        for c in remaining:
            path = case/f'C{c}'
            if not started(path):
                continue
            passed = (path/'valid.json').is_file() and (path/'hash-off.json').is_file()
            attempted.append(c)
            if not passed:
                failures.append(c)
            if suffix:
                g.save(book/f'C{c}.json',dict(utc=g.now(),path=str(path.relative_to(g.ROOT)),
                       config=n,concurrency=c,same_transfer_stack=True,valid=passed))
        if error:
            g.save(book/(tag+'-failure.json'),dict(utc=g.now(),levels=remaining,attempted=attempted,trace=error))
        if not error:
            g.need(attempted==remaining,('completed call missing formal levels',attempted,remaining))
            return not failures
        cleanup()
        g.snapshot(book/(tag+'-released.jsonl'),expected_original=False)
        # An unsuccessful admission, ownership guard, or deployment cannot qualify any level.
        # A point-specific error still permits higher levels on an independently admitted pair.
        if not attempted:
            return False
        remaining = [c for c in remaining if c not in attempted]
    return not failures
