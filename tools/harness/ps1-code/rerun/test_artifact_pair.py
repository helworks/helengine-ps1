"""Read only the local Windows builds. Negative cases change private in-memory copies."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    import artifact_pair as pair
    sys.path.insert(0, str(HERE.parent / "symbols"))
    try:
        import runtime
    finally:
        sys.path.pop(0)
finally:
    sys.path.pop(0)

BUILD = HERE.parents[4] / "builds/helengine-ps1"
EVIDENCE = Path(os.getenv("PS1_CODE_PAIR", BUILD / "code-loop/evidence"))
A = EVIDENCE / "A"
B = EVIDENCE / "B"
READ = Path.read_bytes


def _mutate(raw, pos):
    """Flip one byte without writing anything or changing the object under test."""
    return raw[:pos] + bytes([raw[pos] ^ 1]) + raw[pos+1:]


class PairTests(unittest.TestCase):
    """Exercise current binary evidence and controlled faults without a game process."""

    def test_missing_build_rejected(self):
        report = pair.verify_pair(HERE, HERE)
        self.assertFalse(report["compatible"])
        self.assertIn("A:", report["reason"])
        self.assertIn("B:", report["reason"])

    @unittest.skipUnless(A.is_dir() and B.is_dir(), "set PS1_CODE_PAIR to reviewed evidence")
    def test_windows_pair(self):
        report = pair.verify_pair(A / pair.DISC, B / pair.EXE)
        self.assertTrue(report["compatible"], report["reason"])
        self.assertFalse(report["qualification"])
        self.assertIsNone(report["reason"])
        self.assertEqual([d["pc"] for d in report["changes"]], [0x8004b71c, 0x8004b7bc])
        self.assertEqual([d["offset"] for d in report["changes"]], [329500, 329660])
        self.assertEqual(report["A"]["memory"], report["B"]["memory"])
        self.assertEqual(report["A"]["memory"]["bss"], [0x800e6800, 0x80105194])
        self.assertEqual(report["A"]["memory"]["presentCode"], [0x8004b6e0, 0x8004ba28])
        for version, gain in {"A": 3, "B": 5}.items():
            build = report[version]
            self.assertEqual(len(build["media"]), 7)
            self.assertEqual(build["source"]["codeGain"], gain)
            self.assertEqual(build["candidates"][0], report["targets"][version])
            self.assertEqual(build["candidates"][0]["gain"], gain)
            # An offline image of the load interval exercises the existing symbol reader.
            lo, hi = build["memory"]["load"]
            image = bytearray(2**21)
            image[lo-0x80000000:hi-0x80000000] = READ(EVIDENCE / version / pair.EXE)[2048:]
            routine = runtime.active_function(image, build, report["targets"][version])
            self.assertEqual(routine["code_sha256"], report["targets"][version]["functionSha256"])
            self.assertEqual(runtime.frame_diagnostics(image, build)["completedFrames"], 0)
            other = report["targets"]["B" if version == "A" else "A"]
            with self.assertRaises(ValueError):
                runtime.active_function(image, build, other)
        self.assertEqual(json.loads(json.dumps(report)), report)

    @unittest.skipUnless((BUILD/"link-baseA").exists() and (BUILD/"link-editB").exists(),
                         "native build trees unavailable")
    def test_link_directories(self):
        report = pair.verify_pair(BUILD / "link-baseA", BUILD / "link-editB")
        self.assertTrue(report["compatible"], report["reason"])

    @unittest.skipUnless(A.is_dir() and B.is_dir(), "set PS1_CODE_PAIR to reviewed evidence")
    def test_wrong_order_duplicates_and_excess(self):
        for left, right in [(A, A), (B, A), (B, B)]:
            result = pair.verify_pair(left, right)
            self.assertFalse(result["compatible"])
            self.assertIn("disc delta", result["reason"])
        bad = _mutate(READ(B / pair.DISC), 37)
        with patch.object(Path, "read_bytes", lambda p: bad if p == B / pair.DISC else READ(p)):
            result = pair.verify_pair(A, B)
        self.assertFalse(result["compatible"])
        self.assertEqual(result["changedByteCount"], 3)
        self.assertEqual(result["changes"][0]["offset"], 37)
        self.assertEqual(result["B"]["media"][pair.DISC], pair.digest(bad))
        self.assertNotIn("targets", result)

    @unittest.skipUnless(A.is_dir() and B.is_dir(), "set PS1_CODE_PAIR to reviewed evidence")
    def test_linker_intervals(self):
        text = READ(A / pair.MAP)
        for old, new, reason in [
            (b"0x801f0000", b"0x801fff80", "stack map"),
            (b"0x80105194", b"0x80105190", "intervals"),
            (b"0x8004b6e0", b"0x8004b6e4", "PresentCode"),
            (b"0x800d4b80", b"0x800d4b84", "map/ELF"),
        ]:
            with self.subTest(reason=reason):
                bad = text.replace(old, new)
                self.assertNotEqual(pair.digest(text), pair.digest(bad))
                with patch.object(Path, "read_bytes", lambda p: bad if p.name == pair.MAP else READ(p)):
                    result = pair.verify_pair(A, B)
                self.assertFalse(result["compatible"])
                self.assertIn(reason, result["reason"])

    @unittest.skipUnless(A.is_dir() and B.is_dir(), "set PS1_CODE_PAIR to reviewed evidence")
    def test_swapped_exe_map_and_unloaded_debug_bytes(self):
        for file, pos, why in [(pair.EXE, 16, "BOOT.EXE"), (pair.MAP, 1024, "linker maps"),
                               (pair.ELF, 5018416, "reviewed artifact")]:
            with self.subTest(file=file):
                altered = _mutate(READ(B / file), pos)
                with patch.object(Path, "read_bytes", lambda p: altered if p == B / file else READ(p)):
                    result = pair.verify_pair(A, B)
                self.assertFalse(result["compatible"])
                self.assertIn(why, result["reason"])


if __name__ == "__main__":
    unittest.main()
