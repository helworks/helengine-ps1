"""Discover a PS1 module from its linked executable bytes before using an exec breakpoint."""
from hashlib import sha256

from psx_execution import address, gain_plan, identity, observe, require


def target(build, w):
    require(build['candidates'] == [w] and {'A': 3, 'B': 5}[build['version']] == w['gain'],
            'ambiguous or foreign witness')
    image, = (im for im in build['images'] if im['member'] == w['member'])
    routine, = (s for s in image['symbols'] if s['name'] == w['symbol'] and s['address'] == w['entry'])
    entry = address(w['entry'])
    end = entry + routine['bytes']
    site = address(w['site'])
    gain_plan(w, entry, site, w['opcode'])
    if w.get('mode') == 'jalr-delay':
        require(w['useSite'] + 4 <= end, 'truncated PresentCode')
    require(entry <= site < end and site+4*len(w['words']) <= end and routine['bytes'] % 4 == 0
            and routine['sha256'] == w['functionSha256'] and w['opcode'] == int(w['words'][0],16),
            'symbol bounds')
    section, = (s for s in image['sections'].values() if s['executable'] is True
                and s['address'] <= entry and end <= s['address']+s['bytes'])
    address(section['address'])
    require(section['address']+section['bytes'] <= 0x80200000, 'section exceeds RAM')
    for other in build['images']:
        if other is not image:
            require(section not in other['sections'].values(), 'indistinguishable executable section')
    return dict(member=image['member'], elf=image['elfSha256'], function=routine['sha256'],
                entry=entry, size=routine['bytes'], site=site, section=section,
                disc=build['media']['helengine_ps1.bin'])


def read(call, binding, frame, pc, length, epoch):
    data = bytearray()
    while len(data) < length:
        n = min(65536, length - len(data))
        req = dict(memory_type='ram', address=pc-0x80000000+len(data), length=n)
        r = call('read_memory_batch', {'ranges':[req]})
        require(r['state'] == 'frozen' and r['consistency'] == 'frozen_boundary'
                and r['total_bytes'] == n and len(r['reads']) == 1, 'batch')
        b = r['boundary']
        require(b['runtime_generation'] == binding['launch'] and
                dict(domain='mednafen.frame', value=frame) in b['clocks'], 'batch binding')
        epoch.add((b['stop_epoch'], b['memory_mapping_epoch']))
        require(len(epoch) == 1 and all(next(iter(epoch))), 'mixed epochs')
        part = r['reads'][0]
        require(part['index'] == 0 and all(part[k] == v for k,v in req.items()), 'batch range')
        chunk = bytes.fromhex(part['hex'])
        require(len(chunk) == n, 'short batch')
        data.extend(chunk)
    return bytes(data)


def check_code(call, binding, frame, spec, w):
    epoch = set()
    code = read(call,binding,frame,spec['entry'],spec['size'],epoch)
    digest = sha256(code).hexdigest()
    section = None
    if digest == spec['function']:
        start = spec['site'] - spec['entry']
        require(code[start:start+4*len(w['words'])] ==
                b''.join(int(x,16).to_bytes(4,'little') for x in w['words']), 'ELF instructions')
        if w.get('mode') == 'jalr-delay':
            for name in ('call','revision','use'):
                pos = w[name+'Site']-spec['entry']
                require(code[pos:pos+4] == w[name+'Opcode'].to_bytes(4,'little'), 'PresentCode instruction')
        s = spec['section']
        data = read(call,binding,frame,s['address'],s['bytes'],epoch)
        section = sha256(data).hexdigest()
        require(data[spec['entry']-s['address']:spec['entry']-s['address']+len(code)] == code,
                'unstable function')
    return dict(frame=frame, function=digest, section=section, epochs=list(next(iter(epoch))),
                resident=section is not None and section == spec['section']['sha256'])


def locate(call, *, build, witness, cue_graph, stop, stride=1, buttons=None):
    """Scan F0..stop inclusively. One additional confirmation frame is required upon a hit."""
    spec = target(build, witness)
    require(type(stop) is int and stop >= 0 and type(stride) is int and 1 <= stride <= 5000,
            'frame bounds')
    movie = buttons if buttons is not None else [[]]*(stop+1)
    require(len(movie) >= stop+1 and all(isinstance(x, (list,tuple)) for x in movie), 'need confirmation input')
    initial = call('status', {})
    binding = identity(initial)
    require(binding['cueGraph'] == cue_graph and initial['launch_start']['controlled'] is True
            and initial['launch_start']['boundary'] == 'pre_first_instruction', 'disc or cold start')
    require(call('list_breakpoints', {})['breakpoints'] == [], 'existing breakpoint')
    revision = call('debug', {'operation':'describe'})['capability_revision']
    rows = []

    def status(frame):
        s = call('status', {})
        n = s['native_control']
        require(identity(s) == binding and s['frame'] == frame and s['state'] == 'frozen'
                and n['valid'] is True and n['parked'] is True and n['context'] == 'frame_boundary'
                and n['completed_frames'] == frame, 'frame boundary')

    def sample(frame):
        status(frame)
        row = check_code(call, binding, frame, spec, witness)
        status(frame)
        rows.append(row)
        return row

    def advance(frame, dest):
        while frame < dest:
            count = 1
            while frame+count < dest and movie[frame+count] == movie[frame]:
                count += 1
            pad = list(movie[frame])
            ack = call('debug', dict(operation='set_input', known_capability_revision=revision,
                                     arguments=dict(buttons=pad)))
            require(ack['status'] == 'ok' and sorted(ack['applied_buttons']) == sorted(pad), 'input')
            r = call('step', dict(count=count, unit='frames'))
            frame += count
            require(r['unit'] == 'frames' and r['count'] == r['requested'] == count
                    and r['frame'] == frame and r['status'] == 'completed' and r['state'] == 'frozen', 'step')
            status(frame)
        return frame

    frame, previous = 0, -1
    result = dict(qualification=False, identity=binding, target=spec, observations=rows, confirmed=False)
    while True:
        if sample(frame)['resident']:
            result.update(interval=[previous+1, frame], firstObserved=frame,
                          firstFrame=frame if stride == 1 or previous <= 0 and frame <= 1 else None)
            advance(frame, frame+1)
            if not sample(frame+1)['resident']:
                return result
            regs = call('get_state', dict(cpu='main'))['state']
            require(call('pause', {})['state'] == 'frozen', 'pause')
            require(sample(frame+1)['resident'] and call('get_state', dict(cpu='main'))['state'] == regs,
                    'pause drift')
            return dict(result, confirmed=True, confirmedFrame=frame+1)
        if frame == stop:
            return result
        previous = frame
        frame = advance(frame, min(stop,frame+stride))


def observe_loaded(call, *, build, witness, discovery, timeout=90):
    """Keep the ELF identity bound to every CPU callback, including return."""
    spec = target(build,witness)
    require(discovery['confirmed'] is True and spec == discovery['target'], 'unconfirmed target')
    s = call('status', {})
    binding = identity(s)
    require(binding == discovery['identity'] and s['frame'] == discovery['confirmedFrame']
            and s['state'] == 'frozen', 'stale discovery')
    evidence = []

    def verify(live, frame, pc):
        require(live == binding, 'changed launch')
        sample = check_code(call, live, frame, spec, witness)
        require(sample['resident'], 'replaced overlay')
        evidence.append(dict(sample,pc=pc))

    verify(binding,s['frame'],None)
    result = observe(call, entry=witness['entry'], site=witness['site'], opcode=witness['opcode'],
                     witness=witness, timeout=timeout, verify_code=verify)
    return dict(result, residency=evidence)
