"""Build a PS1 Code full run from live canonical logs and validate its public projection.

Time follows the captured guest frames. No commands, checks or observations are
reconstructed from the video, the outer MCP replies or a previous execution.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
import subprocess

LABELS = ('A1', 'A2', 'B1', 'B2')
FPS = 60
FRAMES = 3300
DURATION = len(LABELS) * FRAMES / FPS
SITE = Path(__file__).resolve().parents[5] / 'helworks.github.io'


def boundary(label, completed):
    """Time after this many guest frames. The last boundary is outside the clip."""
    if type(completed) is not int or not 0 <= completed <= FRAMES:
        raise ValueError('invalid guest frame')
    return round((LABELS.index(label) * FRAMES + completed) / FPS, 9)


def guest_time(label, frame):
    """First video sample showing the observation. F0 has no image of its own."""
    if type(frame) is not int or not 0 <= frame <= FRAMES:
        raise ValueError('invalid guest frame')
    return boundary(label, max(0, frame - 1))


def _read(base_dir, ref):
    path = ref['path']
    if PureWindowsPath(path).anchor or ':' in path:
        raise ValueError('expected a local relative evidence path')
    data = (Path(base_dir) / path).read_bytes()
    if sha256(data).hexdigest() != ref['sha256']:
        raise ValueError('evidence hash mismatch')
    return data


def _check_policy(policy):
    if (policy['platform'], policy['feature']) != ('ps1', 'codeRerun'):
        raise ValueError('expected the external PS1 Code policy')
    if not policy['requiredChecks'] or not policy['identity']:
        raise ValueError('missing criteria or identity')


def build_run(*, run_id, recorded_utc, subject, master, logs, base_dir, policy, start):
    """Freeze exactly the events logged during this run. Keep append order for ties."""
    _check_policy(policy)
    if master['fps'] != FPS or master['durationS'] != DURATION:
        raise ValueError('expected four complete 3300-frame launches at 60 fps')
    events = []
    ids = set()
    checks = set()
    for ref in logs:
        for line in _read(base_dir, ref).decode('utf-8-sig').splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row['runId'] != run_id or 'raw' not in row:
                raise ValueError('wrong run or missing raw observation')
            event = row['event']
            if event['id'] in ids:
                raise ValueError('duplicate event')
            ids.add(event['id'])
            if event['type'] == 'check':
                if event['checkId'] in checks or event['ok'] is not True:
                    raise ValueError('duplicate or failed check')
                checks.add(event['checkId'])
            events.append(event)
    missing = set(policy['requiredChecks']) - checks
    if missing:
        raise ValueError(f'missing required checks {sorted(missing)}')
    criteria = {k: v for k, v in policy.items() if k not in ('platform', 'feature')}
    return dict(format='helworks-proof-run/1', runId=run_id, platform='ps1', feature='codeRerun',
                timeBase='run', durationS=DURATION, fps=FPS, recordedUtc=recorded_utc,
                subject=subject, start=start, master=master, logs=logs, criteria=criteria,
                events=sorted(events, key=lambda event: event['t']))


def receipt_checks(run):
    return [dict(id=e['checkId'], eventId=e['id'], runId=run['runId'], ok=e['ok'],
                 **({'evidence': e['evidence']} if 'evidence' in e else {}))
            for e in run['events'] if e['type'] == 'check']


# Run the site's actual projection, syntax checks, binding checks and ffprobe.
_PROJECT = """
import { pathToFileURL } from 'node:url';
import fs from 'node:fs';
const [projection, audit] = process.argv.slice(1);
const { projectRunTimeline } = await import(pathToFileURL(projection));
const { validateProofArtifacts } = await import(pathToFileURL(audit));
const { run, manifest, policy, baseDir } = JSON.parse(fs.readFileSync(0, 'utf8'));
const timeline = projectRunTimeline(run, manifest);
const result = validateProofArtifacts({manifest, timeline, column:'codeRerun', platform:'ps1',
                                       baseDir, policy});
if (!result.fullApproval || result.errors.length) throw Error(JSON.stringify(result));
process.stdout.write(JSON.stringify(timeline));
"""


def project(manifest_path, policy_path, site=SITE):
    """Return only a full, uncut projection approved against an external policy."""
    manifest_path = Path(manifest_path).resolve(strict=True)
    base = manifest_path.parent
    manifest = json.loads(manifest_path.read_bytes())
    policy = json.loads(Path(policy_path).read_bytes())
    _check_policy(policy)
    run = json.loads(_read(base, manifest['runTimeline']))
    if (manifest['clipWindow'] != dict(startS=0, endS=DURATION)
            or run['fps'] != FPS or run['durationS'] != DURATION):
        raise ValueError('expected the entire PS1 Code run')
    tools = Path(site).resolve(strict=True) / 'tools'
    payload = dict(run=run, manifest=manifest, policy=policy, baseDir=str(base))
    result = subprocess.run(['node', '--input-type=module', '-e', _PROJECT,
                             str(tools/'proof-run.mjs'), str(tools/'make-proof-timelines.mjs')],
                            input=json.dumps(payload, allow_nan=False).encode(), capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors='replace'))
    return json.loads(result.stdout)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--site', type=Path, default=SITE)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    timeline = project(args.manifest, args.policy, args.site)
    with args.out.open('x', encoding='utf8', newline='\n') as stream:
        json.dump(timeline, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write('\n')
