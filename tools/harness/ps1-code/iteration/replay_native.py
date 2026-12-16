"""Replay the recorded, resident-only PS1 A/B builds in an ephemeral Linux filesystem."""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import tempfile
import time


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def entries(manifest, field):
    result = {}
    for item in manifest[field]:
        name = item['path']
        check('..' not in PurePosixPath(name).parts and not name.startswith('/') and '\\' not in name
              and ':' not in name and name not in result, 'invalid manifest member ' + name)
        result[name] = item['sha256']
    return result


def read_inputs(base, work, cache, manifest, tar):
    expected = entries(manifest, 'source_inputs')
    required = {n for n in expected if '__pycache__' not in PurePosixPath(n).parts
                and (n.startswith(('src/', 'third_party/')) or n in ('Makefile', 'toolchain.lock.json'))}
    with tarfile.open(base/'code-iteration/stage-control/inputs.tar') as archived:
        for item in archived:
            name = item.name.removeprefix('helengine-ps1/')
            if name not in required:
                continue
            check(item.isfile(), name)
            data = archived.extractfile(item).read()
            check(sha(data) == expected[name], 'unexpected archived source ' + name)
            item.pax_headers.pop('path', None)
            item.name = 'work/' + name
            tar.addfile(item, io.BytesIO(data))
            required.remove(name)
    check(not required, 'missing archived inputs ' + str(sorted(required)[:3]))
    for name in expected:
        if name.startswith('linker/'):
            path = Path.cwd()/name
            check(sha(path.read_bytes()) == expected[name], 'linker changed')
            tar.add(path, 'work/' + name, recursive=False)
    for path in sorted((work.parent/'scripts').glob('*.py')):
        tar.add(path, 'work/scripts/' + path.name, recursive=False)
    for path in (work/'scene-modules/metadata').glob('*'):
        tar.add(path, 'work/scene-modules/metadata/' + path.name, recursive=False)
    for path in cache.rglob('*'):
        if path.is_file() and path.suffix in ('.o', '.dep', '.a'):
            tar.add(path, 'nativecache/objects/' + path.relative_to(cache).as_posix(), recursive=False)


def frozen_inputs():
    check(Path.cwd().name == 'helengine-ps1', 'run in the PS1 checkout')
    base = Path.cwd().parent/'builds/helengine-ps1'
    a = base/'link-singleA/native'
    session = json.loads(Path(__file__).with_name('single-pass.json').read_bytes())
    check(sha((a.parent/'scripts/build-scene-modules.py').read_bytes()) == session['sha256']['nativeDriver'],
          'unexpected resident linker driver')
    stored = json.loads((base/'code-iteration/restoredA.json').read_bytes())['objects']['native-objects/objects']
    cache = a.parent/'native-objects/objects'
    actual = {p.relative_to(cache).as_posix(): sha(p.read_bytes()) for p in cache.rglob('*.o')}
    check(len(actual) == session['residentSession']['objects']
          and actual == {n: record[1] for n,record in stored.items()}, 'unexpected initial objects')
    reference = json.loads(Path(__file__).with_name('measurements.json').read_bytes())['variants']
    first = json.loads((a/'manifest.json').read_text(encoding='utf-8-sig'))
    image = json.loads(Path('toolchain.lock.json').read_bytes())['image']['reference']
    check(image == first['docker_image'] and '@sha256:' in image, 'image mismatch')
    return base, a, session, cache, reference, first, image


def run_host(sequence, csharp):
    start = time.monotonic()
    base, a, session, cache, reference, first, image = frozen_inputs()
    b = base/'link-editB/native'
    second = json.loads((b/'manifest.json').read_text(encoding='utf-8-sig'))
    check(image == second['docker_image'], 'image mismatch')
    sources = [entries(m,'copied_inputs') for m in (first,second)]
    check(sources[0].keys() == sources[1].keys(), 'different input sets')
    changes = sorted(n for n in sources[0] if sources[0][n] != sources[1][n])
    check([n for n in changes if n.endswith(('.hpp','.cpp'))] == ['generated-core/HarnessSceneComponent.hpp'],
          'expected the single gain header edit')
    header = 'generated-core/HarnessSceneComponent.hpp'
    config = dict(changes=changes, media={v: reference[v]['media'] for v in 'AB'}, sequence=sequence,
                  csharp=csharp, headerSha={v: inventory[header] for v,inventory in zip('AB', sources)})
    from storage_paths import leased_root
    with tempfile.TemporaryDirectory(dir=leased_root(), prefix='native-replay-') as temp:
        archive = Path(temp)/'session.tar'
        with tarfile.open(archive,'x') as tar:
            tar.dereference = False
            read_inputs(base, a, cache, first, tar)
            for variant, root, inventory in zip('AB', (a,b), sources):
                for name, expected in inventory.items():
                    path = root/name
                    check(sha(path.read_bytes()) == expected, 'changed copied input ' + name)
                    if variant == 'A':
                        tar.add(path, 'work/' + name, recursive=False)
                    if name in changes and not (csharp and name == header):
                        tar.add(path, 'work/replay/' + variant + '/' + name, recursive=False)
            tar.add(Path(__file__), 'work/replay.py', recursive=False)
            data = json.dumps(config).encode()
            item = tarfile.TarInfo('work/replay.json')
            item.size = len(data)
            tar.addfile(item,io.BytesIO(data))
            check(all(m.isfile() and m.name.startswith(('work/', 'nativecache/'))
                      and '..' not in PurePosixPath(m.name).parts for m in tar.getmembers()), 'unsafe replay member')
        print(json.dumps(dict(prepareMs=round(1000*(time.monotonic()-start)), archiveBytes=archive.stat().st_size)),
              flush=True)
        begin = time.monotonic()
        command = ['docker','run','--rm','--pull=never','--network=none','--cpus=4','--memory=4g',
                        '--memory-swap=4g','--pids-limit=512','--tmpfs','/work:rw,size=512m',
                        '--tmpfs','/nativecache:rw,size=512m','--mount',
                        f'type=bind,source={archive},target=/session.tar,readonly',
                        '--env','NATIVE_OBJECT_ROOT=/nativecache/objects','--workdir','/work',image,'sh','-ec',
                        'tar -xf /session.tar -C / && exec python3 -B /work/replay.py --inside']
        if csharp:
            from live_codegen import Converter
            converter = Converter(base, Path(temp), reference)
            check(sha(converter.tool.with_suffix('.dll').read_bytes()) == session['sha256']['converterDll'],
                  'unexpected converter version')
            command.insert(2, '-i')
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
                check(proc.stdout.readline().strip() == 'ready', 'native session failed to start')
                for version in sequence:
                    edit_start = time.monotonic()
                    payload = converter.convert(version)
                    print(json.dumps(payload), file=proc.stdin, flush=True)
                    response = json.loads(proc.stdout.readline())
                    check(response['version'] == version and response['checkedFiles'] == 7, 'invalid response')
                    response.update(conversionMs=payload['conversionMs'],
                                    editToVerifiedMs=round(1000*(time.monotonic()-edit_start)))
                    print(json.dumps(response), flush=True)
                proc.stdin.close()
                check(proc.wait(timeout=30) == 0, 'native session failed')
        else:
            subprocess.run(command, check=True)
        print(json.dumps(dict(dockerTotalMs=round(1000*(time.monotonic()-begin)))))


def run_inside():
    check(Path.cwd() == Path('/work') and Path('/session.tar').is_file(), 'container only')
    config = json.loads(Path('replay.json').read_bytes())
    cache = Path('/nativecache/objects')
    previous = 'A'
    if config['csharp']:
        print('ready', flush=True)
    for version in config['sequence']:
        if config['csharp']:
            message = json.loads(input())
            header = base64.b64decode(message['header'], validate=True)
            check(message['variant'] == version and sha(header) == config['headerSha'][version], 'unexpected gain header')
        before = {p: p.stat().st_mtime_ns for p in cache.rglob('*.o')}
        start = time.monotonic()
        if previous != version:
            for name in config['changes']:
                if config['csharp'] and name == 'generated-core/HarnessSceneComponent.hpp':
                    Path(name).write_bytes(header)
                else:
                    Path(name).write_bytes((Path('replay')/version/name).read_bytes())
        subprocess.run([sys.executable,'-B','/work/scripts/build-scene-modules.py','--configuration','Release',
                        '--plan','/work/scene-modules/partition-plan.json','--jobs','4'], check=True)
        elapsed = round(1000*(time.monotonic()-start))
        changed = sorted(str(p.relative_to(cache)) for p in cache.rglob('*.o')
                         if before.get(p) != p.stat().st_mtime_ns)
        check(len(before) == 373 and all(p.is_file() for p in before), 'unexpected native cache')
        expected = ['generated-core/GeneratedRuntimeHarnessSceneComponentDeserializer.o',
                    'generated-core/HarnessSceneComponent.o'] if previous != version else []
        check(changed == expected, 'incorrect object invalidation ' + str(changed[:4]))
        for name, expected in config['media'][version].items():
            for directory in ('out','scene-modules/build-out'):
                check(sha((Path(directory)/name).read_bytes()) == expected, 'artifact mismatch ' + name)
        log = Path('scene-modules/build-scene-modules.log').read_text()
        check(log.count('["make",') == 1 and 'check-retail-memory.py' in log, 'unexpected link or memory gate')
        print(json.dumps(dict(version=version, buildMs=elapsed, recompiled=changed, checkedFiles=7)),flush=True)
        previous = version


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--sequence', default='ABABA')
    parser.add_argument('--csharp', action='store_true', help='Regenerate gameplay from C# for every step')
    args = parser.parse_args()
    check(1 <= len(args.sequence) <= 30 and set(args.sequence) <= set('AB'), 'invalid sequence')
    if args.inside:
        try:
            run_inside()
        except subprocess.CalledProcessError:
            print(Path('scene-modules/build-scene-modules.log').read_text()[-1100:], file=sys.stderr)
            sys.exit(1)
    else:
        run_host(args.sequence, args.csharp)
