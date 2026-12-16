"""Recompute PS1 Code MCP evidence from private journals, without launching a guest."""
import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath

from mcp_route import (BINARY, FIRMWARE, MCP, PINS, Transport, encode, endpoint, frame_scan,
                       headless, media, movie, read_frame, require, session)
from dense_replay import verify_dense
import code_server

MENU = '43fa169999ed9b9c171cd9283c6660eccd6af1671af6bfdb2429e120401b2961'
REFUSALS = ['unknown_recording', 'unreadable_image', 'unreviewed_media', 'invalid_target']
WINDOWS = ('scratchpad', 'bios', 'ram', 'spu', 'vram')


class Journal:
    """Consume exactly the calls that the controller would have made."""
    def __init__(self, stream, graph):
        self.stream = stream
        self.graph = graph
        self.owner = self.revision = None
        self.boundary = None
        self.frame = self.count = 0
        self.hash = sha256()

    def __call__(self, method, args):
        raw = next(self.stream, None)
        require(raw, 'truncated journal')
        self.hash.update(raw)
        self.count += 1
        row = json.loads(raw)
        require(row['tool'] == method and row['failed'] is False and
                (args is None or encode(row['args']) == encode(args)), f'wrong call {self.count} ({method})')
        data = row['response']
        if args is None:
            self.disc = row['args']
        if method == 'status':
            owner = session._binding(data, self.graph, PINS)
            if self.owner is None:
                self.owner, self.revision = owner, data['capability_revision']
            native = data['native_control']
            require(owner == self.owner and data['capability_revision'] == self.revision
                    and data['state'] == 'frozen' and native['valid'] is True and native['parked'] is True
                    and native['completed_frames'] == data['frame'] == self.frame, 'wrong frozen stop')
        elif method == 'debug' and args['operation'] == 'psx_dense':
            self.boundary = data['boundary']
        elif method == 'read_memory_batch':
            require(data['boundary'] == self.boundary, 'different snapshot boundary')
        elif method == 'debug' and args['operation'] == 'set_input':
            expected = '0x4000' if args['arguments']['buttons'] == ['cross'] else '0x0000'
            require(data['applied_mask'] == expected, 'wrong controller mask')
        elif method == 'step':
            self.frame += 1
            require(data['advances'] == [dict(count=1, requested=1, status='completed', unit='frames')],
                    'wrong frame advance')
        return data

    def start(self, suffix):
        self('bootstrap', {})
        plan = self('launch_plan', None)
        action = plan['next_action']
        follow = action['then_call']
        args = follow['arguments']
        path = args['content_path']
        approval = args['indirect_media_approval']
        require(action['kind'] == 'review_input' and follow['tool'] == 'launch_plan'
                and self.disc == dict(content_path=path, system='psx')
                and args == dict(content_path=path, system='psx', indirect_media_approval=approval)
                and PurePosixPath(path).parts[-len(suffix):] == suffix
                and approval['adapter'] == 'mednafen'
                and set(approval['members']) == {m['declared_name'] for m in action['review']['members']}
                == {'helengine_ps1.bin','helengine_ps1.sbi'}, 'wrong disc review')
        ready = self('launch_plan', args)
        require(ready['ready_to_launch'] is True and all(ready['preferred_launcher']['args'][key] == value
                for key, value in args.items()), 'wrong launch plan')
        opened = self('launch', dict(args, start_frozen=True, psx_backend='mednafen'))
        status = self('status', {})
        start = status['launch_start']
        require(opened['launched'] is True and opened['launch_id'] == self.owner['launch']
                and opened['source_content'] == path and opened['runtime_content'] == self.owner['content']
                and opened['host_build']['binary_sha256'] == BINARY and opened['pid'] == self.owner['pid']
                and opened['runtime_instance']['content_identity'] == status['runtime_instance']['content_identity']
                and opened['launch_start'] == start and start['controlled'] is True
                and start['boundary'] == 'pre_first_instruction', 'wrong cold launch')
        return Transport(self, PINS)

    def finish(self):
        self('status', {})
        launch = self.owner['launch']
        stop = self('stop', dict(launch_id=launch))
        require(stop['stopped'] is True and stop['launch_id'] == launch and next(self.stream, None) is None,
                'missing stop or additional calls')
        return dict(commands=self.count, sha256=self.hash.hexdigest())


def replay(folder, label, pair, manifest, inputs, stdio=False):
    cue, build, target = media(pair, manifest, label[0])
    with (folder/label/'journal.jsonl').open('rb') as stream:
        journal = Journal(stream, build['cueGraph'])
        guest = journal.start(cue.relative_to(pair).parts)
        launch = guest.who['launch']
        rows = [read_frame(guest, launch, 0)]
        for frame, buttons in enumerate(inputs, 1):
            rows.append(read_frame(guest, launch, frame, buttons))
        last = rows[-1]
        snap = endpoint.capture(journal, guest.who, last, pins=PINS)
        require([sha256(region).hexdigest() for region in snap.regions] == last['windows'], 'final windows')
        game = headless.game_state(snap.regions[2], build, target, menu=manifest is not None)
        require(game['hudMatches'] and game['gain'] == (3 if label[0] == 'A' else 5), 'wrong final object')
        last['game'] = game
        require((folder/(label+'.json')).read_bytes() == encode(rows), 'frame log mismatch')
        dense = guest.call('psx_dense')
        check_dense(dense, launch, last)
        # check_server takes a status after each call. exercise probes before and after each refusal.
        probes = (6 if label == 'A1' else 1) if stdio else (8 if label == 'A1' else 0)
        for _ in range(probes):
            if stdio:
                guest.call('status')
            require(guest.call('psx_dense') == dense and guest.call('get_state')['state'] == snap.registers,
                    'controller probe changed frozen state')
        receipt = journal.finish()
    scan = dict(identity=guest.who, rows=rows, mode='mcp-dense', timelineStart=None, digestUntil=len(inputs))
    return scan, snap, receipt


def check_dense(data, launch, last):
    verify_dense(data, launch, last['frame'])
    require(data['memory_sha256'] == last['mem'] and data['image'] == last['image']
            and data['boundary']['stop_epoch'] == last['epoch'], 'final frame drift')


def verify_stdio(path, runs, recording):
    """Check the outer server replies in check_server order, including four controller errors."""
    replies = [json.loads(line) for line in path.read_bytes().splitlines()]
    require(len(replies) == 15 and all(r['jsonrpc'] == '2.0' and r['id'] == i
            for i, r in enumerate(replies, 1)), 'stdio order')
    init, tools, *calls = [r['result'] for r in replies]
    require(init['serverInfo']['name'] == 'helworks-ps1-code' and tools['tools'] == code_server.TOOLS,
            'wrong stdio server')

    def status(run):
        scan, snap = run
        who = scan['identity']
        return dict(recording_id=recording, frame=snap.frame, state='frozen', generation=who['launch'],
                    cueGraph=who['cueGraph'], memory=snap.mem, image=scan['rows'][-1]['image'],
                    qualification=False, registers=snap.reg)

    def success(expected):
        reply = calls.pop(0)
        require(reply['isError'] is False and reply['structuredContent'] == expected
                and json.loads(reply['content'][0]['text']) == expected, 'stdio result mismatch')

    base = runs[0]
    frozen = status(base)
    discs = calls[0]['structuredContent']['discs']
    require(set(discs) == {'A','B'} and discs['A'] != discs['B'], 'stdio discs')
    success(dict(frozen, discs=discs, game=base[0]['rows'][-1]['game'], recorded_frames=base[1].frame))
    success(frozen)
    for reason in ('unknown_recording','invalid_target','unreadable_image','unreviewed_media'):
        require(calls.pop(0) == dict(isError=True, content=[dict(type='text', text=reason)]),
                'wrong controller refusal')
        success(frozen)
    for run in runs[1:]:
        success(dict(status(run), **code_server.compare(base, run)))


def audit(folder, pair, stdio=None):
    menu = (pair/'pair.json').is_file()
    manifest = None
    if menu:
        raw = (pair/'pair.json').read_bytes()
        require(sha256(raw).hexdigest() == MENU, 'unexpected menu pair')
        manifest = json.loads(raw)
    labels = ('A1','A2','B1','B2')
    if not menu and not stdio and (folder/'B3').is_dir():
        labels = ('A1','A2','B3','B4')  # Initial controller labeled by global launch ordinal.
    require({p.parent.name for p in folder.glob('*/journal.jsonl')} == set(labels), 'unexpected launches')
    raw = (folder/'recording.json').read_bytes()
    inputs = json.loads(raw)['inputs']
    expected = movie(3300, [2701, 2801], 18) if menu else [[] for _ in range(900)]
    require(inputs == expected, 'unexpected movie')
    scans, snaps, journals = [], {}, {}
    for label in labels:
        scan, snap, journals[label] = replay(folder, label, pair, manifest, inputs, stdio is not None)
        require(snaps.setdefault(label[0], snap) == snap, 'unstable snapshot')
        scans.append(scan)
    a, b = scans[0]['rows'], scans[2]['rows']
    require(raw == encode(dict(inputs=inputs, graph=scans[0]['identity']['cueGraph'],
                               rowsSha256=sha256(encode(a)).hexdigest())), 'recording mismatch')
    report = frame_scan.compare(*scans)
    first = report['first']
    require(first['state'] and first['image'], 'missing Code effect')
    games = [rows[-1]['game'] for rows in (a, b)]
    difference = endpoint.diff(snaps['A'], snaps['B'])
    report.update(recording=sha256(raw).hexdigest(), refusals=REFUSALS, diff=difference, game=games,
                  transport='emucap-mcp', binary=BINARY, server=MCP, firmware=FIRMWARE,
                  menu=menu, manifest=MENU if menu else headless.INPUT)
    if stdio:
        verify_stdio(stdio, [(s, snaps[label[0]]) for s, label in zip(scans, labels)], report['recording'])
    else:
        require((folder/'summary.json').read_bytes() == encode(report), 'summary mismatch')
    windows = {name: next((i for i, (x,y) in enumerate(zip(a,b))
                           if x['windows'][k] != y['windows'][k]), None)
               for k, name in enumerate(WINDOWS)}
    return dict(qualification=False, menu=menu, stdio=bool(stdio), journals=journals, end=len(inputs), first=first,
                inputFrames=sum(bool(row) for row in inputs), manifest=report['manifest'],
                changedByWindow={name: row['changedBytes'] for name, row in zip(WINDOWS, difference['regions'])},
                imageSequenceSha256=[sha256(encode([row['image'] for row in rows[1:]])).hexdigest()
                                     for rows in (a, b)],
                firstByWindow=windows, recording=report['recording'], controllerRefusals=REFUSALS,
                changedBytes=difference['changedBytes'], results=[g['result'] for g in games],
                ticks=[g['tick'] for g in games], firstImageRGB=[rows[first['image']]['image']['rgb']
                for rows in (a,b)], finalRGB=[rows[-1]['image']['rgb'] for rows in (a,b)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--pair', type=Path, required=True)
    parser.add_argument('--stdio', type=Path, help='outer check_server JSONL replies in place of summary.json')
    args = parser.parse_args()
    try:
        result = audit(args.folder, args.pair, args.stdio)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        parser.error('invalid or incomplete private evidence (' + type(exc).__name__ + ')')
    print(json.dumps(result, indent=2))
