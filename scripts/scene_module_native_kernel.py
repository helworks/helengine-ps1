"""Measure native host imports using the canonical Makefile's source list and per-target flags."""
import concurrent.futures
import contextlib
import hashlib
import importlib.util
import json
import os
import pathlib
import shlex
import subprocess

spec = importlib.util.spec_from_file_location('scene_module_toolchain',
                                             pathlib.Path(__file__).with_name('scene_module_toolchain.py'))
tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tools)


def job_budget(requested, cgroup=pathlib.Path('/sys/fs/cgroup')):
    """Share one conservative limit across each non-overlapping compiler phase."""
    if requested < 1:
        raise ValueError('jobs must be positive')
    limits = [requested, len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity')
              else os.cpu_count() or 1]
    # The Docker cgroup namespace usually exposes the container as its root.
    # Also check nested limits when a host cgroup namespace is mounted.
    membership = pathlib.Path('/proc/self/cgroup')
    for controller in ('', 'cpu', 'cpu,cpuacct'):
        root = cgroup / controller
        groups = {root}
        if membership.is_file():
            for row in membership.read_text().splitlines():
                _, controllers, location = row.split(':', 2)
                if (('cpu' in controllers.split(',')) if controller else not controllers):
                    path = root / location.lstrip('/')
                    if '..' not in path.parts:
                        groups.update(p for p in (path, *path.parents) if root in p.parents)
        for group in groups:
            try:
                if controller:
                    quota = (group / 'cpu.cfs_quota_us').read_text().strip()
                    period = (group / 'cpu.cfs_period_us').read_text().strip()
                else:
                    quota, period = (group / 'cpu.max').read_text().split()
            except FileNotFoundError:
                continue
            if quota != 'max' and int(quota) > 0:
                limits.append(max(1, int(quota) // int(period)))
    return min(limits)


@contextlib.contextmanager
def exclusive_outputs(*folders):
    """Fail before touching a live run, including another bind of the same cache."""
    with contextlib.ExitStack() as stack:
        for folder in sorted({pathlib.Path(p).resolve() for p in folders}):
            folder.mkdir(parents=True, exist_ok=True)
            try:
                if os.name == 'nt':
                    import msvcrt
                    handle = stack.enter_context((folder / '.ps1-build.lock').open('a+b'))
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
                    stack.callback(os.close, fd)
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RuntimeError('Cannot reserve PS1 output: ' + str(folder)) from error
        yield


def ordered_jobs(items, jobs, worker):
    """Keep at most jobs processes active. Drain before returning the first failure in plan order."""
    if jobs < 1:
        raise ValueError('jobs must be positive')
    if jobs == 1:
        return [worker(item) for item in items]
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        iterator = iter(items)
        submitted, pending = [], set()
        while True:
            while len(pending) < jobs:
                try:
                    item = next(iterator)
                except StopIteration:
                    break
                future = pool.submit(worker, item)
                submitted.append(future)
                pending.add(future)
            if not pending:
                break
            done, pending = concurrent.futures.wait(pending, return_when=concurrent.futures.FIRST_COMPLETED)
            if any(f.exception() is not None for f in done):
                break
    return [f.result() for f in submitted]


def command_batch(commands, jobs, log, cwd=None, env=None):
    """Each child gets private pipes. Only the owner writes the ordered log."""
    records = [None] * len(commands)

    def execute(index):
        command = [str(value) for value in commands[index]]
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, env=env)
        records[index] = json.dumps(command) + '\n' + result.stdout + result.stderr + '\n'
        if result.returncode:
            raise RuntimeError('Native scene-module command failed: ' + command[0] + ' (see ' + str(log) + ')')
        return result.stdout

    try:
        return ordered_jobs(range(len(commands)), jobs, execute)
    finally:
        with log.open('a', encoding='utf-8') as stream:
            stream.writelines(record for record in records if record is not None)


def run(command, cwd, log):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    with log.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(command) + '\n' + result.stdout + result.stderr + '\n')
    if result.returncode:
        raise RuntimeError('Native kernel command failed; see ' + str(log))
    return result.stdout


def prepare_native_commands(args, generated, repository):
    """Read real make targets/flags without compiling or copying product sources."""
    root = args.output / 'native-kernel'
    root.mkdir(parents=True, exist_ok=True)
    objects = root / 'objects'
    objects.mkdir(exist_ok=True)
    work = root / 'inputs'
    work.mkdir(exist_ok=True)
    log = root / 'probe.log'
    log.write_text('', encoding='utf-8')
    legacy = work / 'Makefile'
    if legacy.exists() or legacy.is_symlink():
        if legacy.is_symlink() or legacy.read_bytes() != (repository / 'Makefile').read_bytes():
            raise ValueError('Legacy native kernel Makefile is not the known source snapshot')
        legacy.unlink()
    for name, target in (('src', repository / 'src'), ('third_party', repository / 'third_party'), ('generated-core', generated)):
        link = work / name
        if link.is_symlink():
            if link.resolve() != target.resolve():
                raise ValueError('Native kernel input link changed: ' + name)
        elif link.exists():
            raise ValueError('Native kernel input must be an isolated read-only link: ' + name)
        else:
            link.symlink_to(target, target_is_directory=True)
    modules = work / 'scene-modules'
    modules.mkdir(exist_ok=True)
    (modules / 'resident-sources.mk').write_text('PS1_RESIDENT_CORE_SRCS :=\n', encoding='utf-8')
    run(['python3', '-B', str(repository / 'scripts/write-scene-module-metadata.py'),
         '--declarations-only', '--output', str(modules / 'metadata')], work, log)
    makefile = str(repository / 'Makefile').replace(' ', '\\ ')
    (work / 'kernel-query.mk').write_text(
        'override MAKECMDGOALS := deepclean\ninclude ' + makefile + '\n'
        '.PHONY: he_ps1_native_sources\nhe_ps1_native_sources:\n'
        "\t@$(foreach source,$(filter src/%.cpp,$(SRCS)),printf '%s\\t%s\\n' '$(source)' '$(call ps1_object,$(source))';)\n",
        encoding='utf-8')
    common = ['make', '--no-print-directory', '-f', 'kernel-query.mk',
              'BUILD=Release', 'CORE_BOOT=1', 'AUTHORED=1', 'SCENE_MODULES=1',
              'NATIVE_OBJECT_ROOT=' + str(objects / 'make-plan')]
    if getattr(args, "hvid", False):
        common.append("HVID=1")
    if getattr(args, "cd_benchmark", False):
        common.append("CD_BENCHMARK=1")
    selected = run([*common, '-s', 'he_ps1_native_sources'], work, log).splitlines()
    pairs = sorted(set(line.strip() for line in selected if line.strip()))
    if not pairs:
        raise ValueError('Canonical makefile selected no resident native host sources')
    commands = []
    for pair in pairs:
        fields = pair.split('\t')
        if len(fields) != 2:
            raise ValueError('Canonical makefile did not return a source/object pair: ' + pair)
        relative, target = fields
        source = (work / relative).resolve()
        if not source.is_relative_to((repository / 'src').resolve()) or not source.is_file():
            raise ValueError('Native make source escapes the platform source tree: ' + relative)
        if not pathlib.Path(target).is_relative_to(objects):
            raise ValueError('Canonical native object is not external: ' + target)
        dry = run([*common, '-n', target], work, log)
        compiler_commands = [shlex.split(line) for line in dry.splitlines() if line.startswith(args.compiler + ' ')]
        if len(compiler_commands) != 1 or '-c' not in compiler_commands[0] or '-o' not in compiler_commands[0]:
            raise ValueError('Expected exactly the real compiler command for ' + relative)
        command = compiler_commands[0]
        if (work / command[-1]).resolve() != source:
            raise ValueError('Make compiler command selected a different native source')
        # Keep make's exact per-target flags; only output/dependency paths change.
        command[-1] = str(source)
        identity = hashlib.sha256(relative.encode()).hexdigest()[:24]
        obj = objects / (identity + '.o')
        dependency = objects / (identity + '.d')
        for flag, value in (('-o', obj), ('-MF', dependency), ('-MT', obj)):
            if flag in command:
                command[command.index(flag) + 1] = str(value)
            else:
                command.extend([flag, str(value)])
        if '-MMD' not in command:
            command.append('-MMD')
        commands.append({'sourcePath': str(source), 'objectPath': str(obj),
                         'commandArguments': command, 'makeTarget': target})
    return root, work, log, modules, commands


def kernel_key(entry, work, compiler, toolchain, shared=None):
    """Only normalize the exact external-object suffix from the PS1 Makefile."""
    command = entry['commandArguments']
    source = pathlib.Path(entry['sourcePath'])
    obj = pathlib.Path(entry['objectPath'])
    suffix = ['-MMD', '-MP', '-MT', str(obj), '-MF', str(obj.with_suffix('.d')),
              '-c', '-o', str(obj), str(source)]
    if toolchain is None or command[0] != compiler or command[-len(suffix):] != suffix:
        return None
    flags = command[1:-len(suffix)]
    # Never let a supplementary output option on the probe touch build products.
    if any(f.startswith(('@', '-M', '-o', '-B', '-save-temps', '-specs', '-fplugin', '-Wp,'))
           for f in flags):
        return None
    identity = [1, toolchain, str(work.resolve()), command]
    return tools.unit_key(compiler, flags, source, obj, identity, cwd=work, shared=shared)


def kernel_files(entry):
    obj = pathlib.Path(entry['objectPath'])
    return obj, obj.with_suffix('.d'), obj.with_suffix('.kernel-cache.json')


def kernel_hit(entry, key):
    obj, dep, record = kernel_files(entry)
    if key is None or any(path.is_symlink() for path in (obj, dep, record)):
        return False
    try:
        saved = json.loads(record.read_bytes())
        return (isinstance(saved, dict) and saved.get('key') == key
                and obj.stat().st_size > 0 and dep.stat().st_size > 0
                and saved.get('object') == tools.digest(obj) and saved.get('dependencies') == tools.digest(dep))
    except (ValueError, OSError):
        return False


def compile_native_kernel(args, generated, repository):
    """Compile only native objects with the canonical external-target flags."""
    manifest = args.output / 'native-kernel/native-symbols.json'
    manifest.unlink(missing_ok=True)
    root, work, log, modules, commands = prepare_native_commands(args, generated, repository)
    objects = [entry['objectPath'] for entry in commands]
    if len(set(objects)) != len(objects):
        raise ValueError('Duplicate native kernel object')
    toolchain = tools.toolchain_key(args.compiler, [])

    shared = tools.SharedInputs()

    def key_for(entry):
        return kernel_key(entry, work, args.compiler, toolchain, shared)

    keys = ordered_jobs(commands, args.jobs, key_for)
    misses = [(entry, key) for entry, key in zip(commands, keys) if not kernel_hit(entry, key)]
    for entry, key in misses:
        obj, dep, record = kernel_files(entry)
        record.unlink(missing_ok=True)
        obj.unlink(missing_ok=True)
        if key is not None:
            dep.unlink(missing_ok=True)
    command_batch([entry['commandArguments'] for entry, _ in misses], args.jobs, log, work,
                  env=tools.compiler_environment())
    # Keep nm authoritative even on fully warm builds. Never cache a failed scan.
    results = command_batch([[args.nm, '-u', obj] for obj in objects], args.jobs, log, work)

    def verify(item):
        entry, key = item
        if key != kernel_key(entry, work, args.compiler, toolchain):
            raise RuntimeError('Native kernel inputs changed during compilation: ' + entry['sourcePath'])

    cacheable = [(entry, key) for entry, key in misses if key is not None]
    ordered_jobs(cacheable, args.jobs, verify)
    shared.verify()
    for entry, key in cacheable:
        obj, dep, record = kernel_files(entry)
        pending = record.with_suffix('.pending')
        pending.unlink(missing_ok=True)
        with pending.open('x', encoding='utf-8') as stream:
            json.dump(dict(key=key, object=tools.digest(obj), dependencies=tools.digest(dep)), stream)
        pending.replace(record)
    units = []
    imports = set()
    for entry, undefined in zip(commands, results):
        source = pathlib.Path(entry['sourcePath'])
        obj = pathlib.Path(entry['objectPath'])
        command = entry['commandArguments']
        symbols = sorted({line.split()[-1] for line in undefined.splitlines() if line.split()})
        imports.update(symbols)
        units.append({'sourcePath': str(source), 'objectPath': str(obj), 'commandArguments': command,
                      'sourceSha256': hashlib.sha256(source.read_bytes()).hexdigest(), 'undefinedSymbols': symbols})
    result = {'schemaVersion': 1, 'policy': 'make-nm-v1', 'nativeUnits': units,
              'residentNativeImportSymbols': sorted(imports),
              'makefileSha256': hashlib.sha256((repository / 'Makefile').read_bytes()).hexdigest(),
              'metadataDeclarationsSha256': hashlib.sha256((modules / 'metadata/ps1_scene_module_metadata.hpp').read_bytes()).hexdigest(),
              'entireCoreCompiled': False}
    manifest.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return result
