"""Preflight integration. Never start an emulator from this suite."""
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import code_rerun as command


class Driver(unittest.TestCase):
    def test_invalid_movie_fails_before_preparation(self):
        with patch.object(command, 'prepare') as prepare:
            for movie in ([], [None], ['cross'], [['cross', 'cross']], [[1]], [['']]):
                with self.subTest(movie=movie), self.assertRaises(ValueError):
                    command.execute(command.DEFAULT, Path(__file__).resolve(), movie)
            prepare.assert_not_called()

    def test_tree_change_aborts_before_conversion(self):
        with patch.object(command.sources, 'verify_sources', return_value={'treeSha256': {}}), \
                patch.object(command.disc, 'prepare') as convert, self.assertRaises(ValueError):
            command.prepare(command.DEFAULT, Path('.'))
        convert.assert_not_called()

    @unittest.skipUnless((command.DEFAULT/'code-loop/evidence/A').is_dir(), 'requires Windows builds')
    def test_real_preflight_only(self):
        with patch.object(command.replay, 'run') as run:
            report = command.execute(command.DEFAULT)
            run.assert_not_called()
        out = Path(report['directory'])
        self.assertEqual(out.parent, command.disc.sweet_root())
        self.addCleanup(shutil.rmtree, out)
        self.assertFalse(report['emulatorRun'])
        self.assertFalse(report['qualification'])
        self.assertEqual(report['cueGraphs'], command.GRAPHS)
        self.assertEqual([change['offset'] for change in report['changes']], [329500, 329660])
        self.assertEqual(json.loads((out/'result.json').read_bytes()), report)
        self.assertEqual(report['preflightSha256'],
                         command.sha256((out/'preflight.json').read_bytes()).hexdigest())


if __name__ == '__main__':
    unittest.main()
