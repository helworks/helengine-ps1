"""Synthetic comparisons without opening any PS1 generation."""
import unittest
from pathlib import Path
from unittest.mock import patch

import headless
from test_observer import fixture


def samples():
    rows = {}
    for label in headless.LABELS:
        variant = label[0]
        ram, build, target, _, _ = fixture(variant)
        g = headless.game_state(ram,build,target)
        rows[label] = dict(label=label, launch='test-'+label, qualification=False,
                           preflight=headless.INPUT, cueGraph=variant, first=dict(frame=0),
                           last=dict(frame=900,mem='mem'+variant,vram='gpu'+variant,combined=variant),
                           game=g, nextTick=38, nextResult=1+38*g['gain'],
                           refusals={k:dict(source='local_preflight', reason=reason, dispatched=False,
                                            before=variant,after=variant)
                                     for k,reason in headless.REFUSALS.items()})
    return rows


class HeadlessTests(unittest.TestCase):
    def test_summary(self):
        result = headless.compare(samples())
        self.assertFalse(result['qualification'])
        self.assertEqual(result['results'], [112,186])
        self.assertEqual(result['nextResults'], [115,191])

    def test_distinct_sessions_and_repeatability(self):
        for key, value in [('launch','test-A1'),('nextTick',39),('nextResult',112),
                           ('qualification',True),('preflight','unbound'),('cueGraph','other')]:
            with self.subTest(key=key):
                rows = samples()
                rows['A2'][key] = value
                self.assertRaises(ValueError,headless.compare,rows)

    def test_endpoint_forgery(self):
        for key, value in [('mem','memA'),('vram','gpuA'),('frame',899)]:
            with self.subTest(key=key):
                rows = samples()
                for label in ('B1','B2'):
                    rows[label]['last'][key] = value
                self.assertRaises(ValueError,headless.compare,rows)

    def test_stale_hud(self):
        ram,build,target,_,_ = fixture('A')
        ram[0x30007] = ord('0')
        self.assertFalse(headless.game_state(ram,build,target)['hudMatches'])

    def test_changed_state_or_dispatched(self):
        for change in (dict(after='different'),dict(dispatched=True),dict(source='server')):
            rows = samples()
            rows['B2']['refusals']['foreign'].update(change)
            self.assertRaises(ValueError,headless.compare,rows)

    def test_local_controls(self):
        p = Path('candidate.cue')
        def reason(frame=900, active='a'):
            return headless.preflight(p,frame,900,active,'graph','b')
        for frame in [901,True,-1]:
            self.assertEqual(reason(frame),'invalid_target')
        with patch.object(Path,'is_file',return_value=False):
            self.assertEqual(reason(),'unreadable_image')
        with patch.object(Path,'is_file',return_value=True),patch.object(headless.os,'access',return_value=True), \
             patch.object(Path,'is_symlink',return_value=False), \
             patch.object(headless.session,'media_digest',return_value='graph') as digest:
            self.assertEqual(reason(),'ready')
            self.assertEqual(reason(active='b'),'unchanged_code')
            digest.return_value = 'unexpected'
            self.assertEqual(reason(),'media_changed')
            digest.side_effect = ValueError()
            self.assertEqual(reason(),'invalid_platform_or_format')
