"""Verify a PS1 Code package and compare it to a prior observation from the same work directory."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'symbols'))
from ps1_symbols import inspect, pair


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def objects(work):
    output = {}
    reports = {
        'scene-module-candidates': ('object-symbols.json', 'units', '.cache.json'),
        'scene-module-candidates/native-kernel/objects': ('../native-symbols.json', 'nativeUnits', '.kernel-cache.json')
    }
    for folder in (*reports, 'native-objects/objects'):
        root = work / folder
        entries = {}
        if folder in reports:
            filename, key, suffix = reports[folder]
            units = json.loads((root / filename).read_bytes())[key]
            paths = [root / Path(unit['objectPath']).name for unit in units]
            require(len(set(paths)) == len(paths), 'duplicate analysis object')
        else:
            paths = root.rglob('*.o')
        for path in sorted(paths):
            require(not path.is_symlink() and path.resolve().is_relative_to(root.resolve()), 'unexpected object link')
            digest = sha(path)
            if folder in reports:
                require(path.suffix == '.o' and json.loads(path.with_suffix(suffix).read_bytes())['object'] == digest,
                        'unverified analysis object ' + path.name)
            entries[path.relative_to(root).as_posix()] = [path.stat().st_mtime_ns, digest]
        require(entries, f'no objects under {root}')
        output[folder] = entries
    return output


def phase_timings(work, manifest):
    """Split measured build intervals at the candidate executor's last log write."""
    plan = Path(manifest['scene_module_plan'])
    release = plan.parents[2].resolve(strict=True)
    require(release.is_relative_to((work / 'cache').resolve()), 'unexpected phase directory')
    phases = release / 'build-graph/logs/build-phases.log'
    stamps = {}
    for line in phases.read_text(encoding='utf-8-sig').splitlines():
        timestamp, event = line.split(maxsplit=1)
        require(event not in stamps, 'duplicate build phase ' + event)
        stamps[event] = datetime.fromisoformat(timestamp).timestamp()
    stamps['candidate-log'] = (work / 'scene-module-candidates/candidate-compile.stderr.log').stat().st_mtime
    steps = ['workspace-ready', 'generated-core-ready', 'containers-written', 'candidate-log', 'platform-packaged']
    result = {}
    for start, end in zip(steps, steps[1:]):
        require(stamps[end] >= stamps[start], 'stale or out-of-order phase ' + end)
        result[end] = round(1000 * (stamps[end] - stamps[start]))
    return result


def scan(work, version, timings=False):
    native = work / 'native'
    package = work / 'package'
    details = inspect(native, work / 'game/assets', version)
    require(details['generated']['scenes'] == ['harness-code'], 'unexpected game scene')
    require(len(details['candidates']) == 1, 'ambiguous arithmetic')
    require(details['fields']['complete'], 'incomplete component layout')
    manifest = json.loads((native / 'manifest.json').read_text(encoding='utf-8-sig'))
    require(manifest['scene_module_validation']['passed'] is True, 'native validation missing')
    names = {'helengine_ps1.' + ext for ext in ('elf', 'cue', 'bin', 'ps-exe', 'json', 'map')}
    names.add('scene-modules-receipt.json')
    published = {}
    for artifact in manifest['artifacts']:
        name = Path(artifact['path']).name
        require(name in names, 'unexpected or duplicate artifact')
        names.remove(name)
        expected = artifact['sha256'].lower()
        for folder in (native / 'scene-modules/build-out', native / 'out', package):
            require(sha(folder / name) == expected, 'handoff mismatch ' + str(folder / name))
        published[name] = expected
    require(not names, 'missing artifacts')
    require(published['helengine_ps1.bin'] == details['media']['helengine_ps1.bin'], 'disc mismatch')
    record = dict(workRoot=str(work.resolve(strict=True)), version=version, media=published, candidates=details['candidates'],
                  source=details['source'], fields=details['fields']['layout'], heapStart=details['heapStart'],
                  verifiedReuse=manifest['reused_verified_artifacts'], objects=objects(work), qualification=False)
    if timings:
        record['intervalsMs'] = phase_timings(work, manifest)
    return record


def verify_repeat(left, right):
    require(left.get('workRoot') and left['workRoot'] == right.get('workRoot'), 'different work directories')
    require(left['version'] == right['version'], 'wrong baseline variant')
    require(left['media'] == right['media'], 'different output on repeat')
    require(left['candidates'] == right['candidates'], 'different arithmetic on repeat')
    for key in ('source', 'fields', 'heapStart'):
        require(left[key] == right[key], f'different {key} on repeat')


def compare(left, right):
    require(left.get('workRoot') and left['workRoot'] == right.get('workRoot'), 'different work directories')
    if left['version'] == right['version']:
        verify_repeat(left, right)
    else:
        a, b = sorted([left, right], key=lambda x: x['version'])
        pair(a, b)
    delta = {}
    for kind, old in left['objects'].items():
        new = right['objects'][kind]
        common = old.keys() & new.keys()
        delta[kind] = dict(added=len(new.keys() - old.keys()), removed=len(old.keys() - new.keys()),
                           rewritten=sum(old[k][0] != new[k][0] for k in common),
                           different=sum(old[k][1] != new[k][1] for k in common))
    return delta


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('version', choices=('A', 'B'))
    parser.add_argument('output', type=Path)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--timings', action='store_true')
    args = parser.parse_args()
    record = scan(args.work.resolve(strict=True), args.version, args.timings)
    if args.previous:
        prior = json.loads(args.previous.read_bytes())
        record['delta'] = compare(prior, record)
    if args.baseline:
        verify_repeat(json.loads(args.baseline.read_bytes()), record)
        record['matchedBaseline'] = args.baseline.stem
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(record, stream, indent=2)
    keys = ('version','media','fields','verifiedReuse','delta','matchedBaseline','intervalsMs')
    print(json.dumps({k: record[k] for k in keys if k in record}))
    print({k: len(v) for k,v in record['objects'].items()})
