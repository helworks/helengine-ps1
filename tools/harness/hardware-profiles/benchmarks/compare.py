"""Compare completed Demo Disc Benchmarks labels with verified emulation reports."""
import argparse
import json
from pathlib import Path
import re
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from hardware import validate_report, fingerprint
finally:
    sys.path.pop(0)

GRAPHICS = {'benchmark_sprites', 'benchmark_cubes'}
READ = {'benchmark_read_seq', 'benchmark_read_random'}
WRITE = {'benchmark_write_seq', 'benchmark_write_random'}


def check(value, reason):
    if not value:
        raise ValueError(reason)


def numbers(pattern, text):
    match = re.fullmatch(pattern, ' '.join(text.split()))
    check(match, 'incomplete or invalid benchmark label: ' + text)
    return [int(s.replace('.', '')) for s in match.groups()]


def metrics(scene, labels, context):
    state, result, detail = (labels[key] for key in ('state', 'result', 'detail'))
    if scene in GRAPHICS:
        n, w, h = numbers(r'Done at (\d+) / (\d+) x (\d+)', state)
        load, fps, ms = numbers(r'(\d+) objects (\d+\.\d) FPS (\d+\.\d) ms', result)
        best, = numbers(r'Best at 30 FPS / (\d+) objects', detail)
        check((w, h) == (context['width'], context['height']), 'resolution mismatch')
        check(n == load and n in {2**i for i in range(9)}, 'invalid final load')
        # Both timings are rounded to the nearest tenth. Their exact product is 1000.
        check((2*fps-1)*(2*ms-1) < 400000 < (2*fps+1)*(2*ms+1), 'inconsistent frame time')
        # The last load fails unless the run reached the ceiling. A displayed 30.0
        # may be just below or just above the threshold.
        check((best == n//2 and fps <= 300 and ms >= 333) or
              (best == n == 256 and fps >= 300 and ms <= 333), 'inconsistent threshold')
        return dict(objects=n), dict(fps=fps/10, frame_ms=ms/10, best_objects=best)
    check(scene in READ | WRITE, 'unsupported benchmark')
    numbers(r'Verified 8 / 8', state)
    us, rate = numbers(r'(\d+) us (\d+) KiB/s', result)
    size, mean = numbers(r'8 x (\d+) B (\d+\.\d) us / block', detail)
    check(us > 0 and 0 < size <= 4096 and (scene in READ or size == 4096), 'invalid storage test')
    check(rate == 1000000 * size * 8 // (1024 * us) and mean == (10 * us + 4) // 8,
          'inconsistent storage timing')
    return dict(block_bytes=size), dict(total_us=us, kib_s=rate, us_per_block=mean/10)


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'))


def sample(run):
    check(run['schema'] == 'helworks.demodisc-benchmark/1', 'unknown benchmark schema')
    hw = validate_report(run['hardware'])
    check(hw['profile_sha256'] == fingerprint(hw) and hw['effective']['verified'] is True,
          'unverified hardware')
    for field in ('launch_id', 'platform', 'content_sha256'):
        check(run[field] == hw[field], 'hardware mismatch: ' + field)
    scene, ctx = run['scene'], run['context']
    for key in ('host', 'device', 'renderer', 'revision'):
        check(isinstance(ctx[key], str) and ctx[key].strip(), 'missing ' + key)
    for key in ('width', 'height', 'frame_cap'):
        check(type(ctx[key]) is int and ctx[key] >= (0 if key == 'frame_cap' else 1), 'invalid ' + key)
    check(type(ctx['repeated']) is bool, 'invalid repetition')
    if scene in READ | WRITE:
        check(isinstance(ctx['storage_source'], str) and ctx['storage_source'].strip(), 'storage source')
    if scene in WRITE:
        check(ctx['publication'] in ('first', 'replace'), 'write mode')
    load, values = metrics(scene, run['labels'], ctx)
    cohort = {key: hw[key] for key in ('platform', 'adapter', 'build', 'content_sha256', 'baseline')}
    cohort.update(scene=scene, context=ctx, load=load)
    return cohort, hw, values


def compare(runs):
    groups, seen, launches = {}, set(), {}
    for run in runs:
        cohort, hw, values = sample(run)
        signature = canonical([hw['profile_sha256'], hw['baseline'], hw['content_sha256']])
        check(launches.setdefault(hw['launch_id'], signature) == signature, 'inconsistent launch')
        identity = (hw['launch_id'], cohort['scene'], cohort['context']['repeated'])
        check(identity not in seen, 'duplicate benchmark sample')
        seen.add(identity)
        group = groups.setdefault(canonical(cohort), dict(cohort=cohort, profiles={}))
        bucket = group['profiles'].setdefault(hw['profile_sha256'], dict(
            profile=hw['profile'], requested=hw['requested'], samples=[]))
        check(bucket['profile'] == hw['profile'], 'ambiguous profile')
        bucket['samples'].append(dict(launch_id=hw['launch_id'], values=values))
    check(groups, 'no benchmark samples')
    for group in groups.values():
        stock = None
        for bucket in group['profiles'].values():
            samples = bucket['samples']
            bucket['median'] = {k: median(s['values'][k] for s in samples) for k in samples[0]['values']}
            if bucket['profile'] == 'stock':
                check(stock is None, 'ambiguous stock')
                stock = bucket
        for bucket in group['profiles'].values():
            bucket['delta_pct_vs_stock'] = None
            if stock and bucket is not stock:
                bucket['delta_pct_vs_stock'] = {
                    k: round((bucket['median'][k] / v - 1) * 100, 6) if v and k != 'best_objects' else None
                    for k, v in stock['median'].items()}
    return dict(schema='helworks.demodisc-comparison/1', ranking_eligible=False,
                groups=[groups[k] for k in sorted(groups)])


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), 'duplicate JSON key')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', nargs='+', type=Path)
    args = parser.parse_args()
    try:
        runs = [json.loads(p.read_text(encoding='utf-8-sig'), object_pairs_hook=unique) for p in args.runs]
        print(json.dumps(compare(runs), indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
