"""Local WSL PS1 smoke test, using the authenticated Mednafen producer socket.
Set HELWORKS_SWEET_TEMP to the verified lease path under /mnt/c/sweet-temp.
This measures a fresh direct launch, without MCP qualification or video capture.
"""
import argparse
from contextlib import nullcontext
from functools import partial
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
from time import monotonic


def authenticate(sock, reader, token, launch):
    """Listener side of emucap_front_auth.h v1, direct boundary."""
    def header(kind):
        return b'ECFA' + bytes((1, kind, 1))

    challenge = header(1) + sock.getsockname()[1].to_bytes(2, 'big') + secrets.token_bytes(16)
    sock.sendall(challenge)
    producer = reader.read(88)
    if len(producer) != 88 or producer[:40] != header(2) + launch.encode():
        raise ValueError('unexpected producer identity')
    transcript = challenge + producer[7:56]

    def proof(direction):
        fields = (b'emucap-producer-front-auth-v1', direction, transcript)
        body = b''.join(len(field).to_bytes(8, 'big') + field for field in fields)
        return hmac.digest(token.encode(), body, 'sha256')

    if not hmac.compare_digest(producer[56:], proof(b'producer')):
        raise ValueError('producer authentication failed')
    sock.sendall(header(3) + proof(b'listener'))
    if not hmac.compare_digest(reader.read(39), header(4) + proof(b'commit')):
        raise ValueError('producer handshake incomplete')
    sock.sendall(header(5))


class Guest:
    def __init__(self, sock, reader):
        self.sock = sock
        self.reader = reader
        self.sequence = 0

    def call(self, method, **params):
        self.sequence += 1
        request = dict(v=1, id=self.sequence, method=method, params=params)
        self.sock.sendall(json.dumps(request, separators=(',', ':')).encode() + b'\n')
        while True:
            line = self.reader.readline(8 << 20)
            if not line.endswith(b'\n'):
                raise RuntimeError('truncated producer response')
            response = json.loads(line)
            if response.get('id') != self.sequence or response.get('ok') is not True:
                raise RuntimeError(str(response)[:500])
            result = response['result']
            if result.get('status') != 'working':
                return result

    def frozen(self, frame):
        status = self.call('status')
        if (status['system'], status['frame'], status['state']) != ('psx', frame, 'frozen'):
            raise ValueError(status)
        return {key: status[key] for key in ('system', 'frame', 'state', 'last_game_input')}

    def ram(self):
        data = bytearray()
        while len(data) < 2**21:
            chunk = self.call('read_memory', memory_type='ram', address=len(data), length=65536)
            raw = bytes.fromhex(chunk['hex'])
            if len(raw) != 65536:
                raise ValueError('short RAM read')
            data.extend(raw)
        return data


def inspect_ram(data, preflight=None):
    hud = sorted({s.decode() for s in re.findall(rb'RESULT [0-9]+|REV [0-9]+  GAIN [0-9]+', data)})
    results = [int(s.split()[1]) for s in hud if s.startswith('RESULT ')]
    info = dict(ram_sha256=hashlib.sha256(data).hexdigest(), hud=hud, tick=None,
                result=results[0] if len(results) == 1 else None)
    if preflight is None:
        return info
    # An exact resident routine and both vtables identify this build's component layout.
    builds = json.loads(Path(preflight).read_text())['builds']
    for build in builds.values():
        if not build['fields']['complete']:
            continue
        image, = (im for im in build['images'] if im['member'] == 'BOOT.EXE')
        routine, = (s for s in image['symbols'] if s['name'] == '_ZN21HarnessSceneComponent11PresentCodeEv')
        objects = {obj['name']: obj for obj in image['objects']}
        component = objects['_ZTV21HarnessSceneComponent']
        state_table = objects['_ZTV12HarnessState']
        def resident(item):
            offset = item['address'] - 0x80000000
            code = data[offset:offset+item['bytes']]
            return len(code) == item['bytes'] and hashlib.sha256(code).hexdigest() == item['sha256']
        if all(map(resident, (routine, component, state_table))):
            layout = build['fields']['layout']
            break
    else:
        return info

    def word(offset):
        return int.from_bytes(data[offset:offset+4], 'little')

    ticks = []
    vptr = component['vptr'].to_bytes(4, 'little')
    for match in re.finditer(re.escape(vptr), data):
        base = match.start()
        if base % 4 or word(base + layout['scenario_offset']) != 6:
            continue
        state = word(base + layout['state_offset']) - 0x80000000
        if (0 <= state <= len(data)-layout['tick_offset']-4 and state % 4 == 0
                and word(state) == state_table['vptr']):
            ticks.append(word(state + layout['tick_offset']))
    if len(ticks) == 1:
        info['tick'] = ticks[0]
    return info


def measure(guest, frames, start, launch, *, preflight=None):
    initial = guest.frozen(0)
    hello = guest.call('hello')
    if hello['launch_id'] != launch:
        raise ValueError('wrong launch identity')
    methods = hello['methods']
    ready = monotonic()
    receipt = guest.call('step', frames=frames)
    if receipt.get('status') != 'completed' or receipt['frame'] != frames:
        raise ValueError(receipt)
    final = guest.frozen(frames)
    stepped = monotonic()
    state = guest.call('get_state')['state']
    memory = inspect_ram(guest.ram(), preflight)
    dense = None
    if 'psx_dense' in methods:
        dense = guest.call('psx_dense')
        ram, = (w for w in dense['windows'] if w['memory_type'] == 'ram')
        if (dense['frame'] != frames or dense['state'] != 'frozen'
                or dense['memory_bytes'] != 4195328 or len(dense['windows']) != 5
                or ram['sha256'] != memory['ram_sha256']):
            raise ValueError('dense state inconsistent with direct read')
    if guest.frozen(frames) != final:
        raise ValueError('guest changed while reading')
    return dict(initial=initial, final=final, state=state, dense=dense, **memory,
                launch_s=ready-start, step_s=stepped-ready, read_s=monotonic()-stepped)


def run(args, home, server, log):
    server.bind(('127.0.0.1', 0))
    server.listen(1)
    server.settimeout(0.2)
    launch = 'launch-' + secrets.token_hex(13)
    token = 'front-direct-' + secrets.token_hex(32)
    env = dict(HOME=home, MEDNAFEN_HOME=home, TMPDIR=home, XDG_RUNTIME_DIR=home,
               SDL_AUDIODRIVER='dummy', SDL_VIDEODRIVER='dummy', LD_LIBRARY_PATH=str(args.runtime),
               EMUCAP_PORT=str(server.getsockname()[1]), EMUCAP_LAUNCH_ID=launch,
               EMUCAP_SESSION_TOKEN=token, EMUCAP_START_FROZEN='1', EMUCAP_CONTENT=str(args.cue))
    cmd = [args.binary, '-sound', '0', '-nothrottle', '1', '-video.driver', 'softfb', '-psx.bios_sanity', '0']
    if args.cache_disc:
        cmd.extend(['-cd.image_memcache','1'])
    for region in ('na', 'eu', 'jp'):
        cmd.extend(['-psx.bios_' + region, args.firmware])
    cmd.extend(['-force_module', 'psx', args.cue])
    start = monotonic()
    proc = subprocess.Popen(cmd, cwd=home, env=env, stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT)
    try:
        signal.alarm(args.timeout)
        while True:
            try:
                sock, _ = server.accept()
                break
            except TimeoutError:
                if proc.poll() is not None:
                    raise RuntimeError(f'Mednafen exited {proc.returncode}')
        with sock, sock.makefile('rb') as reader:
            authenticate(sock, reader, token, launch)
            result = args.measure_fn(Guest(sock, reader), args.frames, start, launch)
    finally:
        closing = monotonic()
        signal.alarm(0)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    result['stop_s'] = monotonic() - closing
    return result


def interrupt(signum, frame):
    if signum == signal.SIGALRM:
        # TimeoutError is also raised by accept() during process polling.
        raise RuntimeError('Mednafen guest timed out')
    raise RuntimeError(f'guest interrupted by signal {signum}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('cue', 'binary', 'firmware', 'runtime'):
        parser.add_argument('--' + key, required=True, type=Path)
    parser.add_argument('--frames', type=int, default=900)
    parser.add_argument('--cache-disc', action='store_true', help='Preload the small local preview CD in RAM')
    parser.add_argument('--timeout', type=int, default=60)
    parser.add_argument('--preflight', type=Path, help='symbol preflight.json for a verified Tick read')
    homes = parser.add_mutually_exclusive_group()
    homes.add_argument('--home', type=Path,
                       help='empty directory inside the lease, created and removed by the caller')
    homes.add_argument('--defer-cleanup', action='store_true',
                        help='leave the isolated home in the lease for disposal by its owner')
    args = parser.parse_args()
    print(json.dumps(execute(**vars(args))))


def execute(*, cue, binary, firmware, runtime, frames=900, timeout=60, measure_fn=measure, cache_disc=False,
            preflight=None, defer_cleanup=False, home=None):
    """Run on the WSL main thread with an isolated home and bounded lifetime."""
    if preflight is not None:
        measure_fn = partial(measure_fn, preflight=preflight)
    args = argparse.Namespace(cue=Path(cue), binary=Path(binary), firmware=Path(firmware), cache_disc=cache_disc,
                              runtime=Path(runtime), frames=frames, timeout=timeout, measure_fn=measure_fn)
    if args.frames <= 0 or args.timeout <= 0:
        raise ValueError('frames and timeout must be positive')
    for path in (args.cue, args.binary, args.firmware, args.runtime):
        if not path.is_absolute() or not path.exists():
            raise ValueError(f'expected an existing absolute path: {path}')
    lease = Path(os.environ['HELWORKS_SWEET_TEMP'])
    if lease.parent != Path('/mnt/c/sweet-temp') or lease.resolve(strict=True) != lease:
        raise ValueError('provide a verified Sweet Storage lease in HELWORKS_SWEET_TEMP')
    started = monotonic()
    supplied_home = home is not None
    if supplied_home:
        home = Path(home)
        if (defer_cleanup or lease not in home.parents or home.resolve(strict=True) != home
                or not home.is_dir() or any(home.iterdir())):
            raise ValueError('home must be an empty directory inside the lease')
        directory = nullcontext(str(home))
    elif defer_cleanup:
        directory = nullcontext(tempfile.mkdtemp(prefix='guest-', dir=lease))
    else:
        directory = tempfile.TemporaryDirectory(prefix='guest-', dir=lease)
    with directory as home, socket.socket() as server:
        with (Path(home) / 'log').open('w+b') as log:
            alarm = signal.signal(signal.SIGALRM, interrupt)
            term = signal.signal(signal.SIGTERM, interrupt)
            setup_s = monotonic() - started
            try:
                result = run(args, home, server, log)
            except Exception:
                log.seek(0)
                print(log.read().decode(errors='replace')[-500:], file=sys.stderr)
                raise
            finally:
                signal.signal(signal.SIGALRM, alarm)
                signal.signal(signal.SIGTERM, term)
        cleanup = monotonic()
    return dict(qualification=False, elapsed_s=monotonic()-started, setup_s=setup_s,
                cleanup_s=monotonic()-cleanup, deferred_cleanup=defer_cleanup or supplied_home, **result)


if __name__ == '__main__':
    main()
