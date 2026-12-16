"""Compare incremental gameplay media with the independent rerun verifier."""
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fast_disc
from fast_disc import DiscConverter, disc


class ParityTests(unittest.TestCase):
    def test_batch_matches_scalar(self):
        rng = random.Random(123)
        users = [bytes(2048), bytes(range(256))*8, b"\xff"*2048]
        users.extend(rng.randbytes(2048) for _ in range(20))
        expected = [disc.sector(0, user)[2072:] for user in users]
        self.assertEqual(fast_disc._tails(users), expected)
        with patch.object(fast_disc, "np", None):
            self.assertEqual(fast_disc._tails(users), expected)


@unittest.skipUnless(os.getenv("HELWORKS_SWEET_TEMP"), "set a verified Sweet Storage lease")
class ConversionTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=disc.sweet_root())
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / disc.CUE).write_bytes(disc.SOURCE.replace(b"\n", b"\r\n"))
        self.track = self.source / disc.BIN
        self.converter = DiscConverter()

    def test_reuse_across_moves_edits_and_resize(self):
        a, b, c, d = (bytes([i])*2048 for i in range(4))
        with patch.object(fast_disc, "_tails", wraps=fast_disc._tails) as encode:
            for step, (image, missing) in enumerate([
                (a+b+c+a, [a, b, c]), (c+b+a, []), (d+c+c, [d]), (a+c, [a]),
            ]):
                encode.reset_mock()
                self.track.write_bytes(image)
                cue = self.converter.prepare(self.source, self.root / str(step))
                if missing:
                    encode.assert_called_once_with(missing)
                else:
                    encode.assert_not_called()
                disc.verify(self.source, cue)
                self.assertEqual(self.track.read_bytes(), image)

    def test_invalid_media_and_output(self):
        out = self.root / "raw"
        for data in (b"", bytes(2049)):
            self.track.write_bytes(data)
            with self.assertRaises(ValueError):
                self.converter.prepare(self.source, out)
        self.track.write_bytes(bytes(2048))
        for path in (Path("raw"), self.root / ".." / "raw", disc.sweet_root()):
            with self.assertRaises(ValueError):
                self.converter.prepare(self.source, path)
        with self.assertRaises(FileExistsError):
            self.converter.prepare(self.source, self.source)
        (self.source / disc.CUE).write_bytes(disc.RAW)
        with self.assertRaises(ValueError):
            self.converter.prepare(self.source, out)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
