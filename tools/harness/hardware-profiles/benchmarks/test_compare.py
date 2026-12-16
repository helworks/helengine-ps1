from copy import deepcopy
import json
import unittest

from compare import compare, fingerprint, unique


def run(profile='stock', launch='a', cpu=150, scene='benchmark_sprites'):
    stock = dict(cpu_percent=100, ram_mib={'mem1': 24})
    settings = dict(cpu_percent=cpu if profile in ('cpu', 'combined') else 100,
                    ram_mib={'mem1': 32 if profile in ('ram', 'combined') else 24})
    report = dict(schema='helworks.hardware/1', platform='gc', profile=profile,
                  launch_id=launch, adapter='synthetic', build='build-1', content_sha256='a'*64,
                  baseline=stock, requested=settings, ranking_eligible=False,
                  effective=dict(settings, verified=True, source='guest'))
    report['profile_sha256'] = fingerprint(report)
    ctx = dict(host='test', device='test', renderer='test', width=960, height=544,
               frame_cap=60, revision='test', repeated=False)
    if 'read' in scene or 'write' in scene:
        ctx['storage_source'] = 'fixture'
        if 'write' in scene:
            ctx['publication'] = 'first'
        labels = dict(state='Verified    8 / 8', result='8000 us    4000 KiB/s',
                      detail='8 x 4096 B    1000.0 us / block')
    else:
        labels = dict(state='Done at 256   /   960 x 544', result='256 objects    40.0 FPS    25.0 ms',
                      detail='Best at 30 FPS   /   256 objects')
    return dict(schema='helworks.demodisc-benchmark/1', platform=report['platform'], scene=scene,
                launch_id=launch, hardware=report, content_sha256=report['content_sha256'],
                context=ctx, labels=labels)


class Reader(unittest.TestCase):
    def test_profiles(self):
        samples = [run(profile, profile) for profile in ('stock', 'cpu', 'ram', 'combined')]
        samples.append(run('cpu', 'faster', 200))
        samples[1]['labels']['result'] = '256 objects 50.0 FPS 20.0 ms'
        result = compare(samples)
        self.assertFalse(result['ranking_eligible'])
        group, = result['groups']
        self.assertEqual(len(group['profiles']), 5)
        delta = group['profiles'][samples[1]['hardware']['profile_sha256']]['delta_pct_vs_stock']
        self.assertEqual(delta, dict(fps=25.0, frame_ms=-20.0, best_objects=None))

    def test_median(self):
        a, b = run(), run(launch='b')
        b['labels']['result'] = '256 objects 50.0 FPS 20.0 ms'
        bucket, = compare([a, b])['groups'][0]['profiles'].values()
        self.assertEqual(bucket['median']['fps'], 45)

    def test_cohorts(self):
        for field, other in [('scene', 'benchmark_cubes'), ('content_sha256', 'b'*64),
                             ('platform', 'wii'), ('build', 'build-2'), ('host', 'another'),
                             ('renderer', 'software'), ('repeated', True)]:
            with self.subTest(field=field):
                b = run('cpu', 'b')
                for obj in (b, b['context'], b['hardware']):
                    if field in obj:
                        obj[field] = other
                if field == 'platform':
                    for key in ('baseline', 'requested', 'effective'):
                        b['hardware'][key]['ram_mib']['mem2'] = 64
                b['hardware']['profile_sha256'] = fingerprint(b['hardware'])
                groups = compare([run(), b])['groups']
                self.assertEqual(len(groups), 2)
                for group in groups:
                    bucket, = group['profiles'].values()
                    self.assertIsNone(bucket['delta_pct_vs_stock'])

    def test_final_load(self):
        b = run('ram', 'b')
        b['labels'] = dict(state='Done at 64 / 960 x 544', result='64 objects 25.0 FPS 40.0 ms',
                           detail='Best at 30 FPS / 32 objects')
        self.assertEqual(len(compare([run(), b])['groups']), 2)

    def test_storage(self):
        for scene in ('benchmark_read_seq', 'benchmark_read_random',
                      'benchmark_write_seq', 'benchmark_write_random'):
            with self.subTest(scene=scene):
                a, b = run(scene=scene), run('ram', 'b', scene=scene)
                self.assertEqual(len(compare([a, b])['groups']), 1)
                if 'write' in scene:
                    b['context']['publication'] = 'replace'
                else:
                    b['labels'].update(result='8000 us 2000 KiB/s', detail='8 x 2048 B 1000.0 us / block')
                self.assertEqual(len(compare([a, b])['groups']), 2)
                b['labels']['result'] = '8000 us 99 KiB/s'
                with self.assertRaises(ValueError):
                    compare([a, b])

    def test_reject_unverified(self):
        a = run()
        for obj, key, value in [('labels', 'state', 'Testing 256 / 960 x 544'),
                                ('labels', 'result', '256 objects 25.0 FPS 1.0 ms'),
                                ('hardware', 'launch_id', 'alien'), ('hardware', 'profile_sha256', 'b'*64),
                                ('hardware', 'content_sha256', 'c'*64), ('context', 'width', 480)]:
            b = deepcopy(a)
            b[obj][key] = value
            with self.assertRaises(ValueError):
                compare([b])
        a['hardware']['effective']['verified'] = False
        with self.assertRaises(ValueError):
            compare([a])

    def test_reject_incomplete_storage(self):
        for result in ('No verified result', 'Writes unavailable', 'Timing...'):
            a = run(scene='benchmark_write_seq')
            a['labels']['result'] = result
            with self.assertRaises(ValueError):
                compare([a])

    def test_duplicates(self):
        with self.assertRaises(ValueError):
            compare([run(), run()])
        with self.assertRaisesRegex(ValueError, 'inconsistent launch'):
            compare([run(), run('cpu', scene='benchmark_cubes')])
        with self.assertRaises(ValueError):
            json.loads('{"id":1,"id":2}', object_pairs_hook=unique)

    def test_rounded_threshold(self):
        a = run()
        a['labels']['result'] = '256 objects 30.0 FPS 33.3 ms'
        for best in (128, 256):
            a['labels']['detail'] = f'Best at 30 FPS / {best} objects'
            compare([a])
        a['labels']['detail'] = 'Best at 30 FPS / 64 objects'
        with self.assertRaises(ValueError):
            compare([a])
