"""Exercise the live policy guard without launching a guest or recording video."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from capture import Capture, MENU, digest
from audit_events import verify_point


class LoggedCommands(unittest.TestCase):
    def test_step_starts_before_captured_frame(self):
        raw = dict(label='A2',generation='test')
        step = dict(frame=2700,frameAfter=2701,frames=1,buttons=['cross'],tEnd=100.016666667)
        point = dict(runId='trial',raw=raw,event=dict(id='e4',t=100,type='step',**step))
        args = (4,'trial',raw,'step',2701)
        self.assertEqual(verify_point(point,*args,**step),'e4')
        for change in (dict(frame=2701),dict(t=100.016666667),dict(buttons=[])):
            with self.assertRaisesRegex(ValueError,'wrong event'):
                verify_point(dict(point,event=point['event']|change),*args,**step)
        with self.assertRaisesRegex(ValueError,'wrong raw'):
            verify_point(dict(point,raw=dict(raw,generation='other')),*args,**step)


@unittest.skipUnless(os.getenv('HELWORKS_SWEET_TEMP'), 'requires Sweet Storage')
class LiveChecks(unittest.TestCase):
    def setUp(self):
        root = Path(os.environ['HELWORKS_SWEET_TEMP']).resolve(strict=True)
        self.assertEqual(root.parent,Path('C:/sweet-temp'))
        tmp = TemporaryDirectory(dir=root)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.session = SimpleNamespace(out=self.folder,recording=None)
        self.capture = Capture(self.session,MENU)
        self.capture.label = 'A1'
        self.capture.f = 3300
        self.capture.launch = 'test-generation'
        self.capture.graph = 'a'*64

    def test_policy_frozen_before_events_and_no_reuse(self):
        start = json.loads((self.folder/'start.json').read_bytes())
        self.assertEqual(start['policySha256'],digest(Path(__file__).with_name('policy-v1.json')))
        self.assertEqual(self.capture.path.stat().st_size,0)
        with self.assertRaises(FileExistsError):
            Capture(self.session,MENU)
        with self.assertRaisesRegex(ValueError,'unreviewed'):
            Capture(self.session,'a'*64)

    def test_unobserved_or_mutating_refusal_cannot_pass(self):
        c = self.capture
        c.required = ['reject.invalid_target']
        c.status(dict(frame=3300))
        c.pending = 'invalid_target'
        self.assertEqual(c.checks,[])
        with self.assertRaisesRegex(ValueError,'failed policy'):
            c.status(dict(frame=3301))
        self.assertFalse(json.loads(c.path.read_bytes())['event']['ok'])

    def test_order_is_enforced_even_on_positive_result(self):
        c = self.capture
        with self.assertRaisesRegex(ValueError,'failed policy'):
            c.result(dict(tick=45,result=136,gain=3,hudMatches=True))

    def test_generation_and_recording_bound_to_frozen_result(self):
        c = self.capture
        self.session.recording = 'c'*64
        c.required = ['A1.result']
        c.result(dict(tick=45,result=136,gain=3,hudMatches=True))
        item = json.loads(c.path.read_bytes())
        self.assertEqual(item['raw']['recordingId'],self.session.recording)
        self.assertEqual(item['raw']['generation'],c.launch)
        self.assertEqual(item['runId'],self.folder.name)
        self.assertEqual(item['event']['t'],round(3299/60,9))
        self.assertTrue(item['event']['ok'])


if __name__=='__main__':
    unittest.main()
