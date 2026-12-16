"""Authenticated, local Mednafen Code comparison. No MCP or screen capture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent/'execution'), str(HERE.parent/'rerun')]
import local_guest
import frame_scan
import headless
from psx_execution import require

BINARY = '96bb19d699647e2fc8529463a71cb6b5787a578205318044308a9b14f75f357c'
FIRMWARE = '6e47b4ec230ccd742d5f1afbd565a0516e2e13923b68272403a4c4e1d43bde46'
LABELS = ('A1', 'A2', 'B1', 'B2')


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_dense(data, launch, frame):
    b = data['boundary']
    require(data['state'] == 'frozen' and data['frame'] == frame
            and b['runtime_generation'] == launch
            and b['clocks'] == [dict(domain='mednafen.frame', value=frame)]
            and b['stop_epoch'] == b['memory_mapping_epoch']
            and re.fullmatch(fr'f{frame}#s[0-9]+', b['stop_epoch']), 'wrong boundary')
    h = sha256()
    require(data['memory_bytes'] == frame_scan.SIZE and len(data['windows']) == 5, 'scope')
    for window, (name, addr, size) in zip(data['windows'], frame_scan.WINDOWS):
        require((window['memory_type'], window['address'], window['length']) == (name, addr, size)
                and re.fullmatch('[a-f0-9]{64}', window['sha256']), 'bad memory range')
        h.update(f'{name}:{addr}:{size}:'.encode())
        h.update(bytes.fromhex(window['sha256']))
    require(h.hexdigest() == data['memory_sha256'], 'memory digest')
    image = data['image']
    if frame:
        require(image['width'] > 0 and image['height'] > 0
                and re.fullmatch('[a-f0-9]{64}', image['rgb']), 'missing RGB')
    else:
        require(image is None, 'unexpected F0 pixels')


def read_frame(guest, launch, frame, buttons=None):
    """Observe F0 or apply one input row, advance once and read a frozen PSX frame."""
    require(type(frame) is int and frame >= 0, 'invalid frame')
    mask = None
    if frame:
        require(type(buttons) is list and all(type(x) is str and x for x in buttons)
                and len(set(buttons)) == len(buttons), 'one explicit button list required')
        buttons = buttons.copy()
        ack = guest.call('set_input', buttons=buttons)
        mask = ack['applied_mask']
        require(ack['status'] == 'ok' and re.fullmatch('0x[0-9a-f]{4}', mask)
                and bool(int(mask, 16)) == bool(buttons)
                and sorted(ack['applied_buttons']) == sorted(buttons), f'input F{frame}')
        step = guest.call('step', frames=1)
        require(step['status'] == 'completed' and step['frame'] == frame, f'step F{frame}')
    else:
        require(buttons is None, 'F0 precedes the input movie')
    status = guest.call('status')
    require(status['system'] == 'psx' and status['state'] == 'frozen'
            and status['frame'] == frame, f'status F{frame}')
    observed = status['last_game_input']
    last_buttons = status['last_game_buttons']
    require(observed == (mask or '0x0000') and sorted(last_buttons) == sorted(buttons or []),
            f'latch F{frame} requested={buttons} applied={mask} read={observed} {last_buttons}')
    before = guest.call('get_state')['state']
    data = guest.call('psx_dense')
    verify_dense(data, launch, frame)
    require(guest.call('get_state')['state'] == before, f'register drift F{frame}')
    reg = frame_scan.register_hash(before)
    mem = data['memory_sha256']
    return dict(frame=frame, buttons=buttons, appliedMask=mask, lastGameInput=observed,
                lastGameButtons=last_buttons, reg=reg, mem=mem, combined=frame_scan.combined(reg, mem),
                pc=before['g0.PC'], windows=[w['sha256'] for w in data['windows']],
                image=data['image'], game=None, epoch=data['boundary']['stop_epoch'])


def sample(args, label):
    build, target, cue, graph = headless.binding(args.pair, label[0])

    def measure(guest, frames, start, launch):
        require('psx_dense' in guest.call('hello')['methods'], 'native method unavailable')
        rows = []
        for f in range(frames + 1):
            row = read_frame(guest, launch, f, [] if f else None)
            if f == frames:
                ram = guest.ram()
                require(sha256(ram).hexdigest() == row['windows'][2], 'RAM mismatch')
                game = headless.game_state(ram, build, target)
                require(game['hudMatches'] and game['gain'] == (3 if label[0]=='A' else 5), 'HUD')
                after = guest.call('psx_dense')
                verify_dense(after, launch, f)
                require(after['memory_sha256'] == row['mem'] and after['image'] == row['image']
                        and after['boundary']['stop_epoch'] == row['epoch'], 'endpoint drift')
                row['game'] = game
            rows.append(row)
            if f % 150 == 0:
                print(label, f, round(monotonic()-start, 2), flush=True)
        return dict(identity=dict(launch=launch, cueGraph=graph), mode='native', timelineStart=None,
                    digestUntil=frames, rows=rows)

    result = local_guest.execute(cue=cue, binary=args.binary, firmware=args.firmware,
                                 runtime=args.runtime, frames=900, timeout=300, measure_fn=measure)
    require(headless.binding(args.pair, label[0])[3] == graph, 'changed media')
    return result


def save(path, value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    with path.open('xb') as stream:
        stream.write(raw)
    return sha256(raw).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('binary', 'firmware', 'pair', 'runtime', 'out'):
        p.add_argument('--'+name, type=Path, required=True)
    args = p.parse_args()
    require(digest(args.binary) == BINARY and digest(args.firmware) == FIRMWARE, 'unreviewed inputs')
    args.out.mkdir(exist_ok=False)
    runs, receipts = [], {}
    for label in LABELS:
        run = sample(args, label)
        runs.append(run)
        receipts[label] = dict(identity=run['identity'], game=run['rows'][-1]['game'],
                               rowsSha256=save(args.out/(label+'.json'), run),
                               elapsed_s=run['elapsed_s'], inputsConfirmed=900)
    comparison = frame_scan.compare(*runs)
    summary = dict(**comparison, transport='direct-authenticated-local', receipts=receipts,
                   preflight=headless.INPUT, binary=BINARY, firmware=FIRMWARE)
    save(args.out/'summary.json', summary)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
