"""Exercise iteration reports using synthetic digests, not game media."""
from copy import deepcopy
from pathlib import Path
import os
import tempfile
import unittest

from audit_iteration import compare, phase_timings, verify_repeat


def sample(version):
    gain = {'A': 3, 'B': 5}[version]
    return dict(workRoot='sample', version=version, media={'helengine_ps1.bin': version},
                source={'codeGain': gain}, fields={'tick_offset': 4}, heapStart=2148553108,
                candidates=[dict(symbol='PresentCode', gain=gain, functionSha256=version, opcode=gain)],
                objects={'native': {'fixture.o': [1, version], 'same.o': [2, 'x']}})


class Iterations(unittest.TestCase):
    def test_phase_timing_boundaries_and_stale_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            release = work/'cache/profile'
            logs = release/'build-graph/logs'
            logs.mkdir(parents=True)
            (logs/'build-phases.log').write_text(
                '2026-12-16T00:00:00.0000000Z workspace-ready\n'
                '2026-12-16T00:00:03.1250000Z generated-core-ready\n'
                '2026-12-16T00:00:04.0000000Z containers-written\n'
                '2026-12-16T00:00:10.0000000Z platform-packaged\n')
            candidate = work/'scene-module-candidates/candidate-compile.stderr.log'
            candidate.parent.mkdir()
            candidate.touch()
            manifest = dict(scene_module_plan=str(release/'generated-core/scene-modules/partition-plan.json'))
            from datetime import datetime
            end = datetime.fromisoformat('2026-12-16T00:00:06Z').timestamp()
            os.utime(candidate, (end, end))
            self.assertEqual(phase_timings(work, manifest), {'generated-core-ready': 3125, 'containers-written': 875,
                                                            'candidate-log': 2000, 'platform-packaged': 4000})
            os.utime(candidate, (end - 10, end - 10))
            with self.assertRaisesRegex(ValueError, 'stale'):
                phase_timings(work, manifest)

    def test_baseline_requires_same_variant(self):
        with self.assertRaisesRegex(ValueError, 'wrong baseline variant'):
            verify_repeat(sample('A'), sample('B'))

    def test_roundtrip_checks_more_than_disc(self):
        a = sample('A')
        for key in ('source', 'fields', 'heapStart', 'candidates', 'workRoot'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_repeat(a, dict(a, **{key: None}))
        later = deepcopy(a)
        later['media']['scene-modules-receipt.json'] = 'unexpected'
        with self.assertRaisesRegex(ValueError, 'different output'):
            verify_repeat(a, later)

    def test_separate_runs_are_not_cache_hits(self):
        a = sample('A')
        elsewhere = dict(a, workRoot='other')
        with self.assertRaises(ValueError):
            compare(a, elsewhere)

    def test_same_rejects_unstable_disc(self):
        a = sample('A')
        bad = deepcopy(a)
        bad['media']['helengine_ps1.bin'] = 'corrupt'
        with self.assertRaises(ValueError):
            compare(a, bad)

    def test_both_directions(self):
        a, b = sample('A'), sample('B')
        b['objects']['native']['fixture.o'][0] = 3
        for x, y in ((a, b), (b, a)):
            self.assertEqual(compare(x,y)['native'], dict(added=0, removed=0, rewritten=1, different=1))

    def test_stale_code(self):
        a, b = sample('A'), sample('B')
        b['candidates'] = a['candidates']
        with self.assertRaises(ValueError):
            compare(a,b)

    def test_same_bytes_new_timestamp(self):
        a = sample('A')
        later = deepcopy(a)
        later['objects']['native']['same.o'][0] = 8
        self.assertEqual(compare(a,later)['native'], dict(added=0, removed=0, rewritten=1, different=0))


if __name__ == '__main__':
    unittest.main()
