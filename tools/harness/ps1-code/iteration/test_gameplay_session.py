"""Fast unit checks for the boundary between gameplay edits and a new platform build."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock

from gameplay_session import NAMES, UNITS, MEDIA, compatible, digest, verify_media, watch, with_gain
from gameplay_session import PLAYABLE, PreviewCache, publish_latest


class SessionTests(unittest.TestCase):
    def test_publisher_handles_brief_reader_lock_but_reports_persistent_failure(self):
        pending, wait = Mock(), Mock()
        pending.replace.side_effect = (PermissionError(), PermissionError(), None)
        publish_latest(pending, 'latest.json', wait)
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(pending.replace.call_count, 3)
        pending.replace.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            publish_latest(pending, 'latest.json', wait)

    def test_cached_preview_is_immutable_bounded_and_never_claims_a_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in PLAYABLE:
                (folder/name).write_bytes(b'one')
            msg = dict(step=0, generated={}, media={n:digest(b'one') for n in PLAYABLE})
            cache = PreviewCache(budget=3*len(PLAYABLE))
            cache.remember(('a','b'), folder, msg)
            image = folder/PLAYABLE[0]
            image.write_bytes(b'bad')
            with self.assertRaisesRegex(ValueError, 'changed preview'):
                cache.remember(('a','c'), folder, msg)
            self.assertIsNone(cache.restore(('a','c'), folder, 2))
            restored, info = cache.restore(('a','b'), folder, 2)
            self.assertEqual((restored/image.name).read_bytes(), b'one')
            self.assertEqual((info['reusedFromStep'],info['recompiled'],info['nativeMs']), (0,[],0))
            cache.remember(('a','d'), restored, msg)
            self.assertIsNone(cache.restore(('a','b'), folder, 3))
            tiny = PreviewCache(budget=1)
            tiny.remember(('a','b'),restored,msg)
            self.assertIsNone(tiny.restore(('a','b'),folder,4))

    def setUp(self):
        self.initial = {n: b'#include "x.hpp"\n' for n in UNITS}
        self.header = 'HarnessSceneComponent.hpp'
        self.initial[self.header] += b'    inline static const uint32_t CodeGain = 3U;\n'

    def test_existing_methods_and_unsigned_constants(self):
        changed = self.initial.copy()
        changed[self.header] = changed[self.header].replace(b'3U', b'13U')
        changed['HarnessState.cpp'] += b'void Advance() { ++tick; }\n'
        compatible(self.initial, changed)
        for tree in self.initial, changed:
            tree[self.header] = tree[self.header].replace(b'\n', b'\r\n')
        compatible(self.initial, changed)

    def test_structural_changes_require_full_build(self):
        for name, addition in [(self.header,b'    int32_t MoreState;\n'),
                               ('HarnessState.cpp',b'  #include "Audio.hpp"\n')]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'full build required'):
                compatible(self.initial, {**self.initial, name:self.initial[name]+addition})
        with self.assertRaises(ValueError):
            compatible(self.initial, {})

    def test_watch_ignores_interrupted_write_and_duplicate_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            component, state = (folder/n for n in NAMES)
            state.write_bytes(b'state')
            events = iter([b'base',b'partial',None,b'new',b'new',b'new',b'base',b'base'])
            def save(_):
                try:
                    version = next(events)
                except StopIteration:
                    raise KeyboardInterrupt
                if version is None:
                    component.unlink()
                else:
                    component.write_bytes(version)
            self.assertEqual(list(watch(folder, (b'base', b'state'), save)),
                             [(b'new',b'state'),(b'base',b'state')])

    def test_gain_edit_preserves_bytes_outside_literal(self):
        original = b'// comment\r\n        public const uint CodeGain = 3u;\r\n'
        self.assertEqual(with_gain((original,b'state'), 42), (original.replace(b'3u',b'42u'),b'state'))
        for invalid in (-1, 2**32):
            with self.assertRaises(ValueError):
                with_gain((original,b'state'),invalid)
        with self.assertRaises(ValueError):
            with_gain((original+original,b'state'), 7)

    def test_wrong_boot_executable_and_bad_memory_block_delivery(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            for name in MEDIA:
                (folder/name).write_bytes(b'abc')
            data = b'abc'.ljust(2048,b'\0') * 3
            entries = [dict(name=name, firstSector=i, byteLength=3, sha256=digest(b'abc'))
                       for i,name in enumerate(('ASSETS.BIN','BOOT.EXE','SYSTEM.CNF'))]
            (folder/'helengine_ps1.bin').write_bytes(data)
            (folder/'helengine_ps1.json').write_text(json.dumps(dict(sectorMode='MODE2/2048',sectorBytes=2048,
                discBytes=len(data), discSha256=digest(data), files=entries)))
            receipt = dict(passed=True, slots=[],sceneCount=1, heapStart=0x80040000,
                           cacheBudgetBytes=40000, runtimeHeapReserveBytes=65536, heapCeiling=0x801f0000)
            report = folder/'scene-modules-receipt.json'
            report.write_text(json.dumps(receipt))
            self.assertEqual(len(verify_media(folder)),7)
            exe = folder/'helengine_ps1.ps-exe'
            exe.write_bytes(b'def')
            with self.assertRaisesRegex(ValueError, 'wrong executable'):
                verify_media(folder)
            exe.write_bytes(b'abc')
            report.write_text(json.dumps(dict(receipt,heapStart=0x801eff00)))
            with self.assertRaisesRegex(ValueError, 'memory'):
                verify_media(folder)


if __name__ == '__main__':
    unittest.main()
