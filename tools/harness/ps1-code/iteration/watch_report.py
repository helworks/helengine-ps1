"""Compare completed check_watch sessions offline. Input order identifies sessions in the JSON output."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from statistics import median

from gameplay_session import NAMES, PLAYABLE, check

TIMINGS = ('saveToDeliveryMs', 'saveToRerunMs')


def read(path):
    return json.loads(path.read_bytes())


def verified(path, expected):
    with path.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
    check(actual == expected, 'digest mismatch for ' + path.name)
    return actual


def replay_state(folder, raw):
    report = read(folder/'rerun.json')
    check(raw and report['rawSha256'] == raw, 'rerun used another disc')
    check(report['frame'] == 900 and type(report['result']) is int, 'invalid F900 result')
    image = report['image']
    for value in [report[k] for k in ('guest', 'firmware', 'registers', 'memory', 'ram')] + [image['rgb']]:
        check(re.fullmatch('[0-9a-f]{64}', value), 'invalid rerun digest')
    return {key: report[key] for key in ('guest', 'firmware', 'frame', 'registers', 'memory', 'ram',
                                        'image', 'hud', 'result', 'tick')}


def summary(rows):
    result = {}
    for kind in ('recompiled', 'reuse'):
        group = [sample for _, category, sample in rows if category == kind]
        stats = {'count': len(group)}
        for metric in TIMINGS:
            values = [sample[metric] for sample in group if metric in sample]
            if values:
                stats[metric] = dict(median=median(values), maximum=max(values))
        result[kind] = stats
    return result


def compare(roots):
    products, images, states = {}, {}, {}
    sessions = []
    workloads = []
    baseline = profile = None
    replay_checks = 0
    check(roots and len(set(root.resolve() for root in roots)) == len(roots), 'expected distinct sessions')
    for root in roots:
        samples = read(root/'watch.json')
        check(isinstance(samples, list) and samples, 'empty watch')
        check({p.name for p in root.iterdir() if p.name.isdigit()} ==
              {f'{i:03}' for i in range(len(samples)+1)}, 'incomplete watch')
        replay = (root/'000/rerun.json').is_file()
        history, rows = [], []
        for step, sample in enumerate([None, *samples]):
            folder = root/f'{step:03}'
            receipt = read(folder/'iteration.json')
            check(receipt['step'] == step, 'incorrect iteration step')
            source = tuple(verified(folder/name, receipt['source'][name]) for name in NAMES)
            if step == 0:
                quick = receipt['quick']
                check(type(quick) is bool, 'invalid quick flag')
                if baseline is None:
                    baseline, profile = source, receipt['buildProfile']
                    check(re.fullmatch('[a-zA-Z0-9_-]+', profile), 'invalid profile')
                check(source == baseline, 'different baseline')
            check(receipt['quick'] is quick and receipt['buildProfile'] == profile, 'different mode or profile')
            media = {name: verified(folder/name, receipt['media'][name]) for name in PLAYABLE}
            check(products.setdefault(source, media) == media, 'playable products differ for identical sources')
            raw = receipt.get('rawSha256')
            if raw is not None:
                verified(folder/'raw/helengine_ps1.bin', raw)
                check(images.setdefault(source, raw) == raw, 'different raw disc')
            check((folder/'rerun.json').is_file() == replay, 'incomplete rerun receipts')
            if replay:
                state = replay_state(folder, raw)
                if source in states:
                    check(states[source] == state, 'rerun state mismatch')
                    replay_checks += 1
                states[source] = state
            reused = receipt['reusedFromStep']
            if reused is not None:
                check(quick and type(reused) is int and 0 <= reused < step and history[reused] == source
                      and receipt['recompiled'] == [], 'invalid reuse')
            elif step:
                check(receipt['recompiled'], 'missing recompilation')
            history.append(source)
            if step:
                check(sample['step'] == step and ('saveToRerunMs' in sample) == replay, 'incorrect watch step')
                delivery = sample['saveToDeliveryMs']
                finish = sample.get('saveToRerunMs', delivery)
                check(type(delivery) is int and type(finish) is int and 0 <= delivery <= finish, 'invalid timing')
                rows.append((source, 'reuse' if reused is not None else 'recompiled', sample))
        workloads.append(set(history) - {baseline})
        sessions.append((quick, rows))

    common = set.intersection(*workloads)
    check(common, 'no shared edits beyond baseline')
    return dict(buildProfile=profile, playable=list(PLAYABLE), uniqueSources=len(products),
                sharedEdits=len(common), repeatedRerunsCompared=replay_checks,
                sessions=[dict(quick=quick, allSaves=summary(rows),
                               sharedEdits=summary([row for row in rows if row[0] in common]))
                          for quick, rows in sessions])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sessions', type=Path, nargs='+')
    args = parser.parse_args()
    try:
        report = compare(args.sessions)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error) if type(error) is ValueError else 'invalid or missing watch evidence')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
