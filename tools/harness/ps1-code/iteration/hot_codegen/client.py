"""Persistent PS1 converter for live_codegen. Only explicit, isolated Harness projects are supported."""
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import tempfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[5] / 'builds/helengine-ps1'


def sweet_root(env=None):
    """Require a caller-verified, existing Sweet Storage lease. Never select a fallback directory."""
    env = os.environ if env is None else env
    value = env.get('HELWORKS_SWEET_TEMP')
    if not value:
        raise ValueError('Set HELWORKS_SWEET_TEMP to the absolute lease returned by storage.request_folder')
    root = Path(value)
    if (not root.is_absolute() or root.parent != Path('C:/sweet-temp')
            or not root.is_dir() or root.resolve(strict=True) != root):
        raise ValueError('HELWORKS_SWEET_TEMP must be an existing, unlinked lease directly under C:/sweet-temp')
    return root


def leased_environment(env):
    """Keep subprocess scratch and SDK state inside the caller's lease without changing global process state."""
    root = str(sweet_root(env))
    return dict(env, TMP=root, TEMP=root, TMPDIR=root, DOTNET_CLI_HOME=root,
                DOTNET_GENERATE_ASPNET_CERTIFICATE='false', DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE='1',
                DOTNET_CLI_TELEMETRY_OPTOUT='1', DOTNET_NOLOGO='1',
                DOTNET_CLI_USE_MSBUILD_SERVER='0', MSBUILDDISABLENODEREUSE='1')


class HotConverter:
    def __init__(self, project, tool, catalog, env, options=None, timeout=120, *, gameplay_only=False):
        self.env = leased_environment(env)
        self.lease = sweet_root(self.env)
        self.project = Path(project).resolve(strict=True)
        if not self.project.is_relative_to(self.lease):
            raise ValueError('The isolated project and its outputs must be inside HELWORKS_SWEET_TEMP')
        if options is None:
            from live_codegen import PS1_OPTIONS
            options = PS1_OPTIONS
        self.tool = Path(tool).resolve(strict=True)
        self.catalog = Path(catalog).resolve(strict=True)
        self.options = list(options)
        self.timeout = timeout
        self.gameplay_only = gameplay_only
        self.process = None
        self.replies = queue.Queue()
        self.work = None

    def __enter__(self):
        # Never publish into the shared converter directory.
        self.work = tempfile.TemporaryDirectory(dir=sweet_root(self.env), prefix='hot-codegen-worker-')
        root = Path(self.work.name)
        try:
            result = subprocess.run(['dotnet', 'build', HERE/'HotCodegen.csproj', '-m:2', '-nodeReuse:false',
                                     '-p:UseSharedCompilation=false', '--artifacts-path', root,
                                     '-p:ConverterRoot=' + str(self.tool.parent), '--source',
                                     Path.home()/'.nuget/packages', '-v:q'], env=self.env, cwd=HERE,
                                    timeout=self.timeout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if result.returncode:
                raise RuntimeError(result.stdout.decode(errors='replace')[-2500:])
            self.dll = root/'bin/HotCodegen/debug/HotCodegen.dll'
            if self.gameplay_only:
                # Preserve the published runtime resolver's required template pair.
                # Only the four Harness units and their report are consumed after warmup.
                self.templates = root/'gameplay-runtime'
                for name in ('system/console.cpp', 'runtime/native_string.hpp'):
                    target = self.templates/name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(self.tool.parent/'.net.cpp'/name, target)
            self.log = root/'worker.log'
            return self
        except BaseException:
            self.work.cleanup()
            raise

    def _read(self):
        try:
            for line in self.process.stdout:
                self.replies.put(line)
        finally:
            self.replies.put(None)

    def _start(self):
        args = ['dotnet', self.dll, self.tool, '--cpp', '--project', self.project,
                '--feature-catalog', self.catalog, '--platform', 'ps1',
                '--set', 'include-project-defined-preprocessor-symbols=true',
                '--language', 'cpp', '--endianness', 'little']
        if self.gameplay_only:
            args[3:3] = ['--gameplay-runtime', self.templates]
        for option in self.options:
            args += ['--set', option]
        with self.log.open('wb') as log:
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=log, env=self.env, cwd=self.project.parent)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _error(self, message):
        with self.log.open('rb') as log:
            log.seek(max(0, self.log.stat().st_size - 2300))
            return RuntimeError(message + '\n' + log.read().decode(errors='replace'))

    def convert(self, output):
        begin = time.monotonic()
        output = Path(output).absolute()
        if output.parent != self.project.parent or os.path.lexists(output):
            raise ValueError('Expected a fresh directory directly below the project folder')
        if self.process is None:
            self._start()
        try:
            self.process.stdin.write((json.dumps({'output': str(output)}) + '\n').encode())
            self.process.stdin.flush()
            line = self.replies.get(timeout=self.timeout)
        except queue.Empty:
            self.process.kill()
            self.process.wait()
            raise self._error('C# converter timeout') from None
        except BrokenPipeError:
            raise self._error('C# converter closed its input') from None
        if line is None:
            raise self._error('C# converter exited unexpectedly')
        result = json.loads(line)
        if not result['ok']:
            raise self._error(result['error'])
        report = json.loads((output/'cpp-conversion-report.json').read_bytes())
        if report['hasErrors'] or report['emittedTypeCount'] != 2:
            raise self._error('Harness conversion report failed')
        return dict(conversionMs=round(1000 * (time.monotonic()-begin)), report=report,
                    workerMs=result['elapsedMs'])

    def __exit__(self, *exc):
        if self.process is not None:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.reader.join(timeout=5)
            self.process.stdout.close()
        self.work.cleanup()
