import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import local_rerun as replay


class LocalReplayTests(unittest.TestCase):
    def setUp(self):
        self.observation = dict(
            initial=dict(frame=0, system='psx', state='frozen'),
            final=dict(frame=900, system='psx', state='frozen'),
            state={f'g{i}':i for i in range(117)}, ram_sha256='a'*64, tick=None, hud=['RESULT 112'],
            result=112, dense=dict(frame=900,memory_sha256='b'*64,image=dict(width=350,height=240,rgb='c'*64)),
            launch_s=0.1, step_s=1.5, read_s=0.05, elapsed_s=2.0)

    def test_requires_cold_frozen_observations_and_pixels(self):
        point = replay.LocalRerun.endpoint(self.observation, 900)
        self.assertEqual(point['result'],112)
        for key, value in [('initial',dict(self.observation['initial'],frame=1)),
                           ('final',dict(self.observation['final'],state='running')),
                           ('dense',None),('dense',dict(self.observation['dense'],image=None)),
                           ('state',{})]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                replay.LocalRerun.endpoint({**self.observation,key:value},900)

    def test_ram_preview_only_preloads_the_small_single_track_image(self):
        runner = replay.LocalRerun.__new__(replay.LocalRerun)
        runner.cmd = ['wsl.exe','--exec','env','HELWORKS_SWEET_TEMP=lease','python3']
        runner.ram_preview = True
        with TemporaryDirectory() as temp, patch.object(replay,'wsl',str):
            home = Path(temp)/'home with spaces'
            cue = Path(temp)/'helengine_ps1.cue'
            cue.write_text('FILE "helengine_ps1.bin" BINARY\n TRACK 01 MODE2/2352\n  INDEX 01 00:00:00\n')
            track = cue.with_suffix('.bin')
            track.write_bytes(b'disc')
            args = runner.command(cue,home)
            self.assertIn('unshare',args)
            self.assertEqual(args[-3:],['--home',str(home),'--cache-disc'])
            with track.open('wb') as stream:
                stream.truncate(16*1024*1024+1)
            with self.assertRaisesRegex(ValueError,'small single-track'):
                runner.command(cue,home)
            track.write_bytes(b'disc')
            cue.write_text('FILE "another.bin" BINARY\n')
            with self.assertRaisesRegex(ValueError,'small single-track'):
                runner.command(cue,home)

    def test_refuses_modified_disc_or_divergent_cold_rerun(self):
        with TemporaryDirectory() as tmp:
            cue = Path(tmp)/'demo.cue'
            track = cue.with_suffix('.bin')
            track.write_bytes(b'original')
            digest = replay.sha(track)
            runner = replay.LocalRerun.__new__(replay.LocalRerun)
            runner.cmd, runner.identity, runner.observed = [], {}, {}
            runner.lease, runner.frames = tmp, 900
            with patch.object(replay, 'wsl', str), patch.object(replay.subprocess,'run') as run:
                run.return_value = SimpleNamespace(stdout=json.dumps(self.observation))
                runner.measure(cue,digest)
                self.observation['state']['g1'] += 1
                run.return_value.stdout = json.dumps(self.observation)
                with self.assertRaisesRegex(ValueError,'non-repeatable'):
                    runner.measure(cue,digest)
                track.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'changed before'):
                    runner.measure(cue,digest)
                self.assertEqual(run.call_count,2)
