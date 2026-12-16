"""Exercise the projection with synthetic, disposable test data only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import proof_timeline as proof


class GuestClock(unittest.TestCase):
    def test_frames_have_no_gaps(self):
        times = [proof.guest_time(label, frame) for label in proof.LABELS for frame in range(1, 3301)]
        self.assertEqual(times, [round(i/60, 9) for i in range(13200)])
        self.assertEqual(proof.boundary('B2', 3300), 220)
        self.assertEqual(proof.guest_time('A2', 0), 55)
        self.assertEqual(proof.guest_time('A1', 2701), 45)
        self.assertEqual(proof.boundary('A1', 2718), 45.3)
        for bad in (-1, 3301, False):
            with self.assertRaises(ValueError):
                proof.guest_time('A1', bad)


@unittest.skipUnless(os.getenv('HELWORKS_SWEET_TEMP'), 'requires a verified Sweet Storage lease')
class Bundle(unittest.TestCase):
    def setUp(self):
        lease = Path(os.environ['HELWORKS_SWEET_TEMP']).resolve(strict=True)
        self.assertEqual(lease.parent, Path('C:/sweet-temp'))
        tmp = tempfile.TemporaryDirectory(dir=lease)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.policy = dict(platform='ps1', feature='codeRerun', id='unit-test',
                           requiredChecks=['code', 'pc', 'counter'],
                           identity=[dict(phase='test', code='code', pc='pc', counter='counter')])
        self.master = dict(path='test.mp4', durationS=220, fps=60)
        note = dict(type='note', what='teste', whatEn='test', whatEs='prueba')
        self.events = [dict(note, id='after', t=1), dict(note, id='before', t=0)]
        for kind, evidence in [
            ('code', dict(expectedSha256='a'*64, actualSha256='a'*64, bytesCompared=4)),
            ('pc', dict(codeStart=4, codeEnd=8, value=4)),
            ('counter', dict(before=1, after=2, beforeEventId='before', afterEventId='after')),
        ]:
            self.events.append(dict(note, type='check', t=1, id=kind, checkId=kind, ok=True,
                                    evidence=dict(kind=kind, **evidence)))
        self.events.append(dict(id='end', type='step', frames=1, t=proof.guest_time('B2', 3300),
                                tEnd=220, buttons=[], frame=3299, frameAfter=3300))

    def ref(self, name):
        return dict(path=name, sha256=sha256((self.root/name).read_bytes()).hexdigest())

    def write(self, name, obj):
        (self.root/name).write_bytes(json.dumps(obj).encode())
        return self.ref(name)

    def build(self):
        lines = [json.dumps(dict(runId='test', event=e, raw={'fixture': True})) for e in self.events]
        (self.root/'events.jsonl').write_bytes('\n'.join(lines).encode())
        return proof.build_run(run_id='test', recorded_utc='2026-01-01T00:00:00Z',
                               subject=dict(emulatorSha256='a'*64, contentSha256='b'*64, renderer='test'),
                               master=self.master, logs=[self.ref('events.jsonl')], base_dir=self.root,
                               policy=self.policy, start=dict(frame=0, state='frozen'))

    def test_reject_duplicate_failed_or_missing(self):
        self.events.append(self.events[0])
        with self.assertRaisesRegex(ValueError, 'duplicate event'):
            self.build()
        self.events.pop()
        self.events[2]['ok'] = False
        with self.assertRaisesRegex(ValueError, 'failed check'):
            self.build()
        self.events.pop(2)
        with self.assertRaisesRegex(ValueError, 'missing required'):
            self.build()

    @unittest.skipUnless((proof.SITE/'tools/proof-run.mjs').is_file() and
                         all(shutil.which(tool) for tool in ('node','ffmpeg','ffprobe')),
                         'requires website tools, node and ffmpeg')
    def test_public_projection_and_real_validator(self):
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=16x16:r=60:d=220',
                        '-an', '-c:v', 'libx264', '-preset', 'ultrafast', str(self.root/'test.mp4')],
                       check=True)
        self.master.update(self.ref('test.mp4'))
        run = self.build()
        common = {k: run[k] for k in ('runId','platform','feature','subject','master','logs')}
        common['runTimeline'] = self.write('run.json', run)
        receipt = dict(common, format='helworks-proof-receipt/1', criteria=run['criteria'],
                       checks=proof.receipt_checks(run))
        manifest = dict(common, singleRun=True, timelineSource='recording', video='test.mp4',
                        receipt=self.write('receipt.json', receipt), clips=[self.master],
                        clipWindow=dict(startS=0, endS=220))
        self.write('manifest.json', manifest)
        self.write('policy.json', self.policy)
        args = self.root/'manifest.json', self.root/'policy.json'
        public = proof.project(*args)
        self.assertEqual([e['sourceEventId'] for e in public['events']],
                         ['before', 'after', 'code', 'pc', 'counter', 'end'])
        self.assertTrue(all('evidence' not in e for e in public['events']))
        self.assertEqual(public['events'][-1]['tEnd'], 220)
        self.write('policy.json', dict(self.policy, requiredChecks=['pc']))
        with self.assertRaisesRegex(ValueError, 'policy requiredChecks mismatch'):
            proof.project(*args)
        self.write('policy.json', self.policy)
        (self.root/'events.jsonl').write_bytes(b'')
        with self.assertRaisesRegex(ValueError, 'sha256 mismatch'):
            proof.project(*args)


if __name__ == '__main__':
    unittest.main()
