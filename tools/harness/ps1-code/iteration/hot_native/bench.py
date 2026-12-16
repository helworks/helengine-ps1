"""Offline comparison for the pinned A/B edit. Launch from the PS1 checkout."""
import io
import json
from pathlib import Path, PurePosixPath
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time


def host():
    iteration = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(iteration))
    from replay_native import read_inputs, entries, check, sha

    check(Path.cwd().name == 'helengine-ps1', 'run from helengine-ps1')
    base = Path.cwd().parent/'builds/helengine-ps1'
    a, b = (base/name/'native' for name in ('link-singleA', 'link-editB'))
    session = json.loads((iteration/'single-pass.json').read_bytes())
    check(sha((a.parent/'scripts/build-scene-modules.py').read_bytes()) == session['sha256']['nativeDriver'],
          'driver changed')
    cache = a.parent/'native-objects/objects'
    stored = json.loads((base/'code-iteration/restoredA.json').read_bytes())['objects']['native-objects/objects']
    actual = {p.relative_to(cache).as_posix(): sha(p.read_bytes()) for p in cache.rglob('*.o')}
    check(len(actual) == 373 and actual == {n: r[1] for n,r in stored.items()}, 'object drift')
    reference = json.loads((iteration/'measurements.json').read_bytes())['variants']
    manifests = [json.loads((root/'manifest.json').read_text(encoding='utf-8-sig')) for root in (a,b)]
    image = json.loads(Path('toolchain.lock.json').read_bytes())['image']['reference']
    check('@sha256:' in image and all(m['docker_image'] == image for m in manifests), 'image')
    inputs = [entries(m,'copied_inputs') for m in manifests]
    check(inputs[0].keys() == inputs[1].keys(), 'input sets')
    changes = sorted(k for k in inputs[0] if inputs[0][k] != inputs[1][k])
    check([n for n in changes if n.endswith(('.cpp', '.hpp'))] == ['generated-core/HarnessSceneComponent.hpp'],
          'unexpected edit')
    config = dict(changes=changes, media={v: reference[v]['media'] for v in 'AB'},
                  profile='--profile' in sys.argv, paired='--paired' in sys.argv,
                  pythonOnly='--python-only' in sys.argv)
    from storage_paths import leased_root
    with tempfile.TemporaryDirectory(dir=leased_root(), prefix='hot-native-') as temp:
        archive = Path(temp)/'session.tar'
        with tarfile.open(archive,'x') as tar:
            read_inputs(base, a, cache, manifests[0], tar)
            for variant, root, inventory in zip('AB', (a,b), inputs):
                for name, expected in inventory.items():
                    path = root/name
                    check(sha(path.read_bytes()) == expected, 'input drift ' + name)
                    if variant == 'A':
                        tar.add(path, 'work/' + name, recursive=False)
                    if name in changes:
                        tar.add(path, 'work/replay/' + variant + '/' + name, recursive=False)
            tar.add(Path(__file__), 'work/bench.py', recursive=False)
            tar.add(Path(__file__).with_name('runner.py'), 'work/hot_runner.py', recursive=False)
            data = json.dumps(config).encode()
            item = tarfile.TarInfo('work/bench.json')
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
            check(all(m.isfile() and m.name.startswith(('work/', 'nativecache/'))
                      and '..' not in PurePosixPath(m.name).parts for m in tar.getmembers()), 'unsafe replay member')
        subprocess.run(['docker','run','--rm','--pull=never','--network=none','--cpus=4','--memory=4g',
                        '--memory-swap=4g','--pids-limit=512','--tmpfs','/work:rw,size=512m',
                        '--tmpfs','/nativecache:rw,size=512m','--mount',
                        f'type=bind,source={archive},target=/session.tar,readonly',
                        '--env','NATIVE_OBJECT_ROOT=/nativecache/objects','--workdir','/work',image,'sh','-ec',
                        'tar -xf /session.tar -C / && exec python3 -B /work/bench.py --inside'], check=True)


def inside():
    from hot_runner import Runner
    from hashlib import sha256
    if Path.cwd() != Path('/work') or not Path('/session.tar').is_file():
        raise ValueError('container only')
    config = json.loads(Path('bench.json').read_bytes())
    cache = Path('/nativecache/objects')
    refs = {}
    runner = Runner(explicit=not config['pythonOnly'])
    if config['profile'] or config['paired']:
        def profile_batch(commands, jobs, log):
            command, = commands
            start = time.perf_counter()
            with log.open('a') as stream, subprocess.Popen(command, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True) as proc:
                stream.write(json.dumps(command)+'\n')
                for line in proc.stdout:
                    stream.write(line)
                    if line.startswith(('mipsel-none-elf-', 'make -C')):
                        print(line.split()[0], round(1000*(time.perf_counter()-start)), flush=True)
                if proc.wait():
                    raise RuntimeError(log.read_text()[-1200:])
            return ['']
        runner.batch = profile_batch
    samples = {'standard': [], 'hot': []}
    previous = 'A'
    for index, version in enumerate('ABABABABA'):
        mode = 'hot' if index % 4 in (2,3) else 'standard'
        before = {p: p.stat().st_mtime_ns for p in cache.rglob('*.o')}
        start = time.perf_counter()
        if previous != version:
            for name in config['changes']:
                Path(name).write_bytes((Path('replay')/version/name).read_bytes())
        profile = {}
        if config['paired']:
            runner.explicit = mode == 'hot'
        if mode == 'hot' or config['paired']:
            profile = runner.build()
        else:
            subprocess.run([sys.executable,'-B','/work/scripts/build-scene-modules.py','--configuration','Release',
                            '--plan','/work/scene-modules/partition-plan.json','--jobs','4'], check=True)
        elapsed = round(1000*(time.perf_counter()-start), 2)
        changed = sorted(str(p.relative_to(cache)) for p in cache.rglob('*.o') if before.get(p) != p.stat().st_mtime_ns)
        expected = ['generated-core/GeneratedRuntimeHarnessSceneComponentDeserializer.o',
                    'generated-core/HarnessSceneComponent.o'] if previous != version else []
        if len(before) != 373 or not all(p.is_file() for p in before) or changed != expected:
            raise ValueError('incorrect object invalidation ' + str(changed[:4]))
        if len(config['media'][version]) != 7:
            raise ValueError('incomplete references')
        for name, digest in config['media'][version].items():
            for directory in ('out','scene-modules/build-out'):
                if sha256((Path(directory)/name).read_bytes()).hexdigest() != digest:
                    raise ValueError('artifact mismatch ' + name)
        memory = Path('scene-modules/memory-measurement-receipt.json').read_bytes()
        if not json.loads(memory)['retailRamGatePassed'] or refs.setdefault(version,memory) != memory:
            raise ValueError('memory checks changed')
        log = Path('scene-modules/build-scene-modules.log').read_text()
        if log.count('["make",') != 1 or 'check-retail-memory.py' not in log:
            raise ValueError('unexpected link or memory gate')
        verified = round(1000*(time.perf_counter()-start), 2)
        print(json.dumps(dict(version=version, mode=mode, buildMs=elapsed, verifiedMs=verified,
                              recompiled=len(changed), checks=14, stages=profile)), flush=True)
        if index:
            samples[mode].append(elapsed)
        previous = version
    print(json.dumps(dict(medianBuildMs={k:statistics.median(v) for k,v in samples.items()},
                          memorySha256={v:sha256(m).hexdigest() for v,m in refs.items()})))


if __name__ == '__main__':
    if sys.argv[1:] == ['--inside']:
        inside()
    else:
        host()
