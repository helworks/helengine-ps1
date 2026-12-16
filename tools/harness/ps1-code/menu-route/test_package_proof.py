"""Private test fixtures only. No emulator, website writes or publication."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import package_proof as pack


@unittest.skipUnless(os.getenv('HELWORKS_SWEET_TEMP'), 'requires a verified private lease')
class Packaging(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=pack.video.private_root())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_sequence_binds_each_launch_and_position(self):
        rows, journals = [], {}
        for label in pack.proof.LABELS:
            seq = sha256()
            for frame in (1, 2):
                data = sha256(f'{label}-{frame}'.encode()).digest()
                seq.update(data)
                rows.append(dict(passage=label, index=len(rows), pts=len(rows), frame=frame,
                                 pngSha256=data.hex(), path=f'frames/{label}/{frame:06}.png'))
            journals[label] = dict(screenshots=2, pngSequenceSha256=seq.hexdigest())
        path = self.root/'log'
        def check():
            path.write_bytes('\n'.join(map(json.dumps, rows)).encode())
            pack.verify_sequence(path, dict(journals=journals))
        with patch.object(pack.proof, 'FRAMES', 2):
            check()
            rows[1]['pngSha256'] = '0'*64
            with self.assertRaisesRegex(ValueError, 'different screenshots'):
                check()
            rows.reverse()
            with self.assertRaisesRegex(ValueError, 'order'):
                check()

    def test_reject_website_and_existing_output(self):
        for dest in (self.root, pack.proof.SITE/'unused-test-destination'):
            with self.assertRaisesRegex(ValueError, 'new staging'):
                pack.package(self.root, None, None, dest)

    @unittest.skipUnless((pack.proof.SITE/'tools/proof-run.mjs').is_file() and
                         all(shutil.which(t) for t in ('ffmpeg', 'ffprobe', 'node')), 'needs site and video tools')
    def test_disposable_public_projection(self):
        # Isolate packaging from the separate emulator journal and codec tests.
        # Run the real site validator against a synthetic, never-published bundle.
        policy = pack.load(pack.POLICY)
        video = self.root/'video'
        video.mkdir()
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=16x16:r=60:d=220',
                        '-an', '-c:v', 'libx264', '-preset', 'ultrafast', str(video/'master.mp4')], check=True)
        master = dict(path='master.mp4', sha256=pack.digest(video/'master.mp4'), durationS=220, fps=60)
        clips = []
        for name, _, _ in pack.video.CLIPS:
            shutil.copyfile(video/'master.mp4', video/name)
            clips.append(dict(master, path=name))
        media = dict(master=master, clips=clips, clipWindow=dict(startS=0,endS=220),
                     frameLog=dict(sha256='c'*64))
        start = dict(runId='test-only', recordedUtc='2026-01-01T00:00:00Z', policySha256=pack.digest(pack.POLICY))
        pack.write(self.root, 'start.json', start)
        pack.write(video, 'encode.json', media)
        audit, journal = self.root/'audit', self.root/'stdio'
        audit.write_bytes(b'test')
        journal.write_bytes(b'private-only')
        summary = dict(results=[136,206],ticks=[45,41],finalRGB=list(pack.DISPLAY),
                       first=dict(memory=636,registers=2962,image=3230),recording='d'*64)
        self.assertEqual(pack.visible_results(summary),[130,196])
        with self.assertRaisesRegex(ValueError,'unreviewed final image'):
            pack.visible_results(dict(summary,finalRGB=['0'*64,'1'*64]))
        subject = dict(emulatorSha256='a'*64, contentSha256='b'*64, renderer='test')
        note = dict(type='note', what='teste', whatEn='test', whatEs='prueba')
        events = [dict(note,id='before',t=0), dict(note,id='after',t=1)]
        evidence = dict(code=dict(kind='code', expectedSha256='e'*64, actualSha256='e'*64, bytesCompared=4),
                        pc=dict(kind='pc',codeStart=0,codeEnd=8,value=4),
                        counter=dict(kind='counter',before=0,after=1,beforeEventId='before',afterEventId='after'))
        for key in policy['requiredChecks']:
            events.append(dict(note, id=key, checkId=key, t=1, type='check', ok=True,
                               evidence=evidence.get(key.split('.')[-1], {'detail':'private-only'})))
        log = self.root/'events.jsonl'
        with log.open('xb') as stream:
            for event in events:
                row = dict(event=event, runId=start['runId'], raw={'secret':'private-only'})
                stream.write(json.dumps(row).encode()+b'\n')
        binding = dict(eventsSha256=pack.digest(log),events=len(events),checks=len(events)-2)
        dest = self.root/'stage'
        with patch.object(pack,'verify_capture',return_value=(start,summary,binding,subject)), \
             patch.object(pack,'verify_video',return_value=media):
            result = pack.package(self.root,audit,journal,dest)
        self.assertTrue(result['fullApproval'])
        self.assertEqual({p.name for p in dest.iterdir()},
                         {'clip.mp4','clip-h264.mp4','timeline.json','receipt.json','manifest.json'})
        for file in dest.glob('*.json'):
            self.assertNotIn(b'private-only',file.read_bytes())
            self.assertNotIn(b'events.jsonl',file.read_bytes())
        self.assertEqual(pack.load(dest/'receipt.json')['total'], len(policy['requiredChecks']))
        self.assertEqual(pack.load(dest/'manifest.json')['inWindowChecks'],policy['requiredChecks'])
        captions = pack.load(dest/'manifest.json')['captions']
        self.assertIn(pack.proof.guest_time('B2',3230), [row['t'] for row in captions])
        self.assertEqual(len(pack.load(dest/'timeline.json')['events']),len(events))
        self.assertIn(b'private-only',(self.root/'bundle/receipt-full.json').read_bytes())
        with self.assertRaises(subprocess.CalledProcessError):
            pack.validate_public(pack.proof.SITE, dict(pack.load(dest/'timeline.json'),feature='pause'))


if __name__ == '__main__':
    unittest.main()
