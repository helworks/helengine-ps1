"""Compare the pinned candidate compiler using an isolated Linux copy of the same sources."""
import argparse
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import tarfile
import time


def files(workspace, generated):
    repo = workspace / 'helengine-ps1'
    yield repo / 'Makefile'
    yield repo / 'toolchain.lock.json'
    for root in (repo/'scripts', repo/'src', repo/'third_party', generated):
        for p in sorted(root.rglob('*')):
            if {'.git','__pycache__'}.intersection(p.parts):
                continue
            if p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):
                raise ValueError(str(p))
            if p.is_file():
                yield p


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--compare-warm', action='store_true',
                        help='Run archived and current scripts on copies of the same warm control')
    args = parser.parse_args()
    work = args.work.resolve(strict=True)
    workspace = Path(__file__).resolve().parents[5]
    if not work.is_relative_to(workspace/'builds/helengine-ps1') or not 1 <= args.jobs <= 4:
        raise ValueError('Dedicated PS1 build directory and 1-4 workers required')
    plan, = (work/'cache/v2').glob('*/b/ps1/Release/release/generated-core/scene-modules/source-plan.json')
    generated = plan.parent.parent
    if Path(json.loads(plan.read_bytes())['generatedCoreRoot']).resolve() != generated:
        raise ValueError('Unexpected source root')
    repo = workspace/'helengine-ps1'
    image = json.loads((repo/'toolchain.lock.json').read_bytes())['image']['reference']
    where = work/'stage-control'
    where.mkdir(exist_ok=True)
    archive = where/'inputs.tar'
    output = where/'results'
    if args.compare_warm:
        import tempfile
        if not archive.is_file() or not (output/'object-symbols.json').is_file():
            raise ValueError('Run the cold control before --compare-warm')
        from storage_paths import leased_root
        run = Path(tempfile.mkdtemp(prefix='compare-', dir=leased_root()))
        print(run, flush=True)
        patch = run/'scripts.tar'
        with tarfile.open(patch, 'x') as tar:
            for name in ('compile-scene-module-candidates.py', 'scene_module_native_kernel.py', 'scene_module_toolchain.py'):
                path = repo/'scripts'/name
                tar.add(path, arcname=path.relative_to(workspace).as_posix(), recursive=False)
    else:
        output.mkdir(exist_ok=True)
        start = time.monotonic()
        with archive.open('xb') as stream, tarfile.open(fileobj=stream,mode='w') as tar:
            for path in files(workspace, generated):
                tar.add(path, arcname=path.relative_to(workspace).as_posix(), recursive=False)
        print('staged', archive.stat().st_size, 'bytes in', round(time.monotonic()-start,3), flush=True)
    inner = "/workspace/" + plan.relative_to(workspace).as_posix()
    command = ['docker','run','--rm','--network=none','--pull=never','--cpus='+str(args.jobs),
               '--memory=4g','--memory-swap=4g','--pids-limit=512','--tmpfs','/workspace:rw,size=512m',
               '--mount',f'type=bind,source={archive},target=/input.tar,readonly',
               '--mount',f'type=bind,source={output},target=/module-candidates',
               '--env','PS1_BUILD_JOBS='+str(args.jobs),image,'sh','-ec',
               'tar -xf /input.tar -C /workspace && exec python3 -B /workspace/helengine-ps1/scripts/compile-scene-module-candidates.py "$@"',
               'compiler','--plan',inner,'--output','/module-candidates','--workspace','/workspace','--path-map',
               workspace.as_posix(),'/workspace']
    def snapshot(folder):
        return {str(p.relative_to(folder)):(p.stat().st_mtime_ns,hashlib.sha256(p.read_bytes()).hexdigest())
                for p in folder.rglob('*.o')}

    for mode in (['archived','current'] if args.compare_warm else ['cold','repeat']):
        call = command.copy()
        folder = output
        if args.compare_warm:
            # The kernel recreates its container-only input links inside /workspace.
            links = {'generated-core', 'src', 'third_party'}
            inputs = output/'native-kernel/inputs'
            folder = shutil.copytree(output, run/mode,
                                     ignore=lambda path, names: links if Path(path) == inputs else set())
            old = snapshot(folder)
            last = hashlib.sha256((folder/'object-symbols.json').read_bytes()).hexdigest()
            native = Path('native-kernel/native-symbols.json')
            before = (folder/native).read_bytes()
            call = [arg.replace(str(output), str(folder)) for arg in call]
            if mode == 'current':
                call[2:2] = ['--mount', f'type=bind,source={patch},target=/scripts.tar,readonly']
                index = call.index('-ec') + 1
                call[index] = call[index].replace('&& exec', '&& tar -xf /scripts.tar -C /workspace && exec')
        begin=time.monotonic()
        subprocess.run(call,check=True)
        report=folder/'object-symbols.json'
        sha=hashlib.sha256(report.read_bytes()).hexdigest()
        elapsed=round(time.monotonic()-begin,3)
        current=snapshot(folder)
        print(mode, elapsed, len(current),sha,flush=True)
        if args.compare_warm and (folder/native).read_bytes()!=before:
            raise ValueError('Changed native imports')
        if mode!='cold' and (sha!=last or current!=old):
            raise ValueError('Non-identical warm candidate set')
        last,old=sha,current


if __name__ == '__main__':
    main()
