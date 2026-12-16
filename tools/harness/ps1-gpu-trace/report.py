"""Read a whole trace, expose submitted draws in one frame or compare two profiles."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from decoder import decode, require
from draw_state import Tracker


def inspect_trace(path, *, frame=None, run_id=None, content_sha256=None):
    """Frame numbers here are GPU_StartFrame counters, not guest Tick values."""
    require(frame is None or type(frame) is int and frame >= 0, 'invalid frame')
    state = Tracker()
    selected = []
    frames = []
    digest = None
    draws = 0

    def packet(row):
        nonlocal digest, draws
        current = row['lastFrame']
        if not frames or frames[-1]['frame'] != current:
            frames.append(dict(frame=current, draws=0, packets=0, words=0))
            digest = sha256()
        group = frames[-1]
        group['packets'] += 1
        group['words'] += row['words']
        # Compare command values, acceptance and order independently of CPU timing.
        key = [row[k] for k in ('port','firstSeq','lastSeq','status','sha256','sources')]
        digest.update(json.dumps(key, separators=(',',':'), sort_keys=True).encode()+b'\n')
        group['commandsSha256'] = digest.hexdigest()
        snapshot = state.accept(row)
        if snapshot is not None:
            group['draws'] += 1
            draws += 1
            if frame == current:
                selected.append(dict(index=group['draws']-1, packet=row, state=snapshot))

    summary = decode(path, strict=True, on_packet=packet, run_id=run_id, content_sha256=content_sha256)
    require(frame is None or frame <= summary['end']['frames'], 'frame outside trace')
    result = dict(qualification=False, scope='submitted_commands', submittedDraws=draws,
                  summary=summary, activeFrames=frames)
    if frame is not None:
        result.update(frame=frame, draws=selected)
    return result


def compare(a, b):
    left, right = a['summary'], b['summary']
    require(left['header']['content_sha256'] == right['header']['content_sha256'], 'different media')
    require(left['end']['frames'] == right['end']['frames'], 'different frame coverage')
    require(all(x['complete'] and not x['rejected'] for x in (left, right)), 'loss or FIFO rejection')
    aa, bb = [{row['frame']:row for row in r['activeFrames']} for r in (a,b)]
    frames = sorted(aa.keys() | bb.keys())
    first = next((i for i in frames if aa.get(i) != bb.get(i)), None)
    return dict(scope='submitted_commands', qualification=False, firstChangedFrame=first,
                profiles=[s['header']['profile'] for s in (left, right)],
                submittedDraws=[r['submittedDraws'] for r in (a,b)],
                before=aa.get(first), after=bb.get(first))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--frame', type=int)
    mode.add_argument('--compare', type=Path)
    args = parser.parse_args()
    try:
        report = inspect_trace(args.trace, frame=args.frame)
        if args.compare:
            report = compare(report, inspect_trace(args.compare))
        elif args.frame is not None:
            del report['activeFrames']
        print(json.dumps(report, indent=2))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
