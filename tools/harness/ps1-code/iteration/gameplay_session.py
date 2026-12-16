"""Build resident PS1 gameplay edits from C# in a single headless container."""
import argparse
import base64
import contextlib
from collections import OrderedDict
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

NAMES = ('HarnessSceneComponent.cs', 'HarnessState.cs')
UNITS = tuple(Path(name).stem + ext for name in NAMES for ext in ('.hpp', '.cpp'))
MEDIA = tuple('helengine_ps1.' + ext for ext in ('bin', 'cue', 'json', 'ps-exe', 'map', 'elf')) + ('scene-modules-receipt.json',)
PLAYABLE = tuple(name for name in MEDIA if not name.endswith(('.elf', '.map')))
HEADER_LITERAL = re.compile(rb'(?m)^(    inline static const uint32_t \w+ = )\d+U;(?=\r?$)')
GAIN = re.compile(rb'(?m)^(        public const uint CodeGain = )\d+u;')


def check(value, reason):
    if not value:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 2)


def generated(folder):
    return {name: (folder/name).read_bytes() for name in UNITS}


def contract(folder):
    report = json.loads((folder/'cpp-conversion-report.json').read_bytes())
    check(not any(report.get(k) for k in ('hasErrors', 'errorCount', 'unsupportedConstructCount', 'unsupportedMemberCount')),
          'conversion contains errors or unsupported constructs')
    return {name: report[name] for name in ('assemblyName', 'emittedTypeCount', 'activeProfiles',
                                            'buildFeatures', 'registeredRuntimeRequirements')}


def compatible(original, new):
    check(set(new) == set(UNITS), 'incomplete generated unit set')
    for name, content in new.items():
        baseline = original[name]
        if name.endswith('.hpp'):
            check(HEADER_LITERAL.sub(rb'\1#U;', content) == HEADER_LITERAL.sub(rb'\1#U;', baseline),
                  'full build required: changed type layout or interface in ' + name)
        else:
            directives = lambda data: [line for line in data.splitlines() if line.lstrip().startswith(b'#')]
            check(directives(content) == directives(baseline), 'full build required: changed dependencies in ' + name)


def verify_media(folder, products=MEDIA):
    hashes = {n: digest((folder/n).read_bytes()) for n in products}
    image = (folder/'helengine_ps1.bin').read_bytes()
    meta = json.loads((folder/'helengine_ps1.json').read_bytes())
    check(meta['sectorMode'] == 'MODE2/2048' and meta['sectorBytes'] == 2048 and len(image) % 2048 == 0
          and meta['discBytes'] == len(image) and meta['discSha256'] == digest(image), 'bad disc manifest')
    check([x['name'] for x in meta['files']] == ['ASSETS.BIN', 'BOOT.EXE', 'SYSTEM.CNF'], 'disc layout changed')
    end = 0
    for entry in meta['files']:
        start = entry['firstSector'] * 2048
        size = entry['byteLength']
        check(start >= end and size > 0 and start + size <= len(image), 'invalid disc range')
        end = start + size
        check(digest(image[start:end]) == entry['sha256'], 'disc member mismatch: ' + entry['name'])
        if entry['name'] == 'BOOT.EXE':
            check(entry['sha256'] == hashes['helengine_ps1.ps-exe'], 'wrong executable on disc')
    receipt = json.loads((folder/'scene-modules-receipt.json').read_bytes())
    check(receipt['passed'] is True and receipt['slots'] == [] and receipt['sceneCount'] == 1
          and receipt.get('ramMiB', 2) == 2 and not receipt.get('externalHvid', {}).get('files')
          and receipt['heapStart'] + receipt['cacheBudgetBytes'] + receipt['runtimeHeapReserveBytes']
          <= receipt['heapCeiling'] == 0x801f0000, 'resident memory validation failed')
    return hashes


def serve(products, object_count, quick=False):
    check(Path.cwd() == Path('/work') and Path('/session.tar').is_file(), 'container only')
    core = Path('generated-core')
    cache = Path('/nativecache/objects')
    original = generated(core)
    runner = None
    if Path('hot_runner.py').exists():
        from hot_runner import Runner
        runner = Runner()
        runner.quick = quick
    print('ready', flush=True)
    for step, line in enumerate(sys.stdin):
        request = json.loads(line)
        inputs = {n: base64.b64decode(v, validate=True) for n,v in request.items()}
        compatible(original, inputs)
        before = {p: p.stat().st_mtime_ns for p in cache.rglob('*.o')}
        start = time.perf_counter()
        edits = []
        for name, data in inputs.items():
            if (core/name).read_bytes() != data:
                (core/name).write_bytes(data)
                edits.append(name)
        profile = None
        if runner:
            if step:
                runner.unit_delta = tuple((name, name in edits) for name in UNITS)
            profile = runner.build()
        else:
            subprocess.run([sys.executable, '-B', '/work/scripts/build-scene-modules.py', '--configuration', 'Release',
                            '--plan', '/work/scene-modules/partition-plan.json', '--jobs', '4'],
                           check=True, stdout=sys.stderr, timeout=120)
        duration = elapsed(start)
        changed = sorted(p.relative_to(cache).as_posix() for p in cache.rglob('*.o')
                         if before.get(p) != p.stat().st_mtime_ns)
        check(len(before) == object_count and all(p.is_file() for p in before), 'unexpected cache contents')
        for name in edits:
            if name.endswith('.cpp'):
                check('generated-core/' + Path(name).stem + '.o' in changed, 'stale object ' + name)
        check(not edits or changed, 'no recompilation after gameplay edit')
        hashes = verify_media(Path('out'))
        check(all(digest((Path('scene-modules/build-out')/n).read_bytes()) == hashes[n] for n in MEDIA),
              'native handoff mismatch')
        measure = json.loads(Path('scene-modules/memory-measurement-receipt.json').read_bytes())
        check(measure['retailRamGatePassed'] is True and measure['residentElfSha256'] == hashes['helengine_ps1.elf'],
              'retail memory receipt mismatch')
        target = Path('/delivery')/str(step)
        target.mkdir()
        for name in products:
            shutil.copyfile(Path('out')/name, target/name)
        print(json.dumps(dict(step=step, media=hashes, nativeMs=duration, recompiled=changed,
                              changedInputs=edits, profile=profile)), flush=True)


def stage(base, native, cache, manifest, path, optimized):
    from replay_native import entries, read_inputs
    with tarfile.open(path, 'x') as tar:
        if native is not None:
            read_inputs(base, native, cache, manifest, tar)
            for name, expected in entries(manifest, 'copied_inputs').items():
                check(digest((native/name).read_bytes()) == expected, 'changed initial input ' + name)
                tar.add(native/name, 'work/' + name, recursive=False)
        tar.add(Path(__file__), 'work/session.py', recursive=False)
        if optimized:
            tar.add(Path(__file__).parent/'hot_native/runner.py', 'work/hot_runner.py', recursive=False)
        check(all(m.isfile() and m.name.startswith(('work/', 'nativecache/'))
                  and '..' not in Path(m.name).parts for m in tar.getmembers()), 'unexpected archive member')


def with_gain(original, gain):
    check(0 <= gain <= 4294967295, 'gain must fit uint32')
    component, count = GAIN.subn(lambda m: m[1] + str(gain).encode() + b'u;', original[0])
    check(count == 1, 'missing or repeated CodeGain')
    return component, original[1]


def watch(folder, original, wait=time.sleep, stop_file=None):
    """Require two equal reads across a save, including editor rename/replacement."""
    previous = original
    pending = None
    while True:
        try:
            wait(0.025)
            if stop_file is not None and stop_file.exists():
                return
            current = tuple((folder/name).read_bytes() for name in NAMES)
        except (FileNotFoundError, PermissionError):
            pending = None
            continue
        except KeyboardInterrupt:
            return
        if current == previous or current != pending:
            pending = current
            continue
        previous = current
        yield current


def source_edits(args, original):
    yield original
    if args.gains:
        for gain in args.gains:
            yield with_gain(original, gain)
    elif args.sources:
        for folder in args.sources:
            yield tuple((folder/name).read_bytes() for name in NAMES)
    elif args.watch:
        yield from watch(args.watch, original, stop_file=args.stop_file)
    else:
        while True:
            try:
                if input('Enter para compilar a cópia atual, q para sair > ').strip().lower() == 'q':
                    break
            except EOFError:
                break
            try:
                yield tuple((args.interactive/name).read_bytes() for name in NAMES)
            except OSError as error:
                print(str(error), file=sys.stderr)


def publish_latest(pending, destination, wait=time.sleep):
    """A short-lived Windows reader can temporarily deny replacement of latest.json."""
    for delay in (0.01,0.02,0.04,0.08,0.16):
        try:
            pending.replace(destination)
            return
        except PermissionError:
            wait(delay)
    pending.replace(destination)


class PreviewCache:
    """Verified, immutable playable bytes scoped to one process, converter and native profile."""
    def __init__(self, budget=32 * 1024 * 1024):
        self.budget = budget
        self.used = 0
        self.entries = OrderedDict()

    def remember(self, key, folder, message):
        files = {name: (folder/name).read_bytes() for name in PLAYABLE}
        size = sum(map(len, files.values()))
        if size > self.budget:
            return
        check(all(digest(data) == message['media'][n] for n,data in files.items()), 'changed preview')
        while self.used + size > self.budget:
            self.used -= self.entries.popitem(last=False)[1][0]
        self.entries[key] = (size, files, message['step'], message['media'], message['generated'])
        self.used += size

    def restore(self, key, delivery, step):
        if key not in self.entries:
            return None
        self.entries.move_to_end(key)
        _, files, origin, media, generated = self.entries[key]
        folder = delivery/f'cached-{step}'
        folder.mkdir()
        for name, data in files.items():
            (folder/name).write_bytes(data)
        # Neither worker advanced. A subsequent miss sends both complete C# sources and all four units.
        return folder, dict(step=step, media=media, generated=generated, nativeMs=0, recompiled=[],
                            changedInputs=[], profile=None, reusedFromStep=origin)


def run(args):
    from live_codegen import Converter, PS1_OPTIONS
    from replay_native import frozen_inputs
    from storage_paths import leased_root
    lease = leased_root()
    started = time.perf_counter()
    if args.watch:
        check(all((args.watch/name).is_file() for name in NAMES), 'watch requires both gameplay sources')
    profile = None
    if args.profile:
        from build_profile import open_profile
        profile, config = open_profile(args.profile)
        base = profile.parents[1]
        image = config['image']
        reference = {'A':config['evidence']}
        converter_digest = config['converterSha256']
        native = cache = manifest = None
        object_count = config['objects']
    else:
        base, native, session, cache, reference, manifest, image = frozen_inputs()
        converter_digest = session['sha256']['converterDll']
        object_count = session['residentSession']['objects']
    import uuid
    replay = None
    if args.rerun_firmware:
        from local_rerun import LocalRerun
        replay = LocalRerun(lease, base, args.rerun_firmware, args.frames, ram_preview=args.ram_preview)
    destination = base/('gameplay-' + uuid.uuid4().hex[:12])
    destination.mkdir()
    print(json.dumps(dict(session=str(destination))), flush=True)
    with contextlib.ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='session-', dir=lease)))
        delivery = temp/'delivery'
        delivery.mkdir()
        archive = temp/'session.tar'
        stage(base, native, cache, manifest, archive, args.fast_native)
        converter = Converter(base, temp, reference, profile)
        check(digest(converter.tool.with_suffix('.dll').read_bytes()) == converter_digest,
              'unexpected converter')
        original = (converter.original, converter.original_state)
        check(all(digest(data) == reference['A']['source']['sha256']['codebase/Harness/' + name]
                  for name,data in zip(NAMES, original)), 'unexpected initial gameplay files')
        converter.component.write_bytes(original[0])
        command = ['docker','run','--rm','-i','--pull=never','--network=none','--cpus=4','--memory=4g',
                   '--memory-swap=4g','--pids-limit=512','--tmpfs','/work:rw,size=512m',
                   '--tmpfs','/nativecache:rw,size=512m','--mount',f'type=bind,source={archive},target=/session.tar,readonly',
                   '--mount',f'type=bind,source={delivery},target=/delivery',
                   '--env','NATIVE_OBJECT_ROOT=/nativecache/objects','--env','HVID_PROBE=0','--workdir','/work',image,'sh','-ec',
                   'tar -xf /session.tar -C / && exec python3 -B /work/session.py --inside --objects ' + str(object_count)]
        if profile:
            command[2:2] = ['--mount', f'type=bind,source={profile/"inputs.tar"},target=/base.tar,readonly']
            command[-1] = 'tar -xf /base.tar -C / && ' + command[-1]
        products = PLAYABLE if args.disc_only else MEDIA
        if args.disc_only:
            command[-1] += ' --disc-only'
        if args.quick:
            command[-1] += ' --quick'
        proc = stack.enter_context(subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
        worker = None
        if args.fast_codegen:
            from hot_codegen.client import HotConverter
            worker = stack.enter_context(HotConverter(converter.project, converter.tool, converter.catalog,
                                                       converter.env, options=PS1_OPTIONS, gameplay_only=args.quick))
        check(proc.stdout.readline().strip() == 'ready', 'session startup failed')
        print(json.dumps(dict(startupMs=elapsed(started))), flush=True)
        previews = PreviewCache() if args.quick else None
        raw = None
        if args.raw:
            from fast_disc import DiscConverter
            raw = DiscConverter()
        native_step = 0
        observed = {}
        accepted = 0
        for files in source_edits(args, original):
            start = time.perf_counter()
            source = {name: digest(data) for name, data in zip(NAMES, files)}
            key = tuple(source.values())
            hit = previews.restore(key, delivery, accepted) if previews else None
            if hit:
                folder, message = hit
                conversion = 0
            else:
                try:
                    output = converter.emit(*files, worker=worker)
                    units = generated(output)
                    requirements = contract(output)
                    if accepted == 0:
                        baseline = units
                        if profile:
                            check({n:digest(data) for n,data in units.items()} == config['generated'],
                                  'initial converter output differs from captured CLI')
                        else:
                            check(units == generated(native/'generated-core'), 'initial converter output differs from native reference')
                        initial = requirements
                    check(requirements == initial, 'full build required: features or runtime requirements changed')
                    compatible(baseline, units)
                except (ValueError, RuntimeError) as error:
                    if not (args.interactive or args.watch) or not accepted:
                        raise
                    print(str(error), file=sys.stderr)
                    if args.watch:
                        print(json.dumps(dict(event='rejected', lastVerifiedStep=accepted-1)), flush=True)
                    continue
                conversion = elapsed(start)
                payload = {n: base64.b64encode(v).decode() for n,v in units.items()}
                print(json.dumps(payload), file=proc.stdin, flush=True)
                line = proc.stdout.readline()
                check(line, 'native session closed before delivering a verified disc')
                message = json.loads(line)
                check(message['step'] == native_step, 'out-of-order native response')
                folder = delivery/str(native_step)
                native_step += 1
                message.update(step=accepted, reusedFromStep=None, generated={n:digest(v) for n,v in units.items()})
            media = message['media']
            check(set(media) == set(MEDIA) and verify_media(folder, products) == {n:media[n] for n in products},
                  'delivery mismatch')
            compare = PLAYABLE if args.quick else MEDIA
            if key in observed:
                check(all(media[n] == observed[key][n] for n in compare), 'non-repeatable result')
            for label, info in reference.items():
                if all(info['source']['sha256']['codebase/Harness/' + name] == h for name,h in source.items()):
                    check(all(media[n] == info['media'][n] for n in compare), 'known variant mismatch ' + label)
                    message['reference'] = label
            check(media['helengine_ps1.cue'] == reference['A']['media']['helengine_ps1.cue'], 'cue mismatch')
            observed[key] = media
            if previews and not hit:
                previews.remember(key, folder, message)
            raw_info = {}
            if raw:
                raw_start = time.perf_counter()
                cue = raw.prepare(folder, folder/'raw')
                raw_info = dict(rawCue=f'{accepted:03}/raw/{cue.name}',
                                rawSha256=digest(cue.with_suffix('.bin').read_bytes()), rawMs=elapsed(raw_start))
            message.update(source=source, conversionMs=conversion, editToVerifiedMs=elapsed(start), qualification=False,
                           buildProfile=args.profile or 'historical',
                           exported=products, fastNative=args.fast_native, fastCodegen=args.fast_codegen, quick=args.quick,
                           **raw_info)
            (folder/'iteration.json').write_text(json.dumps(message,indent=2) + '\n', encoding='utf8')
            for name, data in zip(NAMES, files):
                (folder/name).write_bytes(data)
            folder.rename(destination/f'{accepted:03}')
            latest = temp/'latest.pending'
            latest.write_text(json.dumps(dict(step=accepted, cue=f'{accepted:03}/helengine_ps1.cue',
                                               sha256=media['helengine_ps1.bin'], **raw_info)) + '\n', encoding='utf8')
            publish_latest(latest, destination/'latest.json')
            if replay:
                print(json.dumps(dict(delivered=accepted, disc=media['helengine_ps1.bin'])), flush=True)
                report = replay.measure(destination/raw_info['rawCue'], raw_info['rawSha256'])
                (destination/f'{accepted:03}'/'rerun.json').write_text(json.dumps(report,indent=2)+'\n', encoding='utf8')
                message.update(rerunMs=report['rerunMs'], frame=report['frame'], result=report['result'])
            print(json.dumps({k:v for k,v in message.items() if k not in ('media','source','generated','exported','profile')} |
                             {'disc':media['helengine_ps1.bin']}), flush=True)
            accepted += 1
            if args.watch and args.limit is not None and accepted > args.limit:
                break
        proc.stdin.close()
        check(proc.wait(timeout=30) == 0, 'session failed')
        delivery.rmdir()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--objects', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--stop-file', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--profile', help='Name of a verified CLI capture under gameplay-profiles')
    modes.add_argument('--gains', nargs='+', type=int)
    modes.add_argument('--sources', nargs='+', type=Path)
    modes.add_argument('--interactive', type=Path)
    modes.add_argument('--watch', type=Path, help='Rebuild after saving either C# source in this folder until Ctrl+C')
    parser.add_argument('--limit', type=int, help='End watch after this many successful edits, excluding the initial A')
    parser.add_argument('--fast-native', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--fast-codegen', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--disc-only', action='store_true', help='Verify all products but leave the ELF and map in memory')
    parser.add_argument('--quick', action='store_true', help='Disc-only gameplay preview without ELF debug symbols')
    parser.add_argument('--raw', action='store_true', help='Also deliver a Mednafen-ready MODE2/2352 disc')
    parser.add_argument('--rerun-firmware', type=Path, help='Opt in to a muted WSL cold run using OpenBIOS 12c22eed')
    parser.add_argument('--frames', type=int, default=900)
    parser.add_argument('--ram-preview', action='store_true', help='Preload small CDs and use a private tmpfs guest home')
    args = parser.parse_args()
    if args.ram_preview and not args.rerun_firmware:
        parser.error('--ram-preview requires --rerun-firmware')
    if args.rerun_firmware:
        args.raw = True
        if not 1 <= args.frames <= 5000:
            parser.error('expected 1..5000 frames')
    if args.quick and not (args.disc_only and args.fast_native and args.fast_codegen):
        parser.error('--quick requires --disc-only, --fast-native and --fast-codegen')
    if args.limit is not None and (not args.watch or args.limit < 1):
        parser.error('--limit requires --watch and a positive integer')
    if not args.fast_codegen and not args.gains:
        parser.error('editing source files requires the Roslyn structure checks')
    if args.inside:
        serve(PLAYABLE if args.disc_only else MEDIA, args.objects, args.quick)
    else:
        try:
            run(args)
        except KeyboardInterrupt:
            sys.exit(130)
