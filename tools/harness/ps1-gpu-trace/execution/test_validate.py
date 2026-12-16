"""In-memory journal pairs and optional native test_execution.cpp outputs."""
from io import BytesIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from validate import SCHEMA, validate


def state(display_off):
    return dict(source='mednafen_dispatch',
                tpage=dict(x=192, y=0, abr=1, texture_mode=2, texture_disabled=False),
                texture_disable_allowed=False, dither=True, draw_to_display=False,
                sprite_flip=[False, False], texture_window=dict(mask=[0, 0], offset=[0, 0]),
                clip_min=[0, 0], clip_max=[1023, 511], offset=[0, 0],
                mask=dict(force=False, check=False), dma_direction=0, irq_pending=False,
                display=dict(disabled=display_off, start=[0, 0], range_x=[512, 3072],
                             range_y=[16, 256], mode=0))


def fixture():
    header = dict(type='header', schema='helworks.ps1.gpu.v1', profile='100:2:gpu=8000',
                  run_id='a'*32, content_sha256='b'*64, limit=10000)
    sub, exe = [header], [dict(header, schema=SCHEMA)]
    frame = 1

    def submit(*values, control=False, accepted=True):
        seqs = []
        for value in values:
            seqs.append(len(sub)-1)
            sub.append(dict(type='word', seq=seqs[-1], frame=frame, accepted=accepted,
                            source='cpu' if control else 'dma', timestamp=44 if control else None,
                            port='gp1' if control else 'gp0', word=value))
        return seqs

    def dispatch(first, seqs, part='first', display_off=False):
        exe.append(dict(type='draw', index=len(exe)-1, seq=first, seqs=seqs,
                        part=part, frame=frame, seen_words=len(sub)-1,
                        opcode=sub[first+1]['word'] >> 24, words=[sub[i+1]['word'] for i in seqs],
                        state=state(display_off)))

    submit(0xe407ffff, 0xe1000200)
    # Textured Gouraud QUAD with an identical rejected write in the first triangle.
    a = submit(0x3c0000ff, 1, 2, 3, 4)
    submit(0x01230000, accepted=False)
    a += submit(0x01230000, 6, 7, 8)
    dispatch(a[0], a, display_off=True)
    submit(0x03000000, control=True)
    dispatch(a[0], submit(9, 10, 11), 'quad')
    b = submit(0x580000ff, 1, 2, 3)
    dispatch(b[0], b)
    frame = 2
    dispatch(b[0], submit(4, 0x50005000), 'pline')
    dispatch(b[0], submit(5, 6), 'pline')
    submit(0x50005000)
    c = submit(0x80000000, 0, 1, 0x10001)
    dispatch(c[0], c)
    for rows in (sub, exe):
        rows.append(dict(type='end', seen=len(rows)-1, written=len(rows)-1, frames=2, dropped=0))
    exe[-1]['unlinked'] = 0
    return sub, exe


def encode(rows):
    return b''.join(json.dumps(r).encode() + b'\n' for r in rows)


def check(sub, exe, **pins):
    left, right = Path('sub'), Path('exe')
    def read(path, mode):
        assert mode == 'rb'
        return BytesIO(sub if path == left else exe)
    with patch.object(Path, 'open', read):
        return validate(left, right, **pins)


class ValidateTests(unittest.TestCase):
    def test_pair(self):
        a, b = map(encode, fixture())
        report = check(a, b)
        self.assertEqual(report['parts'], dict(first=3, quad=1, pline=2))
        self.assertEqual(report['state_flags'], dict(display_disabled=1, dither=6))
        self.assertEqual(report['kinds'], dict(polygon=2, polyline=3, vram_copy=1))
        self.assertEqual(report['rejected'], 1)
        self.assertEqual(report['possible_fifo_discards'], 0)
        self.assertEqual(report['last_draw_frame'], 2)
        self.assertEqual(report['trailing_frames'], 0)
        pins = {k: report[k] for k in ('submissions_sha256', 'execution_sha256')}
        self.assertEqual(check(a, b, **pins), report)
        for left, right in [(b' '+a, b), (a, b' '+b)]:
            with self.assertRaises(ValueError):
                check(left, right, **pins)

    def test_silent_tail(self):
        sub, exe = fixture()
        for rows in (sub,exe):
            rows[-1]['frames'] = 900
        report = check(encode(sub),encode(exe))
        self.assertEqual(report['last_draw_frame'], 2)
        self.assertEqual(report['trailing_frames'], 898)

    def test_corruption(self):
        for i, edits in [
            (0, dict(run_id='0'*32)), (0, dict(content_sha256='c'*64)),
            (0, dict(profile=None)), (0, dict(limit=9)), (0, dict(schema='other')),
            (1, dict(index=False)), (1, dict(seq=None)), (1, dict(seen_words=11)),
            (1, dict(frame=2)), (1, dict(state=state(False))),
            (2, dict(part='first')), (2, dict(seq=13)), (2, dict(words=[9, 10, 99])),
            (2, dict(opcode=0x38)), (4, dict(frame=1)), (4, dict(seqs=[21, 20])),
            (5, dict(seqs=[20, 21])), (6, dict(part='pline')),
            (-1, dict(unlinked=1)), (-1, dict(dropped=1)), (-1, dict(frames=3)),
        ]:
            a, b = fixture()
            with self.subTest(i=i, edits=edits), self.assertRaises(ValueError):
                b[i].update(edits)
                check(encode(a), encode(b))

    def test_rejected_and_malformed(self):
        for mutation in (
            lambda a, b: b[1]['seqs'].__setitem__(5, 7),  # identical rejected word
            lambda a, b: b[1]['state']['mask'].update(check=0),
            lambda a, b: b[2]['state']['tpage'].update(x=128),
            lambda a, b: a[2].update(word=0xe1000000),
            lambda a, b: a[4].update(word=42),
            lambda a, b: a[4].update(seq=5),
            lambda a, b: a[-1].update(dropped=1),
        ):
            a, b = fixture()
            mutation(a, b)
            with self.assertRaises(ValueError):
                check(encode(a), encode(b))

    def test_loss_and_duplication_even_after_renumbering(self):
        for i in (1, 2, 4, 5, 6):
            for duplicate in (True, False):
                a, b = fixture()
                b[i:i+1] = [dict(b[i]), b[i]] if duplicate else []
                for j, r in enumerate(b[1:-1]):
                    r['index'] = j
                b[-1].update(seen=len(b)-2, written=len(b)-2)
                with self.subTest(i=i, duplicate=duplicate), self.assertRaises(ValueError):
                    check(encode(a), encode(b))

    def test_truncation_and_duplicate_keys(self):
        a, b = map(encode, fixture())
        for invalid in [b[:-1], b[:b.rfind(b'\n', 0, -1)+1], b+b, b.replace(b'{', b'{"type":0,', 1)]:
            with self.assertRaises(ValueError):
                check(a, invalid)
        for invalid in [a+a, a.replace(b'{', b'{"type":0,', 1)]:
            with self.assertRaises(ValueError):
                check(invalid, b)
        with self.assertRaises(ValueError):
            check(a[:-1], b)

    @unittest.skipUnless(os.getenv('PS1_GPU_NATIVE_TEST'), 'optional native JSONL pair')
    def test_native(self):
        folder = Path(os.environ['PS1_GPU_NATIVE_TEST'])
        report = validate(folder/'sub.jsonl', folder/'exec.jsonl')
        self.assertEqual(report['words'], 64)
        self.assertEqual(report['frames'], 3)
        self.assertEqual(report['parts'], dict(first=5, quad=1, pline=1))
        self.assertEqual(report['deferred_frames'], 1)
        self.assertEqual(report['possible_fifo_discards'], 1)


if __name__ == '__main__':
    unittest.main()
