"""Offline fixtures for comparisons across watch modes and unequal workloads."""
import json
from pathlib import Path
import tempfile
import unittest

from gameplay_session import NAMES, PLAYABLE, digest
from storage_paths import leased_root
from watch_report import compare, read


def write(path, **fields):
    path.write_text(json.dumps(fields), encoding='utf8')


def session(root, quick, edits, replay=True):
    root.mkdir()
    samples = []
    for step, edit in enumerate(['aa', *edits]):
        folder = root/f'{step:03}'
        folder.mkdir()
        files = dict(zip(NAMES, map(str.encode, edit)))
        files.update({name: (name + edit).encode() for name in PLAYABLE})
        for name, data in files.items():
            (folder/name).write_bytes(data)
        media = {name: digest(files[name]) for name in PLAYABLE}
        media['helengine_ps1.elf'] = digest(str(quick).encode())
        hit = quick and step and edit == 'aa'
        raw = edit.encode()
        (folder/'raw').mkdir()
        (folder/'raw/helengine_ps1.bin').write_bytes(raw)
        write(folder/'iteration.json', step=step, buildProfile='retail-dec15', quick=quick, media=media,
              source={name: digest(files[name]) for name in NAMES}, rawSha256=digest(raw),
              reusedFromStep=0 if hit else None, recompiled=[] if hit or not step else ['unit.o'])
        if replay:
            write(folder/'rerun.json', rawSha256=digest(raw), guest=digest(b'guest'), firmware=digest(b'private'),
                  frame=900, registers=digest(raw), memory=digest(raw), ram=digest(raw), result=42, hud=[], tick=None,
                  image=dict(width=350, height=240, rgb=digest(raw)))
        if step:
            sample = dict(step=step, saveToDeliveryMs=step*10)
            if replay:
                sample.update(saveToRerunMs=step*30)
            samples.append(sample)
    (root/'watch.json').write_text(json.dumps(samples), encoding='utf8')
    return root


class WatchReportTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(dir=leased_root(), prefix='watch-test-')
        self.addCleanup(work.cleanup)
        self.normal = session(Path(work.name)/'normal', False, ['ba', 'bb', 'aa'])
        self.quick = session(Path(work.name)/'quick', True, ['bb', 'ba', 'ab', 'aa'])

    def test_different_order_modes_and_counts(self):
        result = compare([self.normal, self.quick])
        self.assertEqual((result['sharedEdits'], result['repeatedRerunsCompared']), (2, 5))
        normal, quick = result['sessions']
        self.assertEqual(normal['allSaves']['recompiled']['count'], 3)
        self.assertEqual(normal['sharedEdits']['recompiled']['saveToDeliveryMs'], dict(median=15, maximum=20))
        self.assertEqual(quick['allSaves']['recompiled']['saveToRerunMs'], dict(median=60, maximum=90))
        self.assertEqual(quick['allSaves']['reuse']['saveToDeliveryMs'], dict(median=40, maximum=40))
        for private in (str(self.quick), digest(b'private'), digest(b'aa')):
            self.assertNotIn(private, json.dumps(result))

    def test_each_playable_verified_even_if_receipt_rewritten(self):
        folder = self.quick/'001'
        path = folder/'iteration.json'
        for name in PLAYABLE:
            with self.subTest(name=name):
                original = (folder/name).read_bytes()
                (folder/name).write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                    compare([self.normal, self.quick])
                receipt = read(path)
                receipt['media'][name] = digest(b'changed')
                write(path, **receipt)
                with self.assertRaisesRegex(ValueError, 'products differ'):
                    compare([self.normal, self.quick])
                (folder/name).write_bytes(original)
                receipt['media'][name] = digest(original)
                write(path, **receipt)

    def test_repeated_rerun_must_match(self):
        path = self.quick/'004/rerun.json'
        original = read(path)
        for key in ('registers', 'ram', 'memory', 'image', 'result'):
            with self.subTest(key=key):
                value = digest(b'changed')
                if key == 'image':
                    value = dict(original['image'], rgb=value)
                write(path, **{**original, key: 43 if key == 'result' else value})
                with self.assertRaisesRegex(ValueError, 'rerun state'):
                    compare([self.quick])

    def test_missing_rerun_mode_and_mismatched_profile(self):
        plain = session(self.quick.parent/'plain', False, ['ba'], replay=False)
        report = compare([plain, self.quick])
        self.assertNotIn('saveToRerunMs', report['sessions'][0]['allSaves']['recompiled'])
        path = plain/'001/iteration.json'
        write(path, **dict(read(path), buildProfile='different'))
        with self.assertRaisesRegex(ValueError, 'profile'):
            compare([plain, self.quick])

    def test_unrelated_workload_and_invalid_reuse(self):
        unrelated = session(self.quick.parent/'other', False, ['zz', 'aa'])
        with self.assertRaisesRegex(ValueError, 'shared edits'):
            compare([self.normal, unrelated])
        path = self.quick/'004/iteration.json'
        write(path, **dict(read(path), reusedFromStep=1))
        with self.assertRaisesRegex(ValueError, 'invalid reuse'):
            compare([self.quick])


if __name__ == '__main__':
    unittest.main()
