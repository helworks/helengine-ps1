"""Verify PS1 high RAM and replay in a fresh, isolated Demo Disc session."""
import argparse
import json
import os
from pathlib import Path
import socket
import sys

HARNESS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(HARNESS/'ps1-gpu-trace'), str(HARNESS/'ps1-code/rerun')]
import capture
import checkpoint
from capture import experiment, hardware, require


def banks(call, launch, frame):
    """Sample the last four bytes of each 2 MiB bank at one frozen stop."""
    epoch = None
    data = bytearray()
    for start in range(0, 128, 16):
        ranges = [dict(memory_type='ram', address=((j+1) << 21)-4, length=4)
                  for j in range(start, start+16)]
        reply = call('read_memory_batch', dict(ranges=ranges))
        b = reply['boundary']
        if epoch is None:
            epoch = b['stop_epoch']
        require(b['runtime_generation'] == launch and isinstance(epoch, str)
                and epoch.startswith(f'f{frame}#s') and epoch.split('#s')[1].isdigit()
                and epoch == b['stop_epoch'] == b['memory_mapping_epoch']
                and b['clocks'] == [dict(domain='mednafen.frame', value=frame)], 'RAM stop changed')
        data.extend(experiment.decode_batch(reply, ranges))
    return bytes(data)


def mark(call, version):
    # Never write the original 2 MiB. Each upper bank must retain its own marker.
    values = bytearray()
    for i in range(1, 128):
        value = bytes((0x53, i, version, 255-i))
        r = call('write_memory', dict(memory_type='ram', address=hex(((i+1) << 21)-4),
                                      hex=value.hex()))
        require(r.get('written') == len(value), 'short RAM write')
        values.extend(value)
    return bytes(values)


def exercise(client, hw, output, frame=900, span=24):
    call = lambda name, args=None: experiment.request(client, name, args)
    launch, cue = hw['launch_id'], hw['content_sha256']
    require(hw['requested']['ram_mib'] == {'ram':256}, 'expected 256 MiB')
    require(type(frame) is int and frame > 0 and type(span) is int and span > 0, 'frame range')

    def step(count, target):
        r = call('step', dict(unit='frames', count=count))
        require(r['status'] == 'completed' and r['state'] == 'frozen' and r['frame'] == target
                and r['unit'] == 'frames' and r['count'] == r['requested'] == count, 'step boundary')

    s = call('status')
    require(s['frame'] == 0 and s['launch_start']['controlled'] is True
            and s['launch_start']['boundary'] == 'pre_first_instruction', 'cold start')
    ack = call('debug', dict(operation='set_input', arguments=dict(buttons=[]),
                             known_capability_revision=s['capability_revision']))
    require(ack['status'] == 'ok' and ack['applied_buttons'] == [], 'neutral input')
    step(frame, frame)
    low = banks(call, launch, frame)[:4]
    saved = low + mark(call, 1)
    require(banks(call, launch, frame) == saved, 'RAM marker placement or alias')
    first = capture.vram(client, launch, frame)
    cp = checkpoint.save(call, output/'demo.state', expected_cue=cue, expected_frame=frame)
    later = frame+span
    step(span, later)
    second = capture.vram(client, launch, later)
    require(first != second, 'no VRAM change during replay interval')
    changed = mark(call, 2)
    require(banks(call, launch, later)[4:] == changed, 'RAM mutation')
    checkpoint.restore(call, cp, expected_cue=cue, expected_frame=later)
    # The host frame counter stays monotonic when the guest rewinds.
    require(banks(call, launch, later) == saved, 'RAM restore mismatch')
    require(capture.vram(client, launch, later) == first, 'VRAM restore mismatch')
    step(span, later+span)
    require(capture.vram(client, launch, later+span) == second, 'VRAM replay mismatch')
    return dict(qualification=False, binding=hardware.binding(hw), files=cp['files'],
                hostFrames=[frame,later,later+span], restoredExpansionMarkers=127,
                bytesPerBank=4, vramAtSave=first, vramAtReplay=second)


def run(bundle, cue, output, cd_read=None):
    io = None if cd_read is None else {'cd_read':cd_read}
    cfg = list(hardware.plan('ps1', 100, {'ram':256}, io, 8000).values())[-1]
    guest = (bundle/'window/mednafen').resolve(strict=True)
    meta = json.loads(guest.with_suffix('.emucap-build.json').read_bytes(),
                      object_pairs_hook=hardware.unique)
    require(meta['patchset_sha256'] == capture.WINDOW_PIN
            and meta['binary_sha256'] == experiment.digest(guest), 'expected window build')
    output.mkdir(mode=0o700, exist_ok=False)
    output = output.resolve(strict=True)

    def factory(binary, env, log_dir):
        env = {k:v for k,v in env.items() if not k.startswith('HELWORKS_PS1_GPU_')
               and k not in ('DISPLAY','WAYLAND_DISPLAY','PULSE_SERVER')}
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            env['EMUCAP_PORT'] = str(sock.getsockname()[1])
        env.update(MEDNAFEN_BIN=str(guest), SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy')
        return experiment.Mcp(binary, env, log_dir)

    with experiment.session(bundle/'window/emucap-mcp', cue, output/'session',
                            'ps1', cfg, factory=factory) as (client, hw):
        require(hw['build'] == 'sha256:' + meta['binary_sha256'], 'wrong guest')
        report = exercise(client, hw, output)
    with (output/'result.json').open('x', encoding='utf8') as f:
        json.dump(report, f, sort_keys=True, allow_nan=False)
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ('bundle','cue','output'):
        cli.add_argument(field, type=Path)
    cli.add_argument('--cd-read', type=int)
    a = cli.parse_args()
    os.umask(0o077)
    print(json.dumps(run(a.bundle, a.cue, a.output, a.cd_read), indent=2))
