"""Use a caller-verified Sweet Storage lease for all generated disc images."""
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

HERE = Path(__file__).resolve().parent
saved_path = sys.path[:]
try:
    sys.path[:0] = [str(HERE), str(HERE.parents[1] / "hardware-profiles")]
    import disc
    from experiment import media_digest
finally:
    sys.path[:] = saved_path

EVIDENCE = Path(os.environ.get("PS1_CODE_PAIR", HERE.parents[4] / "builds/helengine-ps1/code-loop/evidence"))
# Historical to2352.py output for the reviewed 472-sector pair (LF cue).
PINS = {
    "A": ("54020226d8d1dc44ea5912d8451b6feba05ea05e2478b1b2172ea6b3752c2ebd",
          "4d87a044822d3221666ff9cbd53b8e2bc04955911ec3e28aa6107f31ba4518ec",
          "13bf797470b58b41be42485a9a90aaf34507771f6d96586c9310769838ec22e8"),
    "B": ("e3bb2917e636bba00b64a202ff74d00cee4a3de6686abb4cdd7e92821d218c2e",
          "01e25a1991c0891876399dadcac2dbbe19ce495a886431850cabefb8a13f1855",
          "3fed4ca36d10e3d259039d6f76d3cfed4629c127de17f8147e095728b371304c"),
}


class Sector(unittest.TestCase):
    def test_address_and_reference(self):
        data = bytes(range(256))*8
        final = disc.sector(4349, data)
        self.assertEqual(final[12:16], b"\x00\x59\x74\x02")
        self.assertEqual(sha256(final).hexdigest(),
                         "316833de5e508a8f36c0ba934573d9e99b6573a99012b9634ad94bfe191a6f78")
        self.assertEqual(disc.sector(4350, data)[12:16], b"\x01\x00\x00\x02")
        with self.assertRaises(ValueError):
            disc.sector(0, data[:-1])


@unittest.skipUnless(os.getenv("HELWORKS_SWEET_TEMP"), "set a verified Sweet Storage lease")
class Disc(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=disc.sweet_root())
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.source = self.work / "source"
        self.source.mkdir()
        (self.source / disc.CUE).write_bytes(disc.SOURCE.replace(b"\n", b"\r\n"))
        (self.source / disc.BIN).write_bytes(bytes(range(256))*16)

    @unittest.skipUnless(all((EVIDENCE / k).is_dir() for k in PINS), "set PS1_CODE_PAIR to reviewed A/B")
    def test_real_pair_and_mcp_identity(self):
        for key, (original, converted, graph) in PINS.items():
            with self.subTest(build=key):
                source = EVIDENCE / key
                user = (source / disc.BIN).read_bytes()
                self.assertEqual(sha256(user).hexdigest(), original)
                cue = disc.prepare(source, self.work / key)
                self.assertEqual(cue, self.work / key / disc.CUE)
                self.assertTrue(cue.is_absolute())
                raw = cue.with_suffix(".bin").read_bytes()
                self.assertEqual(len(raw), 472*2352)
                self.assertEqual(sha256(raw).hexdigest(), converted)
                self.assertEqual(b"".join(raw[i+24:i+2072] for i in range(0,len(raw),2352)), user)
                self.assertEqual(media_digest("ps1", cue), graph)
                self.assertEqual((source / disc.BIN).read_bytes(), user)

    def test_tampering(self):
        cue = disc.prepare(self.source, self.work / "raw")
        track = cue.with_suffix(".bin")
        raw = track.read_bytes()
        for offset, reason in ((0,"framing"),(12,"framing"),(20,"framing"),(24,"user data"),
                               (2072,"EDC"),(2076,"ECC P"),(2248,"ECC Q"),(4703,"ECC Q")):
            with self.subTest(offset=offset):
                bad = bytearray(raw)
                bad[offset] ^= 1
                track.write_bytes(bad)
                with self.assertRaisesRegex(ValueError, reason):
                    disc.verify(self.source, cue)
        for bad in (raw[:-1], raw + b"\x00"):
            track.write_bytes(bad)
            with self.assertRaises(ValueError):
                disc.verify(self.source, cue)

    def test_invalid_inputs_and_no_overwrite(self):
        for path in (Path("raw"), HERE / "raw", self.work / ".." / "raw"):
            with self.assertRaises(ValueError):
                disc.prepare(self.source, path)
        with self.assertRaises(FileExistsError):
            disc.prepare(self.source, self.work)
        out = self.work / "new"
        (self.source / disc.CUE).write_bytes(disc.RAW)
        with self.assertRaises(ValueError):
            disc.prepare(self.source, out)
        (self.source / disc.CUE).write_bytes(disc.SOURCE)
        (self.source / disc.BIN).write_bytes(b"x")
        with self.assertRaises(ValueError):
            disc.prepare(self.source, out)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
