"""Drive an isolated PS1 watch session with four real C# saves and no editor process."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from gameplay_session import NAMES, check, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile')
    args = parser.parse_args()
    check(Path.cwd().name == 'helengine-ps1', 'run inside the PS1 checkout')
    base = Path.cwd().parent/'builds/helengine-ps1'
    sources = base/'code-iteration/game/assets/codebase/Harness'
    if args.profile:
        from build_profile import profile_path
        sources = profile_path(args.profile)
    component, state = [(sources/name).read_bytes() for name in NAMES]
    method = component.replace(b'StateValue.Tick * CodeGain + CodeRevision;',
                               b'StateValue.Tick * CodeGain + CodeRevision + 11u;').replace(
                               b'UPDATES * GAIN + REV"', b'UPDATES * GAIN + REV + 11"')
    tick = state.replace(b'Tick++;', b'Tick += 2u;')
    check(method != component and tick != state, 'unexpected fixture')
    sequence = [(0,method),(1,tick),(0,component),(1,state)]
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
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
            def response():
                line = process.stdout.readline()
                check(line, 'watch session ended before responding')
                print(line.rstrip(), flush=True)
                return json.loads(line)
            root = Path(response()['session'])
            response()
            first = response()
            check(first.get('reference') == 'A', 'failed first baseline')
            discs = {first['disc']}
            for i,(target,data) in enumerate(sequence,1):
                start = time.monotonic()
                files[target].write_bytes(data)
                current = response()
                print('saveToDeliveryMs',round((time.monotonic()-start)*1000),flush=True)
                proof = json.loads((root/f'{i:03}'/'iteration.json').read_bytes())
                check(current['step'] == i and proof['source'][NAMES[target]] == digest(data), 'wrong source')
                check(current['recompiled'] == ['generated-core/'+Path(NAMES[target]).stem+'.o'], 'wrong object')
                discs.add(current['disc'])
            check(len(discs)==4 and current['disc']==first['disc'], 'unexpected disc identity')
            check(process.wait(timeout=30)==0, 'watch session failed')


if __name__ == '__main__':
    main()
