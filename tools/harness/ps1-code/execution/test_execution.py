import copy
import unittest

import psx_execution as p

ENTRY, SITE, RETURN = 0x80040100, 0x80040140, 0x800401b0
SLL = (4 << 16) | (2 << 11) | (1 << 6)


def fixture():
    """Synthetic frozen generation matching the pinned PSX adapter schema."""
    launch = dict(adapter="mednafen", launch_id="fixture", content="demo.cue")
    emu = dict(launch, host_build=dict(binary_sha256="acae9d1a0b7392c3a8b7f5cd18ed0d45e84d0be81908b1490c433208bf8e5107"))
    runtime = dict(launch, start_frozen=True, process_state="alive", emulator_pid=1234,
                   content_identity=dict(scope="cue_graph", algorithm="sha256", digest="ab"*32))
    binding = dict(current_launch_id="fixture", live_launch_id="fixture", state="bound")
    status = dict(runtime_instance=runtime, emulator_identity=emu, state="frozen", frame=42,
                  native_control=dict(context="cpu_callback", completed_frames=42, valid=True, parked=True),
                  launch_start=dict(controlled=True, boundary="pre_first_instruction"),
                  capability_revision="test", memory_batch_capability=dict(halt_kinds=["cpu_callback_park"]),
                  cpu_targets=[dict(id="main")],
                  methods="set_breakpoint clear_breakpoint list_breakpoints get_state read_memory_batch read_memory poll_events pause step resume".split(),
                  continuity=dict(runtime_binding=binding), connected=True, system="psx",
                  emulator_build=p.BACKEND, server_build=p.SERVER, identity_guard=dict(protected=True))
    regs = {"g0."+name: 0 for name in p.REGS}
    regs.update({"g0.PC": ENTRY, "g0.NPC": ENTRY+4, "g0.INBD": 0, "g0.sp": 0x801fff00})
    return status, dict(pc=ENTRY, registers={k[3:]: v for k, v in regs.items()}), regs


class Fake:
    def __init__(self):
        self.s, _, self.regs = fixture()
        self.regs.update({'g0.ra': RETURN, 'g0.a0': 72, 'g0.v0': 99})
        self.next_id = 0
        self.active = {}
        self.pending = []
        self.route = [ENTRY, SITE, RETURN]
        self.mutate = lambda name, payload: None
        self.steps = 0
        self.code = {SITE: SLL}
        self.values = [144]

    def at(self, pc):
        self.regs.update({'g0.PC': pc, 'g0.NPC': pc+4, 'g0.INBD': 0})

    def __call__(self, name, args):
        payload = copy.deepcopy(self.reply(name, args))
        self.mutate(name, payload)
        return payload

    def reply(self, name, args):
        if name == 'status':
            return self.s
        if name == 'list_breakpoints':
            return dict(breakpoints=list(self.active))
        if name == 'get_state':
            return dict(state=self.regs)
        if name == 'set_breakpoint':
            self.next_id += 1
            self.active[self.next_id] = int(args['start'], 16)
            return dict(id=self.next_id, set=True)
        if name == 'clear_breakpoint':
            del self.active[args['id']]
            return dict(cleared=1)
        if name == 'resume':
            dest = self.route.pop(0)
            self.at(dest)
            bp, = [key for key, value in self.active.items() if value == dest]
            self.pending.append(dict(id=bp, breakpoint_id=bp, pc=dest,
                                     registers={k[3:]: v for k,v in self.regs.items() if k.startswith('g0.')}))
            return dict(state='running')
        if name == 'poll_events':
            events, self.pending = self.pending, []
            return dict(events=events, dropped=0)
        if name == 'read_memory_batch':
            reads = []
            for i, r in enumerate(args['ranges']):
                if r['memory_type'] != 'ram' or not 0 <= r['address'] <= 0x1ffffc:
                    raise AssertionError('outside advertised batch windows')
                code = self.code.get(r['address'] | 0x80000000, 0)
                reads.append(dict(r, index=i, hex=code.to_bytes(4, 'little').hex()))
            bound = dict(runtime_generation=self.s['runtime_instance']['launch_id'],
                         clocks=[dict(domain='mednafen.frame',value=self.s['frame'])],
                         stop_epoch='stop', memory_mapping_epoch='map')
            return dict(reads=reads, total_bytes=4, state='frozen', consistency='frozen_boundary', boundary=bound)
        if name == 'read_memory':
            if args['memory_type'] != 'cpu' or not 0x80000000 <= args['address'] <= 0x801ffffc:
                raise AssertionError('direct CPU address')
            return dict(hex=self.code.get(args['address'],0).to_bytes(4,'little').hex())
        if name == 'step':
            if self.active or args != dict(count=1, unit='instructions', cpu='main'):
                raise AssertionError(args)
            self.at(SITE + 4*(self.steps+1))
            self.regs['g0.v0'] = self.values[self.steps]
            self.steps += 1
            return dict(unit='instructions', count=1, requested=1, frame=self.s['frame'],
                        advances=[dict(count=1, requested=1, status='completed', unit='instructions')],
                        status='completed', state='frozen')
        raise AssertionError(name)


class Tests(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()

    def check(self):
        return p.observe(self.fake, entry=ENTRY, site=SITE, opcode=SLL, return_pc=RETURN)

    def test_fixture_binding(self):
        status, event, regs = fixture()
        self.assertEqual(p.identity(status)['pid'], status['runtime_instance']['emulator_pid'])
        self.assertEqual(event['pc'], ENTRY)
        self.assertEqual(event['pc'], regs['g0.PC'])
        for k,v in event['registers'].items():
            self.assertEqual(regs['g0.'+k], v)

    def test_path(self):
        result = self.check()
        self.assertTrue(result['changed'])
        self.assertFalse(result['qualification'])
        self.assertEqual(result['effect']['expected'], 144)
        self.assertEqual(result['returned']['pc'], RETURN)
        self.assertEqual(self.fake.steps, 1)
        self.assertEqual(self.fake.active, {})

    def test_early_return(self):
        self.fake.route[1] = RETURN
        with self.assertRaisesRegex(ValueError, 'unexpected path'):
            self.check()
        self.assertFalse(self.fake.active)
        self.assertEqual(self.fake.steps, 0)

    def test_switch(self):
        def changed(name, reply):
            if name == 'status' and self.fake.next_id:
                reply['runtime_instance']['emulator_pid'] += 1
        self.fake.mutate = changed
        with self.assertRaisesRegex(ValueError, 'generation'):
            self.check()

    def test_mutations(self):
        cases = [
            ('poll_events', lambda y: y.update(dropped=1)),
            ('poll_events', lambda y: y['events'] and y['events'][0]['registers'].update(PC=0)),
            ('read_memory_batch', lambda y: y['reads'][0].update(address=SITE)),
            ('read_memory_batch', lambda y: y['boundary'].update(runtime_generation='old')),
            ('step', lambda y: y.update(unit='frames')),
            ('step', lambda y: y.update(count=0)),
            ('step', lambda y: y.update(advances=[])),
            ('step', lambda y: self.fake.regs.update({'g0.v0': 1})),
            ('step', lambda y: self.fake.regs.update({'g0.NPC': 0})),
        ]
        for operation, mutate in cases:
            self.fake = Fake()
            self.fake.mutate = lambda name, reply: name == operation and mutate(reply)
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                self.check()
            self.assertFalse(self.fake.active)

    def test_virtual_alias(self):
        self.assertEqual(p.word(self.fake, SITE), SLL)
        operations = []
        def read(name, args):
            operations.append((name,args))
            return self.fake(name,args)
        p.word(read, 0x800d82e4)
        self.assertEqual(operations, [
            ('read_memory_batch',dict(ranges=[dict(memory_type='ram', address=0xd82e4, length=4)])),
            ('read_memory',dict(memory_type='cpu', address=0x800d82e4, length=4))])
        self.fake.mutate = lambda name, reply: name == 'read_memory' and reply.update(hex='ffffffff')
        with self.assertRaisesRegex(ValueError,'CPU/RAM'):
            p.word(self.fake, SITE)
        with self.assertRaisesRegex(ValueError,'KSEG0'):
            p.word(self.fake,0x80200000)

    def test_ops(self):
        regs = self.fake.regs
        for instruction, expected in [(0x2482ffff, 71), (0x34820001, 73), (0x00841021, 144),
                                      (0x00841023, 0), (SLL + 64, 288)]:
            self.assertEqual(p.effect(instruction, regs)['expected'], expected)
        for instruction in (0, 0x03e00008, 0x10000001):
            with self.assertRaises(ValueError):
                p.effect(instruction, regs)

    def test_gain(self):
        for gain, shift, expected in [(3, 1, 217), (5, 2, 361)]:
            words = [SLL + 64*(shift-1), 0x00441021, 0x24420001]
            witness = dict(entry=ENTRY, site=SITE, opcode=words[0], shift=shift, gain=gain,
                           tickRegister='g0.a0', shiftRegister='g0.v0', addSite=SITE+4,
                           revisionSite=SITE+8, resultPc=SITE+12, resultRegister='g0.v0',
                           words=[f'{v:08x}' for v in words])
            self.fake = Fake()
            self.fake.code = {SITE+4*i: v for i, v in enumerate(words)}
            self.fake.values = [72 << shift, expected-1, expected]
            result = p.observe(self.fake, entry=ENTRY, site=SITE, opcode=words[0], witness=witness)
            self.assertEqual(result['gainTrace']['result'], expected)
            self.assertEqual(self.fake.steps, 3)
            self.assertEqual(result['gainTrace']['tick'], 72)
            self.assertEqual(result['after']['pc'], SITE+4)
            with self.assertRaisesRegex(ValueError, 'control transfer'):
                p.gain_plan(dict(witness, words=[witness['words'][0], '03e00008', '24420001']),
                            ENTRY, SITE, words[0])
