"""Four independent cold launches for the PS1 Code diagnostic.

The caller owns the private lease and static verification of source media.
No state is restored across variants. Raw endpoint regions remain in memory.
"""
from hashlib import sha256
import json
from pathlib import Path
import re

import endpoint
import game
import observer
import session
from endpoint import frame_scan
from game import require

LABELS = ('A1', 'A2', 'B1', 'B2')


def _coverage(scan, movie, cue):
    end = len(movie)
    require(scan['identity']['cueGraph'] == cue, 'wrong cue graph')
    require(scan['mode'] == 'timeline' and scan['timelineStart'] == 0
            and scan['digestUntil'] == end and len(scan['rows']) == end+1, 'dense Timeline required')
    for frame, row in enumerate(scan['rows']):
        require(type(row['frame']) is int and row['frame'] == frame
                and row['buttons'] == (movie[frame-1] if frame else None), 'wrong movie or frame')
        require(all(isinstance(row[k], str) and re.fullmatch('[0-9a-f]{64}', row[k])
                    for k in ('reg','mem')), 'incomplete digest')
        image = row['image']
        if frame:
            require(isinstance(image, dict) and all(type(image[k]) is int and image[k] > 0
                    for k in ('width','height')) and isinstance(image['rgb'],str)
                    and re.fullmatch('[0-9a-f]{64}', image['rgb']), 'missing RGB')
        else:
            require(image is None, 'unexpected cold image')


def run(binary: Path, folder: Path, movie: list[list[str]], builds: dict,
        cues: dict[str, Path], graphs: dict[str, str]) -> dict:
    """Write private per-launch rows, return a serializable diagnostic summary."""
    require(folder.is_absolute() and folder.is_dir() and folder.resolve(strict=True) == folder,
            'existing private folder required')
    require(builds['compatible'] is True and set(cues) == set(graphs) == {'A','B'}
            and all(isinstance(x, str) and re.fullmatch('[a-f0-9]{64}',x) for x in graphs.values())
            and graphs['A'] != graphs['B'], 'expected two compatible, distinct media')
    for v in 'AB':
        require(builds[v]['version'] == v and builds[v]['candidates'] == [builds['targets'][v]]
                and builds['targets'][v]['gain'] == game.GAINS[v], 'unbound game target')
    require(type(movie) is list and movie and all(type(row) is list
            and all(type(b) is str and b for b in row) and len(row) == len(set(row))
            for row in movie), 'invalid movie')
    movie = [row.copy() for row in movie]
    for label in LABELS:
        for suffix in ('','-frames','-rows.json'):
            path = folder / (label+suffix)
            require(not path.exists() and not path.is_symlink(), 'output already exists')

    launches, scans, snapshots = {}, {}, {}
    for label in LABELS:
        v = label[0]
        with session.open_cold(binary, cues[v], folder/label, graphs[v]) as call:
            scan = frame_scan.scan(call, buttons=[row.copy() for row in movie], out=folder/(label+'-frames'))
            _coverage(scan, movie, graphs[v])
            who = scan['identity']
            require(all(who['launch'] != item['launch'] for item in launches.values()), 'reused launch')
            row = scan['rows'][-1]
            snap = endpoint.capture(call, who, row)
            require(snap.frame == len(movie) and (snap.reg, snap.mem) == (row['reg'], row['mem'])
                    and snap.combined == frame_scan.combined(snap.reg, snap.mem), 'endpoint mismatch')
            row['game'] = observer.from_ram(snap.regions[2], builds[v], builds['targets'][v],
                                            frame=snap.frame, signature=snap.combined, rgb=row['image']['rgb'])
        # The session context has checked the generation and acknowledged stop.
        data = json.dumps(scan['rows'],separators=(',',':'),sort_keys=True,allow_nan=False).encode()
        path = folder / (label+'-rows.json')
        with path.open('xb') as output:
            output.write(data)
        launches[label] = dict(launch=who['launch'], cueGraph=who['cueGraph'], pid=who['pid'],
                               rowsFile=path.name, rowsSha256=sha256(data).hexdigest())
        scans[label] = scan
        if v in snapshots:
            require(snapshots[v] == snap, 'end state changed on repeat')
        else:
            snapshots[v] = snap

    summary = frame_scan.compare(*(scans[k] for k in LABELS))
    first = summary['first']
    require(first['state'] is not None and first['state'] > 0 and first['image'] is not None,
            'expected equivalent cold state and later visual difference')
    difference = endpoint.diff(snapshots['A'], snapshots['B'])
    require(difference['changedBytes'] > 0, 'identical endpoint memory')
    samples = [scans[k]['rows'][-1]['game'] for k in LABELS]
    result = game.validate(*samples[:3])
    require(samples[2] == samples[3], 'B game changed on repeat')
    return dict(qualification=False, first=first, end=summary['end'], diff=difference,
                game=result, launches=launches)
