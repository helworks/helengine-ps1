"""PS1 Code diagnostic for a dedicated, already frozen Mednafen generation."""
import time
from contextlib import ExitStack

BACKEND = '2b24d3c@mednafen-1.32.1'
SERVER = 'd1d301c-dirty'
REGS = ('zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 '
        's0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp s8 ra').split()
MASK = 0xffffffff


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def address(pc):
    require(type(pc) is int and 0x80000000 <= pc <= 0x801ffffc and not pc % 4, 'PSX KSEG0 RAM PC')
    return pc


def identity(s, *, pins=None):
    backend, server, guest = pins if pins is not None else (
        BACKEND, SERVER, 'acae9d1a0b7392c3a8b7f5cd18ed0d45e84d0be81908b1490c433208bf8e5107')
    r = s['runtime_instance']
    b = s['continuity']['runtime_binding']
    emulator = s['emulator_identity']
    require(r['adapter'] == emulator['adapter'] == 'mednafen' and s['system'] == 'psx' and s['connected'] is True
            and emulator['launch_id'] == r['launch_id'] and emulator['content'] == r['content']
            and emulator['host_build']['binary_sha256'] == guest
            and s['emulator_build'] == backend and s['server_build'] == server
            and s['identity_guard']['protected'] is True and r['start_frozen'] is True
            and r['process_state'] == 'alive' and b['state'] == 'bound' and r['launch_id']
            and r['launch_id'] == b['current_launch_id'] == b['live_launch_id'], 'PSX binding')
    require(r['content_identity']['scope'] == 'cue_graph' and r['content_identity']['algorithm'] == 'sha256'
            and len(bytes.fromhex(r['content_identity']['digest'])) == 32, 'cue identity')
    return dict(launch=r['launch_id'], pid=r['emulator_pid'], content=r['content'],
                cueGraph=r['content_identity']['digest'])


def word(call, pc, *, launch=None, frame=None):
    # KSEG0 isn't one of the two CPU windows declared for batch reads.
    req = dict(memory_type='ram', address=address(pc) - 0x80000000, length=4)
    reply = call('read_memory_batch', {'ranges': [req]})
    require(reply['state'] == 'frozen' and reply['consistency'] == 'frozen_boundary'
            and reply['total_bytes'] == 4 and len(reply['reads']) == 1, 'batch')
    if launch is not None:
        boundary = reply['boundary']
        require(boundary['runtime_generation'] == launch
                and dict(domain='mednafen.frame', value=frame) in boundary['clocks']
                and boundary['stop_epoch'] and boundary['memory_mapping_epoch'], 'batch binding')
    result = reply['reads'][0]
    require(result['index'] == 0 and all(result[k] == v for k, v in req.items()), 'range')
    raw = bytes.fromhex(result['hex'])
    require(len(raw) == 4, 'word length')
    cpu = call('read_memory', dict(memory_type='cpu', address=pc, length=4))
    require(bytes.fromhex(cpu['hex']) == raw, 'CPU/RAM mismatch')
    return int.from_bytes(raw, 'little')


def effect(opcode, regs):
    """Only deterministic, non-trapping integer operations used in simple gain arithmetic."""
    require(type(opcode) is int and 0 <= opcode <= MASK, 'opcode')
    op = opcode >> 26
    rs, rt, rd, sa = ((opcode >> k) & 31 for k in (21, 16, 11, 6))
    func = opcode & 63

    def value(n):
        x = regs['g0.' + REGS[n]] if n else 0
        require(type(x) is int and 0 <= x <= MASK, 'operand')
        return x

    if op == 0 and func == 0 and rs == 0:
        name, result = 'sll', value(rt) << sa
    elif op == 0 and func in (33, 35) and sa == 0:
        name = 'addu' if func == 33 else 'subu'
        result = value(rs) + (value(rt) if func == 33 else -value(rt))
    elif op in (9, 13):
        rd = rt
        imm = opcode & 65535
        name = 'addiu' if op == 9 else 'ori'
        result = value(rs) + ((imm ^ 32768) - 32768) if op == 9 else value(rs) | imm
    else:
        raise ValueError(f'unhandled instruction {opcode:#010x}')
    require(rd != 0, 'discarded result')
    key = 'g0.' + REGS[rd]
    return dict(mnemonic=name, target=key, previous=value(rd), expected=result & MASK)


def gain_plan(w, entry, site, opcode):
    """Validate either the known PresentCode delay slot or a straight-line gain."""
    words = [int(v, 16) for v in w['words']]
    if w.get('mode') == 'jalr-delay':
        require(w['gain'] in (3,5) and w['shift'] == {3:1,5:2}[w['gain']]
                and w['entry'] == entry and w['site'] == site == entry+0x3c
                and w['opcode'] == opcode == 0x00029000 + (w['shift'] << 6)
                and words == [opcode, 0x02429021] and w['addSite'] == entry+0x40
                and w['tickRegister'] == 'g0.v0' and w['shiftRegister'] == w['resultRegister'] == 'g0.s2'
                and w['callSite'] == entry+0x190 and w['callOpcode'] == 0x0280f809
                and w['revisionSite'] == entry+0x194 and w['revisionOpcode'] == 0x26520001
                and w['resultPc'] == entry+0x198 and w['useSite'] == entry+0x1a8
                and w['useOpcode'] == 0x02402825, 'PresentCode layout')
        address(w['callTarget'])
        return words
    require(3 <= len(words) <= 18 and w['entry'] == entry and w['site'] == site
            and words[0] == w['opcode'] == opcode and w['gain'] in (3, 5)
            and w['resultPc'] == site + 4*len(words) == w['revisionSite']+4, 'gain plan')
    require(all(0 <= x <= MASK and x >> 26 not in (1, 2, 3, 4, 5, 6, 7, 16, 17, 18, 19)
                and not (x >> 26 == 0 and x & 63 in (8, 9, 12, 13)) for x in words), 'control transfer')
    shift = (opcode >> 6) & 31
    require(opcode >> 21 == 0 and opcode & 63 == 0 and shift == w['shift']
            and (1 << shift)+1 == w['gain'] and w['tickRegister'] == 'g0.'+REGS[(opcode >> 16) & 31]
            and w['shiftRegister'] == 'g0.'+REGS[(opcode >> 11) & 31], 'gain shift')
    add = w['addSite'] - site
    require(0 < add < 4*(len(words)-1) and add % 4 == 0 and words[add//4] >> 26 == 0
            and words[add//4] & 0x7ff == 33 and words[-1] >> 26 == 9 and words[-1] & 65535 == 1
            and w['resultRegister'] == 'g0.'+REGS[(words[-1] >> 16) & 31], 'gain addition')
    return words


def observe(call, *, entry, site, opcode, return_pc=None, timeout=90, witness=None, verify_code=None):
    """Stop on entry, instruction, single step and caller continuation. No media launch or input."""
    address(entry)
    address(site)
    words = gain_plan(witness, entry, site, opcode) if witness is not None else [opcode]
    require(timeout > 0, 'timeout')
    first = call('status', {})
    binding = identity(first)
    require(first['state'] == 'frozen' and 'cpu_callback_park' in first['memory_batch_capability']['halt_kinds']
            and any(t['id'] == 'main' for t in first['cpu_targets'])
            and {'set_breakpoint', 'clear_breakpoint', 'list_breakpoints', 'get_state', 'read_memory_batch', 'read_memory',
                 'poll_events', 'pause', 'step', 'resume'} <= set(first['methods']), 'PSX capabilities')
    require(call('list_breakpoints', {})['breakpoints'] == [], 'existing breakpoint')
    deadline = time.monotonic() + timeout
    last_frame = first['frame']

    def status(callback=False):
        nonlocal last_frame
        s = call('status', {})
        require(identity(s) == binding and s['frame'] >= last_frame, 'generation or time')
        last_frame = s['frame']
        if callback:
            n = s['native_control']
            require(n['context'] == 'cpu_callback' and n['valid'] is True and n['parked'] is True
                    and n['completed_frames'] == last_frame, 'native park')
        return s['state']

    def events():
        reply = call('poll_events', {})
        require(reply['dropped'] == 0, 'lost events')
        return reply['events']

    def snap(pc, event=None):
        require(status(True) == 'frozen', 'not frozen')
        frame = last_frame
        regs = call('get_state', {'cpu': 'main'})['state']
        require(regs['g0.PC'] == pc, 'wrong PC')
        if event:
            observed = event['registers']
            require({'PC', 'NPC', 'ra', 'sp', 'a0', 'INBD'} <= observed.keys()
                    and all(regs['g0.'+k] == v for k, v in observed.items()), 'event registers')
        code = word(call, pc, launch=binding['launch'], frame=frame)
        if verify_code is not None:
            verify_code(binding, frame, pc)
        require(call('get_state', {'cpu': 'main'})['state'] == regs and status(True) == 'frozen'
                and last_frame == frame, 'snapshot drift')
        return dict(pc=pc, frame=frame, opcode=code, regs=regs, event=event)

    def clear(bp):
        require(call('clear_breakpoint', {'id': bp})['cleared'] == 1, 'breakpoint cleanup')

    def hit(pc, *guards):
        require(status() == 'frozen' and events() == [], 'unexpected event')
        with ExitStack() as stack:
            ids = {}
            for target in dict.fromkeys((pc, *guards)):
                armed = call('set_breakpoint', dict(kind='exec', memory_type='cpu',
                             start=hex(target), end=hex(target), pause_on_hit=True))
                stack.callback(clear, armed['id'])
                require(armed['set'] is True and armed['id'] not in ids.values(), 'arm')
                ids[target] = armed['id']
            try:
                require(call('resume', {})['state'] == 'running', 'resume')
                event = None
                while time.monotonic() < deadline:
                    batch = events()
                    if batch:
                        require(len(batch) == 1 and event is None, 'ambiguous event')
                        event = batch[0]
                        require(event['pc'] == pc and event['breakpoint_id'] == ids[pc], 'unexpected path')
                    if status() == 'frozen' and event:
                        break
                    time.sleep(.01)
                else:
                    raise TimeoutError(f'PSX breakpoint {pc:#x}')
            except BaseException:
                if status() == 'running':
                    call('pause', {})
                raise
        return snap(pc, event)

    def single(expected_pc):
        receipt = call('step', {'count': 1, 'unit': 'instructions', 'cpu': 'main'})
        require(receipt['status'] == 'completed' and receipt['state'] == 'frozen'
                and receipt['unit'] == 'instructions' and type(receipt['count']) is int
                and type(receipt['requested']) is int and receipt['count'] == receipt['requested'] == 1
                and receipt['advances'] == [dict(count=1, requested=1, status='completed', unit='instructions')],
                'instruction step')
        sample = snap(expected_pc)
        require(sample['frame'] == receipt['frame'], 'instruction frame')
        return receipt, sample

    entered = hit(entry)
    ra = address(entered['regs']['g0.ra'])
    require(ra not in (entry, site) and (return_pc is None or ra == return_pc), 'caller')
    at = entered if entry == site else hit(site, entry, ra)
    before = at['regs']
    require(at['opcode'] == opcode and before['g0.INBD'] == 0 and before['g0.NPC'] == site+4,
            'opcode or branch delay')
    result = effect(opcode, before)
    steps = []
    current = at
    for i, insn in enumerate(words):
        require(current['opcode'] == insn and current['pc'] == site+i*4, 'ELF mismatch')
        arithmetic = (not i or current['pc'] in (witness['addSite'], witness['revisionSite']))
        predicted = effect(insn, current['regs']) if arithmetic else None
        receipt, current = single(site+(i+1)*4)
        require(current['regs']['g0.NPC'] == current['pc']+4
                and current['regs']['g0.INBD'] == 0, 'instruction path')
        if predicted:
            require(current['regs'][predicted['target']] == predicted['expected'], 'instruction result')
        steps.append(dict(receipt=receipt, after=current, effect=predicted))
    require(word(call, site, launch=binding['launch'], frame=last_frame) == opcode,
            'instruction changed')
    step, after = steps[0]['receipt'], steps[0]['after']
    trace = None
    if witness is not None:
        tick, gain = before[witness['tickRegister']], witness['gain']
        subtotal = steps[(witness['addSite']-site)//4]['effect']['expected']
        require(subtotal == (tick * gain) & MASK, 'gain product')
        trace = dict(tick=tick, gain=gain, steps=steps)
        if witness.get('mode') == 'jalr-delay':
            w = witness
            sp = before['g0.sp']
            guards = (entry, site, ra)
            def sequential(sample):
                regs = sample['regs']
                require(regs['g0.INBD'] == 0 and regs['g0.NPC'] == sample['pc']+4
                        and regs['g0.sp'] == sp, 'PresentCode path')
                return regs
            callpoint = hit(w['callSite'], *guards)
            caller = sequential(callpoint)
            require(callpoint['opcode'] == w['callOpcode'] and caller['g0.s2'] == subtotal
                    and caller['g0.s4'] == w['callTarget'], 'jalr target or product')
            jalr_step, slot = single(w['revisionSite'])
            delayed = slot['regs']
            require(slot['opcode'] == w['revisionOpcode'] and delayed['g0.INBD'] != 0
                    and delayed['g0.NPC'] == w['callTarget'] and delayed['g0.ra'] == w['resultPc']
                    and delayed['g0.sp'] == sp and delayed['g0.s2'] == subtotal, 'jalr delay slot')
            increment = effect(slot['opcode'], delayed)
            add_step, callee = single(w['callTarget'])
            arrival = sequential(callee)
            measured = arrival['g0.s2']
            require(arrival['g0.ra'] == w['resultPc'] and measured == increment['expected'],
                    'delay slot result')
            resumed = hit(w['resultPc'], *guards)
            saved = sequential(resumed)
            require(saved['g0.s2'] == measured and saved['g0.ra'] == w['resultPc'], 'callee return')
            use = hit(w['useSite'], *guards)
            require(use['opcode'] == w['useOpcode'] and sequential(use)['g0.s2'] == measured, 'result use')
            use_step, current = single(w['useSite']+4)
            require(sequential(current)['g0.a1'] == measured, 'result argument')
            steps.extend([dict(receipt=jalr_step,after=slot,effect=None),
                          dict(receipt=add_step,after=callee,effect=increment),
                          dict(receipt=use_step,after=current,effect=dict(mnemonic='or',target='g0.a1',expected=measured))])
            trace.update(call=callpoint, slot=slot, callee=callee, revisionReturn=resumed, use=use, used=current)
        else:
            measured = current['regs'][witness['resultRegister']]
        require(measured == (subtotal + 1) & MASK, 'gain result')
        trace['result'] = measured
    back = current if ra == current['pc'] else hit(ra, entry)
    require(back['regs']['g0.sp'] == entered['regs']['g0.sp'] and events() == []
            and call('list_breakpoints', {})['breakpoints'] == [], 'stack or cleanup')
    return dict(qualification=False, identity=binding, entry=entered, site=at, effect=result, step=step,
                changed=result['previous'] != result['expected'], after=after, returned=back, gainTrace=trace,
                cpuAliasChecked=True)
