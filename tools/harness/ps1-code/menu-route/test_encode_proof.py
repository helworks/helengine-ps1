"""Synthetic only. Set PS1_TEST_FULL=1 for the 13,200-frame integration run."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

import encode_proof as encoder


class VideoTest(unittest.TestCase):
    def setUp(self):
        lease = TemporaryDirectory(dir=encoder.private_root(), prefix='test-encode-')
        self.addCleanup(lease.cleanup)
        self.root = Path(lease.name)

    def frames(self, count):
        for number, passage in enumerate(encoder.PASSES):
            directory = self.root / 'frames' / passage
            directory.mkdir(parents=True)
            images = []
            for i in range(min(10, count)):
                image = Image.new('RGB', [(320, 240), (640, 480), (256, 224), (368, 240)][number],
                                  (60 * number, 20, 55))
                ImageDraw.Draw(image).rectangle((10 + i, 20, 80 + i, 64), fill='yellow')
                buffer = io.BytesIO()
                image.save(buffer, format='PNG')
                images.append(buffer.getvalue())
            for i in range(count):
                (directory / f'{i+1:06}.png').write_bytes(images[(i // 6) % len(images)])

    def test_complete(self):
        count = encoder.COUNT if os.getenv('PS1_TEST_FULL') == '1' else 15
        self.frames(count)
        out = self.root / 'review'
        report = encoder._encode(self.root, out, count)
        self.assertEqual(json.loads((out / 'encode.json').read_bytes()), report)
        self.assertEqual(report['clipWindow'], dict(startS=0, endS=count*4/60))
        for entry in report['clips']:
            self.assertLessEqual((out / entry['path']).stat().st_size, 2_000_000)
            self.assertEqual(entry['fps'], 60)
        records = (out / 'frames.jsonl').read_bytes().splitlines()
        self.assertEqual(len(records), count * 4)
        for i, passage in enumerate(('A1', 'A2', 'B1', 'B2')):
            for j in (0, count-1):
                row = json.loads(records[i*count+j])
                self.assertEqual(row['path'], f'frames/{passage}/{j+1:06}.png')
                self.assertEqual(row['pts'], i*count+j)
                self.assertEqual(row['pngSha256'], sha256((self.root / row['path']).read_bytes()).hexdigest())
        with self.assertRaises(ValueError):
            encoder._encode(self.root, out, count)
        with self.assertRaises(ValueError):
            encoder.inspect(out / 'clip.mp4', 'hevc', 'hvc1', count*4-1)
        print('synthetic', report['frames'], report['bytes'], report['fallbackBytes'], report['crf'])

    def test_gaps_and_extras(self):
        self.frames(3)
        path = self.root / 'frames/A2/000002.png'
        path.rename(path.with_suffix('.bak'))
        with self.assertRaises(ValueError):
            encoder.inventory(self.root, 3)
        path.with_suffix('.bak').unlink()
        with self.assertRaises(ValueError):
            encoder.inventory(self.root, 3)

    def test_bad_png(self):
        self.frames(1)
        (self.root / 'frames/B1/000001.png').write_bytes(b'not a PNG')
        with self.assertRaises(OSError):
            encoder._encode(self.root, self.root / 'invalid', 1)
        self.assertFalse((self.root / 'invalid').exists())


if __name__ == '__main__':
    unittest.main()
