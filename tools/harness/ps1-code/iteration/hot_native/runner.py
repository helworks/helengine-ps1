"""Resident-only replay. Reuse the pinned Python entry points in this single-threaded process."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import time


ROOT = Path('/work')
SCRIPTS = ROOT / 'scripts'
PLAN = ROOT / 'scene-modules/partition-plan.json'
STEPS = ('embed-authored-assets', 'write-scene-module-metadata', 'make',
         'check-retail-memory', 'pack-scene-module-disc')


def load(name):
    spec = importlib.util.spec_from_file_location('_hot_' + name.replace('-', '_'), SCRIPTS / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def invoke(module, argv):
    previous = sys.argv
    try:
        sys.argv = argv
        status = module.main(argv[1:]) if argv[0].endswith('/embed-authored-assets.py') else module.main()
        if status not in (None, 0):
            raise RuntimeError('failed ' + argv[0])
    finally:
        sys.argv = previous


class Runner:
    """Preserve make, nm, memory checks and packaging. Avoid five Python startups per edit."""
    quick = False
    unit_delta = ()

    def __init__(self, explicit=True):
        if Path.cwd() != ROOT or not Path('/session.tar').is_file():
            raise RuntimeError('requires the isolated replay container')
        self.explicit = explicit
        self.driver = load('build-scene-modules')
        self.modules = {name: load(name) for name in STEPS if name != 'make'}
        self.batch = self.driver.helper.command_batch
        self.driver.helper.command_batch = self.dispatch

    def dispatch(self, commands, jobs, log, *args, **kwargs):
        if not commands:
            return []
        if len(commands) != 1 or jobs != 1 or args or kwargs:
            raise RuntimeError('unexpected resident batch')
        command = list(map(str, commands[0]))
        index = len(self.times)
        if index >= len(STEPS):
            raise RuntimeError('unexpected extra command')
        name = STEPS[index]
        start = time.perf_counter()
        if name == 'make' and command[0] == 'make':
            # The pinned makefiles own all recipes, including the SDK and .dep inclusion.
            # For the four in-memory gameplay sources use the exact byte comparisons
            # made by serve(). Guest clock adjustments can put a source ahead of its .o.
            # The compiler's .dep files still determine the entire set of dependent objects.
            if self.explicit:
                command.append('-r')
            for unit, changed in self.unit_delta:
                flag = '--what-if=' if changed else '--assume-old='
                command.append(flag + (ROOT/'generated-core'/unit).as_posix())
            if self.quick:
                # Target-specific variables leave SDK flags and optimization levels alone.
                command.append('--trace')
                command.append('--eval=/nativecache/objects/generated-core/%.o: private CXXFLAGS += -g0 -pipe')
                command.append('--eval=scene-modules/build-out/helengine_ps1.elf: private LDFLAGS += '
                               '-Wl,--strip-debug,--no-print-map-discarded')
            result = self.batch([command], jobs, log)
            if self.quick:
                self.reasons = [line[:500] for line in result[0].splitlines()
                                if 'Harness' in line and 'target ' in line and '.o' in line]
        elif name in self.modules and command[:3] == ['python3', '-B', str(SCRIPTS / (name + '.py'))]:
            stdout, stderr = io.StringIO(), io.StringIO()
            try:
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    invoke(self.modules[name], command[2:])
            finally:
                with log.open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(command) + '\n' + stdout.getvalue() + stderr.getvalue() + '\n')
            result = [stdout.getvalue()]
        else:
            raise RuntimeError('unexpected command, expected ' + name)
        self.times[name] = round((time.perf_counter()-start)*1000, 3)
        return result

    def build(self):
        start = time.perf_counter()
        plan = json.loads(PLAN.read_text(encoding='utf-8-sig'))
        if plan['modules'] != [] or plan['slots'] != []:
            raise ValueError('resident replay requires an empty overlay plan')
        self.times = {}
        invoke(self.driver, [str(SCRIPTS/'build-scene-modules.py'), '--configuration', 'Release',
                             '--plan', str(PLAN), '--jobs', '4'])
        if tuple(self.times) != STEPS:
            raise RuntimeError('missing replay checks')
        report = dict(self.times, totalMs=round((time.perf_counter()-start)*1000, 3))
        if self.quick:
            report['makeReasons'] = self.reasons
        return report
