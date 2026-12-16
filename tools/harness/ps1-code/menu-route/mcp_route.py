"""Exercise a reviewed, cold PS1 Code pair over real EmuCap MCP sessions."""
import argparse
from contextlib import ExitStack, redirect_stdout
from hashlib import sha256
import json
import os
import sys
from pathlib import Path

from pilot import binding, digest, headless, require, BINARY, FIRMWARE, movie
from dense_replay import read_frame, frame_scan
import endpoint
import session
from psx_execution import identity

MCP = '66edebfef221e58b913a41599b39c2c11cddc34eadc303afb0d02fc0ccbcddab'
PINS = ('36f5284-dirty@mednafen-1.32.1','unknown-dirty',BINARY)


def media(root, manifest, version):
    if manifest is None:
        build, site, cue, graph = headless.binding(root,version)
        return cue, dict(build, cueGraph=graph), site
    return binding(root,manifest,version)


def encode(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True, allow_nan=False).encode()


class Transport:
    """Adapt the actual MCP surface to the frame reader. Do not synthesize controller ACKs."""
    def __init__(self, request, pins):
        self.request = request
        self.pins = pins
        status = request('status', {})
        self.who = identity(status, pins=pins)
        self.revision = request('debug', {'operation':'describe'})['capability_revision']
        require(status['capability_revision'] == self.revision, 'capability drift')

    def call(self, method, **args):
        if method in ('psx_dense','set_input'):
            return self.request('debug', dict(operation=method, arguments=args,
                                              known_capability_revision=self.revision))
        if method == 'step':
            step = self.request('step', dict(unit='frames', count=args['frames']))
            require(step['state']=='frozen' and step['unit']=='frames'
                    and step['requested']==step['count']==args['frames'], 'incomplete step')
            return step
        if method == 'get_state':
            return self.request('get_state', {'cpu':'main'})
        require(method == 'status', 'unexpected operation')
        status = self.request('status', {})
        require(status['capability_revision'] == self.revision, 'changed capabilities')
        return status


class CodeSession:
    """One recorded movie and reviewed media pair. Leave the selected target frozen until close."""
    proof = None
    def __init__(self, root, manifest, binary, pins, out, home):
        self.root, self.manifest, self.binary, self.pins = root, manifest, binary, pins
        self.media = {v:media(root, manifest, v) for v in 'AB'}
        self.out, self.home = out, home
        self.stack = ExitStack()
        self.launches = set()
        self.counts = dict(A=0,B=0)
        self.recording = None
        self.guest = None

    def close(self):
        self.stack.close()
        self.guest = None

    def check(self, recording_id, cue, target):
        if self.recording is None or recording_id != self.recording:
            return 'unknown_recording'
        if type(target) is not int or not 1 <= target <= len(self.movie):
            return 'invalid_target'
        if not cue.is_file():
            return 'unreadable_image'
        if cue not in (self.media['A'][0], self.media['B'][0]):
            return 'unreviewed_media'
        version = 'A' if cue == self.media['A'][0] else 'B'
        if cue.is_symlink() or cue.with_suffix('.bin').is_symlink():
            return 'unsafe_member'
        try:
            if session.media_digest('ps1',cue) != self.media[version][1]['cueGraph']:
                return 'media_changed'
        except (OSError, ValueError):
            return 'media_changed'
        return version

    def record(self, rows):
        require(self.recording is None and rows and all(row in ([],['cross']) for row in rows), 'movie')
        self.movie = tuple(tuple(row) for row in rows)
        self.original = self._run('A', len(rows))
        receipt = dict(inputs=self.movie, graph=self.original[0]['identity']['cueGraph'],
                       rowsSha256=sha256(encode(self.original[0]['rows'])).hexdigest())
        path = self.out/'recording.json'
        with path.open('xb') as stream:
            stream.write(encode(receipt))
        self.recording = digest(path)
        return self.original

    def code_rerun(self, recording_id, cue, target):
        decision = self.check(recording_id, cue, target)
        if decision not in ('A','B'):
            raise ValueError(decision)
        require(digest(self.out/'recording.json') == recording_id, 'recording changed')
        return self._run(decision, target)

    def _run(self, version, target):
        cue, build, site = media(self.root, self.manifest, version)
        self.close()
        self.counts[version] += 1
        label = version + str(self.counts[version])
        request = self.stack.enter_context(session.open_cold(self.binary, cue, self.out/label,
            build['cueGraph'], pins=self.pins, home_root=self.home))
        self.guest = g = Transport(request, self.pins)
        launch = g.who['launch']
        require(launch not in self.launches, 'reused launch')
        self.launches.add(launch)
        rows = [read_frame(g, launch, 0)]
        if self.proof:
            self.proof.begin(label,build,rows[0],launch)
        for f in range(1, target+1):
            rows.append(read_frame(g, launch, f, list(self.movie[f-1])))
            if self.proof:
                self.proof.frame(request,rows[-1])
            if f % 150 == 0:
                print(label, f, file=sys.stderr, flush=True)
        last = rows[-1]
        snap = endpoint.capture(request, g.who, last, pins=self.pins)
        if target == len(self.movie):
            game = headless.game_state(snap.regions[2], build, site, menu=self.manifest is not None)
            require(game['hudMatches'], 'unexpected HUD')
            last['game'] = game
            if self.proof:
                self.proof.result(game)
        require(g.call('psx_dense')['image'] == last['image'], 'image drift')
        with (self.out/(label+'.json')).open('xb') as stream:
            stream.write(encode(rows))
        scan = dict(identity=g.who, rows=rows, mode='mcp-dense', timelineStart=None, digestUntil=target)
        return scan, snap


def exercise(controller, rows):
    """Test refusals against a real live frozen generation before the three successful replays."""
    a1 = controller.record(rows)
    rid, end = controller.recording, len(rows)
    a, b = [controller.media[v][0] for v in 'AB']
    failures = []
    for reason, args in [('unknown_recording', ('invalid', b, end)),
                         ('unreadable_image', (rid,controller.root/'absent.cue',end)),
                         ('unreviewed_media', (rid,controller.root/('pair.json' if controller.manifest else 'preflight.json'),end)),
                         ('invalid_target', (rid,b,end+1))]:
        guest = controller.guest
        before = guest.call('psx_dense'), guest.call('get_state')
        try:
            controller.code_rerun(*args)
        except ValueError as exc:
            require(str(exc) == reason, 'unexpected refusal')
        else:
            raise ValueError('accepted invalid request')
        require(guest is controller.guest and before == (guest.call('psx_dense'), guest.call('get_state')),
                'refusal altered guest')
        failures.append(reason)
    a2, b1, b2 = (controller.code_rerun(rid, cue, end) for cue in (a,b,b))
    report = frame_scan.compare(a1[0],a2[0],b1[0],b2[0])
    require(a1[1] == a2[1] and b1[1] == b2[1], 'different snapshots on repeat')
    require(report['first']['state'] and report['first']['image'], 'no effect')
    report.update(recording=rid, refusals=failures, diff=endpoint.diff(a1[1],b1[1]),
                  game=[x[0]['rows'][-1]['game'] for x in (a1,b1)])
    return report


def prepare(args):
    require(os.environ.get('SDL_AUDIODRIVER') == os.environ.get('SDL_VIDEODRIVER') == 'dummy'
            and not os.getenv('DISPLAY') and not os.getenv('WAYLAND_DISPLAY'), 'muted headless only')
    require(digest(args.mcp) == MCP and digest(Path(os.environ['MEDNAFEN_BIN'])) == BINARY,
            'unreviewed PS1 runtime')
    firmware = Path(os.environ['EMUCAP_MEDNAFEN_FIRMWARE'])
    require(all(digest(firmware/f'scph550{i}.bin') == FIRMWARE for i in range(3)), 'firmware')
    lease = Path(os.environ['HELWORKS_SWEET_TEMP'])
    home = lease/'mcp-home'
    require(lease.parent == Path('/mnt/c/sweet-temp') and home.resolve(strict=True) == home
            and home.stat().st_mode & 0o777 == 0o700, 'isolated MCP home required')
    if args.historical:
        manifest = None
        rows = [[] for _ in range(900)]
    else:
        require(digest(args.pair/'pair.json') == args.manifest_sha, 'changed menu manifest')
        manifest = json.loads((args.pair/'pair.json').read_bytes())
        rows = movie(args.frames,args.press,args.hold)
    args.out.mkdir(mode=0o700)
    controller = CodeSession(args.pair, manifest, args.mcp, PINS, args.out, home)
    if args.video:
        from capture import Capture
        require(args.stdio and manifest and rows == movie(3300,[2701,2801],18), 'unexpected video route')
        controller.proof = Capture(controller,args.manifest_sha)
    return controller,rows


def run(args):
    controller,rows = prepare(args)
    with open(os.devnull, 'w') as quiet, redirect_stdout(quiet):
        try:
            if args.stdio:
                from code_server import serve
                return serve(controller, rows, sys.stdin, sys.__stdout__)
            report = exercise(controller,rows)
        finally:
            controller.close()
    report.update(transport='emucap-mcp',binary=BINARY,server=MCP,firmware=FIRMWARE,
                  menu=bool(controller.manifest), manifest=args.manifest_sha or headless.INPUT)
    with (args.out/'summary.json').open('xb') as stream:
        stream.write(encode(report))
    print(json.dumps(dict(first=report['first'], changedBytes=report['diff']['changedBytes'],
                          results=[row['result'] for row in report['game']], qualification=False)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pair', type=Path, required=True)
    parser.add_argument('--mcp', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stdio', action='store_true', help='Serve the approved PS1 pair as local MCP tools')
    parser.add_argument('--video', action='store_true', help='Record completed internal game frames and live checks')
    kind = parser.add_mutually_exclusive_group(required=True)
    kind.add_argument('--historical', action='store_true')
    kind.add_argument('--manifest-sha')
    parser.add_argument('--frames', type=int, default=3300)
    parser.add_argument('--press', type=int, nargs=2, default=[2701,2801])
    parser.add_argument('--hold', type=int, default=18)
    run(parser.parse_args())
