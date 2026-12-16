"""Exercise the cold-run coordinator with mock sessions and in-memory rows."""
from contextlib import contextmanager
from hashlib import sha256
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import replay
from test_endpoint import Session
from test_observer import fixture


class Harness:
    def __init__(self, folder):
        self.folder = folder
        self.labels, self.closed = [], []
        self.movie = [[],['cross']] + [[] for _ in range(898)]
        self.graphs = {'A':'ab'*32,'B':'cd'*32}
        self.cues = {v:folder/(v+'.cue') for v in 'AB'}
        self.builds = dict(compatible=True, targets={})
        self.ram = {}
        for v in 'AB':
            ram,build,w,_,_ = fixture(v)
            self.ram[v] = ram
            self.builds[v] = dict(build,candidates=[w])
            self.builds['targets'][v] = w
        self.edit = lambda label, scan: None

    @contextmanager
    def cold(self, binary, cue, folder, graph):
        label = folder.name
        v = label[0]
        if (binary,cue,folder,graph) != (self.folder/'mcp',self.cues[v],self.folder/label,self.graphs[v]):
            raise AssertionError('wrong launch')
        self.labels.append(label)
        call = Session()
        call.who.update(launch='launch-'+label,cueGraph=graph)
        call.memory[2] = self.ram[v]
        call.label = label
        try:
            yield call
        finally:
            self.closed.append(label)

    def scan(self, call, *, buttons, out):
        if buttons != self.movie or out != self.folder/(call.label+'-frames'):
            raise AssertionError('wrong scan')
        tag = call.label[0]
        regs = call.row()
        rows = []
        for i,pad in enumerate([None]+buttons):
            mem = regs['mem'] if i >= 700 else '0'*64
            rgb = ('b' if i>=850 and tag=='B' else 'a')*64
            image = dict(rgb=rgb,width=350,height=240) if i else None
            rows.append(dict(frame=i,reg=regs['reg'],mem=mem,image=image,buttons=pad,
                             lastGameButtons=pad,pc=regs['pc'],game=None))
        result = dict(identity=dict(call.who),rows=rows,digestUntil=len(buttons),
                      mode='timeline',timelineStart=0)
        self.edit(call.label,result)
        return result

    def capture(self, call, who, row):
        if who != call.who:
            raise AssertionError('identity')
        return replay.endpoint.Snapshot(row['frame'],row['reg'],row['mem'],
                replay.frame_scan.combined(row['reg'],row['mem']),call.regs,tuple(map(bytes,call.memory)))

    def run(self):
        with patch.object(replay.session,'open_cold',self.cold), \
             patch.object(replay.frame_scan,'scan',self.scan), \
             patch.object(replay.endpoint,'capture',self.capture):
            return replay.run(self.folder/'mcp',self.folder,self.movie,self.builds,self.cues,self.graphs)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent
        self.files = {}

        @contextmanager
        def output(path,mode):
            self.assertEqual(mode,'xb')
            self.assertEqual(path.parent,self.folder)
            with io.BytesIO() as stream:
                yield stream
                self.files[path.name] = stream.getvalue()

        self.enterContext(patch.object(Path,'open',output))

    def test_four_cold_launches(self):
        h = Harness(self.folder)
        summary = json.loads(json.dumps(h.run()))
        self.assertEqual(h.labels,['A1','A2','B1','B2'])
        self.assertEqual(h.closed,h.labels)
        self.assertFalse(summary['qualification'])
        self.assertEqual(summary['end'],900)
        self.assertEqual(summary['first'],dict(memory=700,state=700,image=850,registers=None))
        self.assertGreater(summary['diff']['changedBytes'],0)
        self.assertEqual(summary['game']['resultB'],186)
        self.assertFalse(summary['game']['restorationVerified'])
        for label,item in summary['launches'].items():
            raw = self.files[item['rowsFile']]
            self.assertEqual(sha256(raw).hexdigest(),item['rowsSha256'])
            rows = json.loads(raw)
            self.assertEqual([row['buttons'] for row in rows[1:]],h.movie)
            self.assertEqual(rows[-1]['game']['tick'],[37])
            self.assertEqual(item['launch'],'launch-'+label)

    def test_invalid_media_or_movie_before_launch(self):
        for change in (lambda h:h.graphs.update(B=h.graphs['A']),
                       lambda h:h.builds.update(compatible=False),
                       lambda h:h.movie.clear(),lambda h:h.movie.append(['up','up'])):
            h = Harness(self.folder)
            change(h)
            with self.assertRaises(ValueError):
                h.run()
            self.assertFalse(h.labels)

    def test_reject_binding_and_gaps(self):
        for edit in (lambda s:s['identity'].update(cueGraph='ff'*32),
                     lambda s:s.update(digestUntil=2),lambda s:s['rows'].pop(3),
                     lambda s:s['rows'][7].update(mem=None),
                     lambda s:s['rows'][5].update(image=None),
                     lambda s:s['rows'][10].update(buttons=['cross'])):
            h = Harness(self.folder)
            h.edit = lambda label,s: edit(s)
            with self.assertRaises(ValueError):
                h.run()
            self.assertEqual(h.closed,['A1'])

    def test_repeat_launch_rejected(self):
        h = Harness(self.folder)
        h.edit = lambda label,s:s['identity'].update(launch='launch-A1')
        with self.assertRaisesRegex(ValueError,'reused launch'):
            h.run()
        self.assertEqual(h.closed,['A1','A2'])

    def test_reject_false_comparisons(self):
        for predicate,edit,reason in [
                (lambda l:l=='B2',lambda rows:rows[13].update(mem='f'*64),'unstable repeat'),
                (lambda l:l[0]=='B',lambda rows:rows[0].update(mem='f'*64),'cold state'),
                (lambda l:l[0]=='B',lambda rows:rows[-1]['image'].update(rgb='a'*64),'unchanged rgb')]:
            h = Harness(self.folder)
            h.edit = lambda label,s: edit(s['rows']) if predicate(label) else None
            with self.assertRaisesRegex(ValueError,reason):
                h.run()
            self.assertEqual(h.closed,h.labels)

    def test_close_on_observer_failure(self):
        h = Harness(self.folder)
        h.ram['A'][0x20028] ^= 1
        with self.assertRaisesRegex(ValueError,'HarnessSceneComponent'):
            h.run()
        self.assertEqual(h.closed,['A1'])
        self.assertFalse(self.files)
