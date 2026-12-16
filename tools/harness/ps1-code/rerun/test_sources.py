"""Tests use read-only local Demo Disc assets and the caller's Sweet Storage lease."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import sources

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'iteration'))
try:
    from storage_paths import leased_root
finally:
    sys.path.pop(0)

BUILDS = Path(__file__).resolve().parents[5] / 'builds/helengine-ps1'
ORIGINAL = BUILDS / 'code-iteration/game'
CHANGED = BUILDS / 'code-loop/game'


@unittest.skipUnless(ORIGINAL.is_dir() and CHANGED.is_dir(), 'requires isolated Demo Disc A/B')
class FrozenCopies(unittest.TestCase):
    def test_real_pair(self):
        proof = sources.verify_sources(ORIGINAL, CHANGED)
        self.assertEqual(proof['fileCount'], 4316)
        self.assertEqual(proof['byteOffset'], 526)
        self.assertEqual(proof['changedPath'], sources.CHANGED)
        self.assertEqual(proof['generatedMetadata'], [])
        self.assertEqual(proof['treeSha256'], {
            'A': 'e4387d4a0a6eee423d3b6560c411a48a3330cbe487e3c43815c97b23624311a4',
            'B': 'e721e943aa6fb99284ee0f2e82e5b5b15663cb4605db06286c9f10c6ebd57120'})


class SourceDelta(unittest.TestCase):
    def setUp(self):
        base = next((p for p in (ORIGINAL, Path('C:/dev/helprojs/demodisc'))
                     if all((p / k).is_file() for k in sources.PINNED)), None)
        if base is None:
            self.skipTest('requires Demo Disc Harness inputs')
        scratch = TemporaryDirectory(dir=leased_root())
        self.addCleanup(scratch.cleanup)
        self.a, self.b = (Path(scratch.name) / version for version in 'AB')
        for root, digit in ((self.a, b'3'), (self.b, b'5')):
            for folder in sources.DIRECTORIES:
                (root / folder).mkdir(parents=True)
            (root / sources.PROJECT).write_bytes(b'project')
            for key in sources.PINNED:
                target = root / key
                target.parent.mkdir(parents=True, exist_ok=True)
                data = (base / key).read_bytes()
                if key == sources.CHANGED:
                    data = data[:526] + digit + data[527:]
                target.write_bytes(data)
            (root / 'assets/test.hmeta').write_bytes(b'original')

    def test_only_runtime_cache_excluded(self):
        (self.b / 'cache').mkdir()
        (self.b / 'cache/output').write_bytes(b'generated')
        proof = sources.verify_sources(self.a, self.b)
        self.assertEqual([proof['sources'][key]['codeGain'] for key in 'AB'], [3, 5])
        self.assertEqual(proof['sources']['B']['scenario'], 6)
        self.assertEqual(proof['fileCount'], 5)
        self.assertRaises(ValueError, sources.verify_sources, self.b, self.a)
        self.assertRaises(ValueError, sources.verify_sources, self.a, self.a)

    def test_pinned_inputs_even_when_both_changed(self):
        for key in sources.PINNED:
            with self.subTest(path=key):
                saved = {root / key: (root / key).read_bytes() for root in (self.a, self.b)}
                for path, data in saved.items():
                    path.write_bytes(data + b' ')
                self.assertRaises(ValueError, sources.verify_sources, self.a, self.b)
                for path, data in saved.items():
                    path.write_bytes(data)

    def test_metadata_project_additions_and_deletions(self):
        for key in ('assets/test.hmeta', sources.PROJECT, 'extra.cs', 'assets/.generated-build/code',
                    'assets/cache/file', 'settings/scene', 'tools/tool', 'helenui/ui', 'platforms/ps1'):
            with self.subTest(path=key):
                path = self.b / key
                existing = path.read_bytes() if path.exists() else None
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b'changed')
                self.assertRaises(ValueError, sources.verify_sources, self.a, self.b)
                if existing is not None:
                    path.write_bytes(existing)
                else:
                    path.unlink()
                    if path.parent.name in ('.generated-build', 'cache'):
                        path.parent.rmdir()
        (self.a / 'assets/test.hmeta').unlink()
        self.assertRaises(ValueError, sources.verify_sources, self.a, self.b)


if __name__ == '__main__':
    unittest.main()
