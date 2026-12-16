"""Dense cold PS1 frame scan using MCP Timeline endpoint digests and original PNGs."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from psx_execution import identity, require

WINDOWS = [('cpu', 0x1f800000, 1024), ('cpu', 0x1fc00000, 524288),
           ('ram', 0, 2097152), ('spu', 0, 524288), ('gpu', 0, 1048576)]
SIZE = sum(w[2] for w in WINDOWS)


def combined(reg, mem):
    return sha256(f'registers:{reg}\nmemory:{mem}\n'.encode()).hexdigest()


def register_hash(state):
    require(len(state) == 117 and 'g0.PC' in state and all(type(v) is int for v in state.values()),
            'PSX register set')
    return sha256(json.dumps({'main': state}, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def memory_hash(call, files=None):
    """Use 65 batches, or 9 CPU batches and three adapter-local dump files."""
    h = sha256()
    for name, base, size in WINDOWS:
        h.update(f'{name}:{base}:{size}:'.encode())
        if files is not None and name != 'cpu':
            h.update(files[name])
            continue
        region = sha256()
        for offset in range(0, size, 65536):
            n = min(65536, size-offset)
            req = dict(memory_type=name, address=base+offset, length=n)
            r = call('read_memory_batch', dict(ranges=[req]))
            require(r['state'] == 'frozen' and r['consistency'] == 'frozen_boundary' and
                    r['total_bytes'] == n and len(r['reads']) == 1, 'batch size')
            piece = r['reads'][0]
            require(piece['index'] == 0 and all(piece[k] == v for k,v in req.items()), 'batch range')
            data = bytes.fromhex(piece['hex'])
            require(len(data) == n, 'batch length')
            region.update(data)
        h.update(region.digest())
    return h.hexdigest()


def local_digest(call, debug, scratch, regs):
    """Same five-window digest. Only CPU windows cross the JSON transport."""
    with TemporaryDirectory(dir=scratch, prefix='ps1-code-') as folder:
        dest = Path(folder) / 'frame'
        receipt = debug('dump_memory', {'path': str(dest)})
        require(receipt['regions'] == 3 and dest.resolve(strict=True) == dest, 'dump directory')
        expected = {n:size for n, _, size in WINDOWS if n != 'cpu'}
        meta = json.loads((dest/'regions.json').read_bytes())
        require(len(meta) == 3 and {w['name']:w['size'] for w in meta} == expected
                and all(w['name'] == w['memory_type'] and w['base_address'] == 0 for w in meta), 'regions')
        require(json.loads((dest/'state.json').read_bytes()) == regs, 'dump registers')
        files = {}
        for name, size in expected.items():
            path = dest / (name+'.bin')
            require(path.is_file() and not path.is_symlink() and path.stat().st_size == size, 'dump file')
            files[name] = sha256(path.read_bytes()).digest()
        return memory_hash(call, files)


def endpoint(reply, frame, start, reg):
    relative = frame - start
    require(reply['status'] == 'completed' and reply['state'] == 'frozen'
            and reply['frame'] == reply['recorded_frames'] == relative
            and reply['emulator_frame'] == frame, 'timeline frame')
    if relative:
        require(reply['advanced'] == 1, 'timeline gap')
    else:
        require(reply['checkpoint']['frame'] == 0 and reply['checkpoint']['bytes'] > 0, 'checkpoint')
    d = reply['digest']
    mem = d['memory_sha256']
    require(d['memory_bytes'] == SIZE and len(mem) == 64 and len(bytes.fromhex(mem)) == 32
            and d['registers_sha256'] == reg and d['sha256'] == combined(reg, mem), 'digest')
    return mem


def picture(call, path):
    from PIL import Image
    require(not path.exists(), 'existing screenshot')
    receipt = call('screenshot', {'save_path': str(path)})
    raw = path.read_bytes()
    png = sha256(raw).hexdigest()
    if isinstance(receipt, dict) and 'provenance' in receipt:
        provenance = receipt['provenance']
        require(provenance['sha256'] == png and provenance['byte_len'] == len(raw), 'PNG provenance')
    with Image.open(path) as image:
        require(image.format == 'PNG' and not image.is_animated, 'PNG expected')
        rgb = image.convert('RGB')
        return dict(width=rgb.width, height=rgb.height, rgb=sha256(rgb.tobytes()).hexdigest(), png=png)


def scan(call, *, buttons, out, digest_until=None, on_frame=None, start_at_one=False, scratch=None):
    """One fresh launch at frozen F0. Caller owns stop, timeouts and the raw MCP journal."""
    out = Path(out)
    movie = [list(row) for row in buttons]
    end = len(movie)
    limit = end if digest_until is None else digest_until
    start = int(start_at_one)
    require(end > 0 and out.is_absolute() and type(limit) is int and -1 <= limit <= end
            and (limit == -1 or start <= limit), 'scan parameters')
    initial = call('status', {})
    who = identity(initial)
    launch = initial['launch_start']
    require(launch['controlled'] is True and launch['boundary'] == 'pre_first_instruction'
            and initial['frame'] == 0 and initial['state'] == 'frozen', 'cold start')
    cap = initial['memory_batch_capability']
    require([(w['memory_type'], w['address'], w['length']) for w in cap['windows']] == WINDOWS
            and [t['id'] for t in initial['cpu_targets']] == ['main'], 'digest scope')
    describe = call('debug', {'operation': 'describe'})
    revision = describe['capability_revision']
    require(revision == initial['capability_revision'], 'revision')
    if scratch is not None:
        scratch = Path(scratch).resolve(strict=True)
        require(scratch.is_dir() and 'dump_memory' in describe['operations']
                and not start and limit >= 0, 'scratch mode')
    elif limit >= 0:
        require({'timeline_start', 'timeline_advance', 'timeline_end'} <= set(describe['operations'])
                and initial['contracts']['state'] == 'validated', 'timeline capability')
    out.mkdir(mode=0o700)

    def debug(op, args=None):
        req = dict(operation=op, known_capability_revision=revision)
        if args is not None:
            req['arguments'] = args
        return call('debug', req)

    def status(i):
        s = call('status', {})
        require(identity(s) == who and s['frame'] == i and s['state'] == 'frozen'
                and s['capability_revision'] == revision, 'generation or frame')
        return s

    active = False
    rows = []
    try:
        for i in range(end+1):
            pad = movie[i-1] if i else None
            reply = None
            if i and (scratch is not None or i > limit or i <= start):
                ack = debug('set_input', {'buttons': pad})
                require(ack['status'] == 'ok' and sorted(ack['applied_buttons']) == sorted(pad), 'input')
                step = call('step', {'unit': 'frames', 'count': 1})
                require(step['status'] == 'completed' and step['frame'] == i and step['state'] == 'frozen'
                        and step['unit'] == 'frames' and step['requested'] == step['count'] == 1, 'frame step')
            if scratch is None and i == start <= limit:
                maximum = initial['contracts']['constraints']['execution.timeline-seek.checkpoint_interval_max']
                reply = debug('timeline_start', {'checkpoint_interval': maximum})
                active = True
            elif scratch is None and start < i <= limit:
                reply = debug('timeline_advance', {'frames': 1, 'buttons': pad})
            s = status(i)
            regs = call('get_state', {'cpu': 'main'})['state']
            reg = register_hash(regs)
            mem = endpoint(reply, i, start, reg) if reply else None
            if scratch is not None and i <= limit:
                mem = local_digest(call, debug, scratch, regs)
            if i == 0 and start and limit >= 0:
                mem = memory_hash(call)
            img = picture(call, out / f'f{i:06d}.png') if i else None
            game = on_frame(call, i) if on_frame else None
            require(call('get_state', {'cpu': 'main'})['state'] == regs, 'register drift')
            status(i)
            rows.append(dict(frame=i, buttons=pad, reg=reg, mem=mem, pc=regs['g0.PC'], image=img,
                             lastGameButtons=s.get('last_game_buttons'), game=game))
            if active and i == limit:
                done = debug('timeline_end')
                active = False
                require(done['status'] == 'completed' and done['ended'] is True and done['removed'] is True
                        and done['recorded_frames'] == i-start, 'timeline end')
                status(i)
    finally:
        if active:
            debug('timeline_end')
    return dict(qualification=False, identity=who, rows=rows, digestUntil=limit,
                mode='dump' if scratch is not None else 'timeline' if limit >= 0 else 'pixels',
                timelineStart=start if scratch is None and limit >= 0 else None)


def compare(a1, a2, b1, b2):
    runs = (a1,a2,b1,b2)
    require(len({r['identity']['launch'] for r in runs}) == 4, 'cold launches')
    ids = [r['identity']['cueGraph'] for r in runs]
    require(ids[0] == ids[1] != ids[2] == ids[3], 'build identity')
    end = len(a1['rows'])-1
    limit = a1['digestUntil']
    require(end >= 1 and -1 <= limit <= end and all(len(r['rows']) == end+1 and r['digestUntil'] == limit
            and r['mode'] == a1['mode'] and r['timelineStart'] == a1['timelineStart'] for r in runs), 'coverage')
    first = dict(registers=None, memory=None, state=None, image=None)
    for i, group in enumerate(zip(*(r['rows'] for r in runs))):
        a, aa, b, bb = group
        require(all(r['frame'] == i and (r['mem'] is not None) == (i <= limit)
                    and (r['image'] is not None) == bool(i) and r['buttons'] == a['buttons'] for r in group),
                'frame or input gap')
        def pixels(row):
            if i:
                return tuple(row['image'][key] for key in ('width', 'height', 'rgb'))
        for x, y in ((a,aa), (b,bb)):
            require(pixels(x) == pixels(y) and all(x[k] == y[k] for k in
                    ('reg','mem','pc','lastGameButtons','game')), f'unstable repeat F{i}')
        reg, mem = a['reg'] != b['reg'], a['mem'] != b['mem']
        for name, differs in dict(registers=reg, memory=mem, state=i<=limit and (reg or mem),
                                  image=pixels(a)!=pixels(b)).items():
            if differs and first[name] is None:
                first[name] = i
    return dict(qualification=False, first=first, stateThrough=limit, imageFrom=1, end=end)
