"""Check real emitted sources and profile boundaries against the recorded PS1 A/B gains."""
from pathlib import Path
import argparse
import hashlib
import json
from statistics import median
import sys
import tempfile
import time
from client import HotConverter, BASE, HERE, leased_environment, sweet_root
sys.path.insert(0, str(HERE.parent))
from live_codegen import Converter, PS1_OPTIONS, require

PRODUCTS = ('HarnessSceneComponent.cpp', 'HarnessSceneComponent.hpp', 'HarnessState.cpp', 'HarnessState.hpp')
FIELDS = ('assemblyName', 'emittedTypeCount', 'buildFeatures', 'registeredRuntimeRequirements',
          'activeProfiles', 'errorCount', 'unsupportedConstructCount', 'unsupportedMemberCount')


def compare(hot, cold):
    for name in PRODUCTS:
        require((hot/name).read_bytes() == (cold/name).read_bytes(), 'mismatch in ' + name)
    first, second = [json.loads((root/'cpp-conversion-report.json').read_bytes()) for root in (hot, cold)]
    for field in FIELDS:
        require(first[field] == second[field], 'mismatch in ' + field)


def paired_edits(live):
    """Alternate workers on the same new method bodies and check every output."""
    def create(quick):
        return HotConverter(live.project, live.tool, live.catalog, live.env, PS1_OPTIONS, gameplay_only=quick)

    with create(False) as full, create(True) as quick:
        times = {full: [], quick: []}
        for index in range(24):
            body = live.original_state.replace(b'Tick++;', f'Tick += {index + 1}u;'.encode())
            require(body != live.original_state, 'expected method body missing')
            outputs = []
            for worker in ((full, quick) if index % 2 else (quick, full)):
                start = time.perf_counter()
                outputs.append(live.emit(live.original, body, worker))
                times[worker].append(1000 * (time.perf_counter() - start))
            compare(*outputs)
        for worker in (full, quick):
            print('gameplay_only', worker.gameplay_only, 'median of 20 new edits (ms)',
                  round(median(times[worker][4:]), 1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compare-cli', action='store_true', help='also run the independent published converter')
    parser.add_argument('--gameplay-only', action='store_true', help='reduce runtime templates after the first emission')
    parser.add_argument('--retail-dec15', action='store_true', help='use the captured retail-dec15 project and references')
    parser.add_argument('--paired-edits', action='store_true', help='also compare 24 distinct edits in both modes')
    args = parser.parse_args()
    lease = sweet_root()
    reference = json.loads((HERE.parent/'measurements.json').read_bytes())['variants']
    with tempfile.TemporaryDirectory(dir=lease, prefix='hot-codegen-probe-') as temp:
        profile = BASE/'gameplay-profiles/retail-dec15' if args.retail_dec15 else None
        live = Converter(BASE, Path(temp), reference, profile)
        live.env = leased_environment(live.env)
        with HotConverter(live.project, live.tool, live.catalog, live.env, PS1_OPTIONS,
                          gameplay_only=args.gameplay_only) as worker:
            for index, version in enumerate('ABABA'):
                info = reference[version]['source']
                data = bytearray(live.original)
                data[info['byteOffset']] = ord(str(info['codeGain']))
                require(hashlib.sha256(data).hexdigest() == info['sha256']['codebase/Harness/HarnessSceneComponent.cs'],
                        'source hash mismatch')
                start = time.monotonic()
                out = live.emit(data, live.original_state, worker)
                elapsed = 1000*(time.monotonic()-start)
                templates = list((out/'system').rglob('*.*'))
                require((len(templates) > 1) == (index == 0 or not args.gameplay_only), 'unexpected runtime tree')
                recorded = BASE/('link-singleA' if version=='A' else 'link-editB')/'native/generated-core'
                for name in PRODUCTS:
                    require((out/name).read_bytes() == (recorded/name).read_bytes(), name)
                print(version, round(elapsed, 1), flush=True)
            if args.compare_cli:
                compare(out, live.emit(data, live.original_state))
            changed = live.original_state.replace(b'2166136261u', b'2166136263u')
            require(changed != live.original_state, 'expected state constant missing')
            start = time.monotonic()
            new = live.emit(data, changed, worker)
            print('state', round(1000*(time.monotonic()-start), 1), flush=True)
            require((out/'HarnessState.hpp').read_bytes() != (new/'HarnessState.hpp').read_bytes(), 'stale state')
            if args.compare_cli:
                compare(new, live.emit(data, changed))
            try:
                live.emit(data, changed + b'\n#error deliberate_failure\n', worker)
            except RuntimeError as error:
                require('deliberate_failure' in str(error), 'unexpected diagnostic: ' + str(error))
            else:
                raise AssertionError('invalid C# accepted')
            compare(live.emit(data, live.original_state, worker), out)
            mutations = {
                'field': live.original_state.replace(b'class HarnessState {', b'class HarnessState { public int NewValue;'),
                'attribute': live.original_state.replace(b'public sealed class', b'[System.Obsolete] public sealed class'),
                'type': live.original_state.replace(b'class HarnessState', b'class NewHarnessState'),
                'using': b'using System.Threading;\n' + live.original_state,
                'signature': live.original_state.replace(b'Advance(ulong held)', b'Advance(uint held)'),
                'expression': live.original_state.replace(b'2166136261u', b'2166136261u + 0u'),
            }
            for label, mutation in mutations.items():
                try:
                    live.emit(data, mutation, worker)
                except RuntimeError as error:
                    require('Structural edit requires full conversion' in str(error), label + ': ' + str(error))
                else:
                    raise AssertionError('accepted structural change ' + label)
            body = live.original_state.replace(b'Tick++;', b'Tick += 2u;')
            start = time.monotonic()
            altered = live.emit(data, body, worker)
            print('body', round(1000*(time.monotonic()-start), 1), flush=True)
            require((out/'HarnessState.cpp').read_bytes() != (altered/'HarnessState.cpp').read_bytes(), 'stale method body')
            if args.compare_cli:
                compare(altered, live.emit(data, body))
            compare(live.emit(data, live.original_state, worker), out)
            print('structural edits refused, body edit and recovery verified')
            try:
                worker.convert(out)
            except ValueError as error:
                require('fresh directory' in str(error), str(error))
            else:
                raise AssertionError('stale output accepted')
            live.project.write_bytes(live.project.read_bytes() + b'\n')
            try:
                live.emit(data, live.original_state, worker)
            except RuntimeError as error:
                require('Restart required' in str(error), str(error))
            else:
                raise AssertionError('changed project accepted')
            print('error recovery, stale output and project guards passed')
            if args.compare_cli:
                print('standalone comparisons passed')
        if args.paired_edits:
            # The stale-project guard above intentionally modified the isolated project.
            paired = Path(temp)/'paired'
            paired.mkdir()
            paired_edits(Converter(BASE, paired, reference, profile))


if __name__ == '__main__':
    main()
