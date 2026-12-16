"""In-memory endpoint receipts, with independent digest construction."""
from dataclasses import replace
from hashlib import sha256
import json
import unittest

import endpoint as ep


class Session:
    def __init__(self):
        self.who = dict(launch='fixture', pid=42, content='demo.cue', cueGraph='ab'*32)
        self.regs = {'g0.PC': 0x8004b71c, **{f'r{i}': i for i in range(116)}}
        self.windows = ep.frame_scan.WINDOWS
        self.memory = [bytearray(size) for _, _, size in self.windows]
        self.calls = []
        self.mutate = lambda method, reply: None

    def row(self):
        h = sha256()
        for (name, base, size), buf in zip(self.windows, self.memory):
            h.update(f'{name}:{base}:{size}:'.encode() + sha256(buf).digest())
        return dict(frame=1100, pc=self.regs['g0.PC'], mem=h.hexdigest(),
                    reg=ep.frame_scan.register_hash(self.regs))

    def status(self):
        ident = dict(adapter='mednafen', launch_id='fixture', content='demo.cue')
        media = dict(scope='cue_graph', algorithm='sha256', digest=self.who['cueGraph'])
        runtime = dict(ident, emulator_pid=42, process_state='alive', start_frozen=True,
                       content_identity=media)
        host = dict(binary_sha256='acae9d1a0b7392c3a8b7f5cd18ed0d45e84d0be81908b1490c433208bf8e5107')
        binding = dict(state='bound', current_launch_id='fixture', live_launch_id='fixture')
        return dict(frame=1100, state='frozen', capability_revision='rev', runtime_instance=runtime,
                    emulator_identity=dict(ident, host_build=host), connected=True, system='psx',
                    identity_guard=dict(protected=True), continuity=dict(runtime_binding=binding),
                    emulator_build='2b24d3c@mednafen-1.32.1', server_build='d1d301c-dirty')

    def __call__(self, method, args):
        self.calls.append(method)
        if method == 'status':
            reply = self.status()
        elif method == 'get_state' and args == {'cpu': 'main'}:
            reply = dict(state=self.regs.copy())
        elif method == 'read_memory_batch':
            req, = args['ranges']
            n = req['length']
            for (name, base, size), buf in zip(self.windows, self.memory):
                offset = req['address'] - base
                if name == req['memory_type'] and 0 <= offset <= size - n:
                    break
            else:
                raise AssertionError(req)
            item = dict(req, index=0, hex=buf[offset:offset+n].hex())
            boundary = dict(runtime_generation='fixture', stop_epoch='stop', memory_mapping_epoch='map',
                            clocks=[dict(domain='mednafen.frame', value=1100)])
            reply = dict(state='frozen', consistency='frozen_boundary', boundary=boundary,
                         total_bytes=n, reads=[item])
        else:
            raise AssertionError(method)
        self.mutate(method, reply)
        return reply

    def capture(self):
        return ep.capture(self, self.who, self.row())


class EndpointTests(unittest.TestCase):
    def test_capture_and_diff(self):
        s = Session()
        a = s.capture()
        self.assertEqual(s.calls, ['status', 'get_state'] + ['read_memory_batch']*65
                         + ['get_state', 'status'])
        self.assertEqual(a.combined, sha256(f'registers:{a.reg}\nmemory:{a.mem}\n'.encode()).hexdigest())
        self.assertEqual(ep.diff(a, a)['changedBytes'], 0)
        s.regs['r1'] = 0xdeadbeef
        s.memory[0][-1] = 8
        s.memory[1][:2] = b'ab'
        s.memory[2][65535:65537] = b'cd'
        s.memory[3][:132:2] = b'x'*66
        s.memory[4][-1] = 255
        b = s.capture()
        report = ep.diff(a, b)
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual(report['registers'], ['r1'])
        self.assertEqual(report['changedBytes'], 72)
        r = report['regions']
        self.assertEqual(r[0]['ranges'], [[0x1f8003ff, 0x1f800400]])
        self.assertEqual(r[1]['ranges'], [[0x1fc00000, 0x1fc00002]])
        self.assertEqual(r[2]['ranges'], [[65535, 65537]])
        self.assertEqual(r[3]['rangeCount'], 66)
        self.assertTrue(r[3]['truncated'])
        self.assertEqual(len(r[3]['ranges']), 64)
        self.assertEqual(r[4]['ranges'], [[1048575, 1048576]])
        self.assertFalse(r[4]['truncated'])
        with self.assertRaises(ValueError):
            ep.diff(a, replace(b, frame=1101))

    def test_row(self):
        s = Session()
        for change in [dict(pc=1), dict(reg='00'*32), dict(mem=None), dict(mem='11'*32),
                       dict(frame=1099)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                ep.capture(s, s.who, dict(s.row(), **change))

    def test_drift(self):
        for method, mutate in [
            ('status', lambda r: r.update(state='running')),
            ('status', lambda r: r['runtime_instance'].update(emulator_pid=77)),
            ('status', lambda r: r.update(capability_revision='other')),
            ('get_state', lambda r: r['state'].pop('r5')),
            ('get_state', lambda r: r['state'].update(r1=99)),
            ('read_memory_batch', lambda r: r['boundary'].update(runtime_generation='other')),
            ('read_memory_batch', lambda r: r['boundary']['clocks'][0].update(value=1099)),
            ('read_memory_batch', lambda r: r['boundary'].update(stop_epoch='other')),
            ('read_memory_batch', lambda r: r['boundary'].update(memory_mapping_epoch='other')),
            ('read_memory_batch', lambda r: r['reads'][0].update(address=0)),
            ('read_memory_batch', lambda r: r.update(consistency='live')),
        ]:
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                s = Session()
                s.mutate = lambda m, r: m == method and s.calls.count(m) == 2 and mutate(r)
                s.capture()


if __name__ == '__main__':
    unittest.main()
