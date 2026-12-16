"""Offline PSX state checks. State and binding bytes stay in memory."""
import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import patch

import checkpoint as cp

CUE = 'ab' * 32
OTHER = 'cd' * 32
PATH = Path(__file__).resolve().parent / 'in-memory.state'
RECORD = Path(str(PATH) + '.emucap-binding.json')


class Session:
    def __init__(self):
        self.calls = []
        self.frame = 45
        self.launch = 'first'
        self.pid = 17
        self.cue = CUE
        self.context = 'frame_boundary'
        self.after = lambda: None
        self.media = dict(scope='cue_graph', algorithm='sha256', digest=CUE, size=2148)
        self.raw = b'synthetic state'
        self.meta = dict(format='emucap-state-binding', version=1,
                         state=dict(bytes=len(self.raw), sha256=sha256(self.raw).hexdigest()),
                         binding=dict(adapter='mednafen', system='psx', content=self.media),
                         saved_launch_id=self.launch, digest='12'*32)
        self.save = dict(status='completed', save_point=dict(verified=True, stop='frame_boundary'),
                         content_binding=dict(record=str(RECORD), **{k: deepcopy(self.meta[k])
                                              for k in ('version', 'format', 'binding', 'state')}))
        self.load = dict(status='completed', frame_counter='host_session',
                         frame_counter_rewound=False, output_history='restored')

    def read(self, path):
        return {PATH: self.raw, RECORD: json.dumps(self.meta).encode()}[path]

    def __call__(self, method, args):
        self.calls.append(method)
        if method == 'status' and args == {}:
            e = dict(adapter='mednafen', launch_id=self.launch, content='demo.cue')
            r = dict(e, process_state='alive', emulator_pid=self.pid,
                     content_identity=dict(self.media, digest=self.cue))
            b = dict(state='bound', current_launch_id=self.launch, live_launch_id=self.launch)
            return dict(connected=True, state='frozen', frame=self.frame, system='psx',
                        identity_guard=dict(protected=True), runtime_instance=r, emulator_identity=e,
                        continuity=dict(runtime_binding=b), native_control=dict(context=self.context,
                        valid=True, parked=True, completed_frames=self.frame))
        if method in ('save_state', 'load_state') and args == {'path': str(PATH)}:
            self.after()
            return deepcopy(self.save if method == 'save_state' else self.load)
        raise AssertionError((method, args))


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.s = Session()
        self.enterContext(patch.object(cp, '_read', side_effect=self.s.read))
        self.exists = self.enterContext(patch.object(cp.os.path, 'lexists', return_value=False))

    def save(self):
        return cp.save(self.s, PATH, expected_cue=CUE, expected_frame=45)

    def test_repeat_at_later_host_frame(self):
        point = json.loads(json.dumps(self.save()))
        for frame, stop in [(82, 'cpu_callback'), (110, 'frame_boundary')]:
            self.s.frame, self.s.context = frame, stop
            result = cp.restore(self.s, point, expected_frame=frame, expected_cue=CUE)
            self.assertEqual((result['saved_frame'], result['frame']), (45, frame))
        self.assertEqual(self.s.calls, ['status','save_state','status'] +
                         ['status','load_state','status'] * 2)

    def test_wrong_disc_never_dispatches(self):
        point = self.save()
        with self.assertRaisesRegex(ValueError, 'wrong disc'):
            cp.restore(self.s, point, expected_cue=OTHER)
        self.s.cue = OTHER
        with self.assertRaisesRegex(ValueError, 'wrong disc'):
            cp.restore(self.s, point)
        self.assertNotIn('load_state', self.s.calls)

    def test_changed_generation_or_regressed_clock(self):
        point = self.save()
        for attr, value in [('launch','second'), ('pid',18), ('frame',44),
                            ('frame',True), ('context','pacing_wait')]:
            with self.subTest(attr=attr), patch.object(self.s, attr, value), self.assertRaises(ValueError):
                cp.restore(self.s, point)
        self.assertNotIn('load_state', self.s.calls)

    def test_changed_pair(self):
        point = self.save()
        with patch.object(self.s, 'raw', b'synthetic statE'), self.assertRaises(ValueError):
            cp.restore(self.s, point)
        self.s.meta['digest'] = 'ff'*32
        with self.assertRaisesRegex(ValueError, 'checkpoint changed'):
            cp.restore(self.s, point)
        self.s.meta['binding']['content']['digest'] = OTHER
        with self.assertRaisesRegex(ValueError, 'wrong disc'):
            cp.restore(self.s, point)
        self.assertNotIn('load_state', self.s.calls)

    def test_no_overwrite_or_midframe_save(self):
        self.exists.side_effect = lambda p: p == RECORD
        with self.assertRaisesRegex(ValueError, 'already in use'):
            self.save()
        self.exists.side_effect = None
        self.s.context = 'cpu_callback'
        with self.assertRaisesRegex(ValueError, 'native stop'):
            self.save()
        self.assertNotIn('save_state', self.s.calls)

    def test_save_receipt(self):
        self.s.save['save_point']['verified'] = False
        with self.assertRaisesRegex(ValueError, 'unverified'):
            self.save()

    def test_no_session_rewind(self):
        point = self.save()
        self.s.frame = 120
        self.s.after = lambda: setattr(self.s, 'frame', 45)
        with self.assertRaisesRegex(ValueError, 'frame'):
            cp.restore(self.s, point)

    def test_misleading_receipt(self):
        point = self.save()
        for key, value in [('frame_counter', 'guest'), ('frame_counter_rewound', True),
                           ('frame_counter_rewound', 0), ('status', 'pending')]:
            with patch.dict(self.s.load, {key:value}), self.assertRaisesRegex(ValueError, 'counter'):
                cp.restore(self.s, point)

    def test_generation_during_operation(self):
        point = self.save()
        self.s.after = lambda: setattr(self.s, 'launch', 'second')
        with self.assertRaisesRegex(ValueError, 'generation'):
            cp.restore(self.s, point)


if __name__ == '__main__':
    unittest.main()
