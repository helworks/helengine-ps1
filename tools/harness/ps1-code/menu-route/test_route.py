from pathlib import Path
import io
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from pilot import intervals, movie, headless
from mcp_route import CodeSession
import code_server


class RouteTests(TestCase):
    def test_server_lists_code_and_rejects_unknown_arguments_without_launch(self):
        controller = Mock(recording=None,guest=None)
        requests = [
            ('initialize',{}),('tools/list',{}),('tools/call',dict(name='code_status')),
            ('tools/call',dict(name='code_record',arguments={'binary':'other'})),
            ('tools/call',dict(name='code_rerun',arguments={}))]
        stdin = io.StringIO(''.join(json.dumps(dict(jsonrpc='2.0',id=i,method=m,params=p))+'\n'
                                    for i,(m,p) in enumerate(requests)))
        stdout = io.StringIO()
        code_server.serve(controller,[[]],stdin,stdout)
        replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual([r['id'] for r in replies],list(range(5)))
        self.assertEqual([t['name'] for t in replies[1]['result']['tools']],
                         ['code_record','code_status','code_rerun'])
        self.assertTrue(all(r['result']['isError'] for r in replies[2:]))
        controller.record.assert_not_called()
        controller.code_rerun.assert_not_called()

    def test_comparison_rejects_dropped_or_changed_inputs(self):
        row = dict(frame=0,buttons=None,lastGameInput='0x0000',lastGameButtons=[],appliedMask=None,
                   reg='r',mem='m',combined='s',image=None,game=None)
        stop = Mock(frame=1)
        reference = dict(rows=[row,dict(row,frame=1,buttons=[],appliedMask='0x0000')]),stop
        wrong = dict(rows=[row,dict(reference[0]['rows'][1],lastGameInput='0x4000')]),stop
        with self.assertRaisesRegex(ValueError,'input divergence'):
            code_server.compare(reference,wrong)
        with self.assertRaisesRegex(ValueError,'unequal prefix'):
            code_server.compare(reference,(dict(rows=[row]),stop))

    def test_input_ranges_are_one_based(self):
        rows = movie(15,[3,9],3)
        self.assertEqual(list(intervals(rows)),[(2,[]),(5,['cross']),(8,[]),(11,['cross']),(15,[])])
        rows[2].clear()
        self.assertEqual(rows[3],['cross'])
        for presses in ([1,9], [3,6], [3,13]):
            with self.assertRaises(ValueError):
                movie(15,presses,3)

    def test_bad_replacement_never_closes_active_generation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cue = root/'helengine_ps1.cue'
            cue.write_bytes(b'FILE "helengine_ps1.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
            cue.with_suffix('.bin').write_bytes(bytes(2352))
            digest = headless.session.media_digest('ps1',cue)
            controller = CodeSession.__new__(CodeSession)
            controller.recording = 'known'
            controller.movie = ((),)
            controller.media = {'A':(root/'A.cue',{},{}), 'B':(cue,dict(cueGraph=digest),{})}
            controller.close = Mock()
            controller._run = Mock()
            controller.out = root
            fake = root/'foreign.iso'
            fake.write_bytes(b'foreign')
            self.assertEqual(controller.check('known',cue,1),'B')
            for reason, args in [('unknown_recording',('other',cue,1)),
                                 ('invalid_target',('known',cue,True)),
                                 ('invalid_target',('known',cue,2)),
                                 ('unreadable_image',('known',root/'missing.cue',1)),
                                 ('unreviewed_media',('known',fake,1))]:
                with self.assertRaisesRegex(ValueError,reason):
                    controller.code_rerun(*args)
            (root/'recording.json').write_bytes(b'changed recording')
            with self.assertRaisesRegex(ValueError,'recording changed'):
                controller.code_rerun('known',cue,1)
            cue.with_suffix('.bin').write_bytes(b'different')
            with self.assertRaisesRegex(ValueError,'media_changed'):
                controller.code_rerun('known',cue,1)
            controller.close.assert_not_called()
            controller._run.assert_not_called()
