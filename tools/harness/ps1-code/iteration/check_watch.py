"""Drive an isolated PS1 watch session with four real C# saves and no editor process."""
import argparse
import threading
import queue
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from gameplay_session import NAMES, check, digest


@contextmanager
def session(command, folder):
    stop = folder/'stop'
    with subprocess.Popen([*command, '--stop-file', stop], stdout=subprocess.PIPE, text=True) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                stop.touch()
                process.wait(timeout=150)


def read_responses(stream, replies):
    try:
        for line in stream:
            replies.put(line)
    finally:
        replies.put(None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile')
    parser.add_argument('--quick', action='store_true')
    parser.add_argument('--raw', action='store_true')
    parser.add_argument('--recovery', action='store_true', help='Reject an invalid save, then replace sources by rename')
    parser.add_argument('--rerun-firmware', type=Path)
    parser.add_argument('--ram-preview', action='store_true')
    parser.add_argument('--cycles', type=int, default=1)
    args = parser.parse_args()
    if args.ram_preview and not args.rerun_firmware:
        parser.error('--ram-preview requires --rerun-firmware')
    check(Path.cwd().name == 'helengine-ps1', 'run inside the PS1 checkout')
    base = Path.cwd().parent/'builds/helengine-ps1'
    sources = base/'code-iteration/game/assets/codebase/Harness'
    if args.profile:
        from build_profile import profile_path
        sources = profile_path(args.profile)
    component, state = [(sources/name).read_bytes() for name in NAMES]
    sequence = []
    check(1 <= args.cycles <= 20, 'expected 1..20 cycles')
    for index in range(args.cycles):
        extra = str(11+index).encode()
        method = component.replace(b'StateValue.Tick * CodeGain + CodeRevision;',
                                   b'StateValue.Tick * CodeGain + CodeRevision + '+extra+b'u;').replace(
                                   b'UPDATES * GAIN + REV"', b'UPDATES * GAIN + REV + '+extra+b'"')
        tick = state.replace(b'Tick++;', b'Tick += '+str(2+index).encode()+b'u;')
        check(method != component and tick != state, 'unexpected fixture')
        sequence.extend([(0,method),(1,tick),(0,component),(1,state)])
    from storage_paths import leased_root
    with tempfile.TemporaryDirectory(dir=leased_root(), prefix='edit-inputs-') as directory:
        folder = Path(directory)
        files = [folder/n for n in NAMES]
        files[0].write_bytes(component)
        files[1].write_bytes(state)
        command = [sys.executable,'-B',Path(__file__).with_name('gameplay_session.py'),'--fast-native',
                   '--fast-codegen','--disc-only','--watch',folder,'--limit',str(len(sequence))]
        if args.profile:
            command.extend(['--profile',args.profile])
        if args.quick:
            command.append('--quick')
        if args.raw:
            command.append('--raw')
        if args.rerun_firmware:
            command.extend(['--rerun-firmware', args.rerun_firmware])
            if args.ram_preview:
                command.append('--ram-preview')
            args.raw = True
        launched = time.perf_counter()
        with session(command, folder) as process:
            replies = queue.Queue()
            threading.Thread(target=read_responses,args=(process.stdout,replies),daemon=True).start()
            def response():
                line = replies.get(timeout=180)
                check(line, 'watch session ended before responding')
                print(line.rstrip(), flush=True)
                return json.loads(line)
            root = Path(response()['session'])
            response()
            first = response()
            if args.rerun_firmware:
                check(first['delivered'] == 0, 'wrong first delivery')
                first = response()
                check(first['result'] == 112, 'unexpected F900 baseline')
            check(first.get('reference') == 'A', 'failed first baseline')
            print('readyMs', round((time.perf_counter()-launched)*1000), flush=True)
            if args.recovery:
                previous = (root/'latest.json').read_bytes()
                files[0].write_bytes(component+b'\n#error interrupted_save\n')
                check(response() == {'event':'rejected','lastVerifiedStep':0}, 'invalid source not rejected')
                check((root/'latest.json').read_bytes() == previous and not (root/'001').exists(),
                      'published a rejected save')
            discs = {first['disc']}
            native = [component,state]
            expected = native.copy()
            samples = []
            for i,(target,data) in enumerate(sequence,1):
                start = time.perf_counter()
                if args.recovery:
                    draft = folder/'replacement'
                    draft.write_bytes(data)
                    draft.replace(files[target])
                else:
                    files[target].write_bytes(data)
                current = response()
                duration = round((time.perf_counter()-start)*1000)
                print('saveToDeliveryMs', duration, flush=True)
                sample = dict(step=i, saveToDeliveryMs=duration)
                if args.rerun_firmware:
                    check(current['delivered'] == i, 'wrong replay order')
                    current = response()
                    sample['saveToRerunMs'] = round((time.perf_counter()-start)*1000)
                    check(current['frame'] == 900 and current['result'] is not None, 'missing F900 HUD')
                expected[target] = data
                proof = json.loads((root/f'{i:03}'/'iteration.json').read_bytes())
                latest = json.loads((root/'latest.json').read_bytes())
                check(latest['step'] == current['step'] == i and latest['sha256'] == current['disc']
                      and proof['source'] == {n:digest(d) for n,d in zip(NAMES, expected)}, 'wrong delivery')
                if args.raw:
                    check(digest((root/latest['rawCue']).with_suffix('.bin').read_bytes()) ==
                          latest['rawSha256'] == proof['rawSha256'], 'wrong raw image')
                reused = args.quick and i % 4 == 0
                check(proof['reusedFromStep'] == (0 if reused else None), 'unexpected reuse')
                objects = [] if reused else sorted('generated-core/'+Path(n).stem+'.o'
                          for n,old,new in zip(NAMES,native,expected) if old != new)
                check(current['recompiled'] == objects, f"expected {objects}, rebuilt {current['recompiled']}")
                if not reused:
                    native = expected.copy()
                discs.add(current['disc'])
                samples.append(sample)
            check(len(discs)==1+3*args.cycles and current['disc']==first['disc'], 'unexpected disc identity')
            check(process.wait(timeout=30)==0, 'watch session failed')
            (root/'watch.json').write_text(json.dumps(samples, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    main()
