import copy
from hashlib import sha256
import unittest

import residency as r
from test_execution import Fake, ENTRY, SITE, SLL, RETURN


WORDS = [SLL, 0x00441021, 0x24420001]
CODE = bytes(SITE-ENTRY) + b''.join(x.to_bytes(4,'little') for x in WORDS)
SECTION = CODE + bytes(65536)
W = dict(member='MOD00001.BIN',symbol='PresentCode',entry=ENTRY,site=SITE,opcode=SLL,
         words=[f'{v:08x}' for v in WORDS],functionSha256=sha256(CODE).hexdigest(),gain=3,shift=1,
         tickRegister='g0.a0',shiftRegister='g0.v0',addSite=SITE+4,revisionSite=SITE+8,
         resultPc=SITE+12,resultRegister='g0.v0')
SEC = dict(address=ENTRY,bytes=len(SECTION),sha256=sha256(SECTION).hexdigest(),executable=True)
BUILD = dict(version='A',media={'helengine_ps1.bin':'a'*64},candidates=[W],
             images=[dict(member=W['member'],elfSha256='b'*64,sections={'.text':SEC},
                          symbols=[dict(name=W['symbol'],address=ENTRY,bytes=len(CODE),sha256=W['functionSha256'])])])


class Disc(Fake):
    def __init__(self):
        super().__init__()
        self.s['frame'] = 0
        self.s['native_control'].update(context='frame_boundary',completed_frames=0)
        self.code = {SITE+i*4:w for i,w in enumerate(WORDS)}
        self.values = [144,216,217]
        self.steps_on_disc = []
        self.replaced = False
        self.transient = False

    def reply(self, name, args):
        frame = self.s['frame']
        if name == 'debug':
            if args['operation'] == 'describe':
                return dict(capability_revision=self.s['capability_revision'])
            self.pad = args['arguments']['buttons']
            return dict(status='ok', applied_buttons=self.pad)
        if name == 'step' and args['unit']=='frames':
            n = args['count']
            self.steps_on_disc.append((n,self.pad))
            self.s['frame'] += n
            self.s['native_control']['completed_frames'] += n
            return dict(status='completed', state='frozen', unit='frames', count=n, requested=n, frame=frame+n)
        if name == 'pause':
            return dict(state='frozen')
        if name == 'resume':
            self.s['native_control']['context'] = 'cpu_callback'
        if name == 'read_memory_batch':
            req, = args['ranges']
            if req['length'] != 4:
                image = bytearray(SECTION)
                # Before F2 even the function differs, at F2 only the tail of .text differs.
                if frame < 2:
                    image[3] = 1
                if frame < 3 or (self.transient and frame == 4) or (self.replaced and self.next_id):
                    image[-1] = 1
                pos = req['address'] + 0x80000000 - ENTRY
                data = image[pos:pos+req['length']]
                result = super().reply(name,args)
                result.update(total_bytes=len(data),reads=[dict(req,index=0,hex=data.hex())])
                return result
        return super().reply(name,args)


class Residency(unittest.TestCase):
    def setUp(self):
        self.fake = Disc()
        self.kw = dict(build=BUILD,witness=W,cue_graph=r.identity(self.fake.s)['cueGraph'],stop=6)

    def test_full(self):
        result = r.locate(self.fake,**self.kw)
        self.assertEqual(result['firstFrame'],3)
        self.assertEqual(result['confirmedFrame'],4)
        self.assertEqual(result['observations'][2]['function'],W['functionSha256'])
        self.assertFalse(result['observations'][2]['resident'])
        self.assertEqual(self.fake.next_id,0)
        proof = r.observe_loaded(self.fake,build=BUILD,witness=W,discovery=result)
        self.assertEqual(proof['gainTrace']['result'],217)
        self.assertEqual(proof['residency'][-1]['pc'],RETURN)

    def test_stride(self):
        result = r.locate(self.fake,**self.kw,stride=4,buttons=[[],[],['cross'],[],[],[],[]])
        self.assertIsNone(result['firstFrame'])
        self.assertEqual(result['interval'],[1,4])
        self.assertEqual(self.fake.steps_on_disc,[(2,[]),(1,['cross']),(1,[]),(1,[])])

    def test_replaced_at_hit(self):
        result = r.locate(self.fake,**self.kw)
        self.fake.replaced = True
        with self.assertRaisesRegex(ValueError,'replaced overlay'):
            r.observe_loaded(self.fake,build=BUILD,witness=W,discovery=result)
        self.assertFalse(self.fake.active)
        self.assertEqual(self.fake.steps,0)

    def test_transient(self):
        self.fake.transient = True
        result = r.locate(self.fake,**self.kw)
        self.assertFalse(result['confirmed'])
        with self.assertRaisesRegex(ValueError,'unconfirmed'):
            r.observe_loaded(self.fake,build=BUILD,witness=W,discovery=result)

    def test_absent(self):
        self.kw['stop'] = 2
        self.assertFalse(r.locate(self.fake,**self.kw)['confirmed'])

    def test_epoch(self):
        def mix(name,payload):
            if name=='read_memory_batch' and payload['reads'][0]['address'] >= ENTRY-0x80000000+65536:
                payload['boundary']['stop_epoch'] = 'other'
        self.fake.mutate = mix
        with self.assertRaisesRegex(ValueError,'mixed epochs'):
            r.locate(self.fake,**self.kw)

    def test_identical_overlay(self):
        other = copy.deepcopy(BUILD)
        other['images'].append(dict(member='BOOT.EXE',sections={'.text':SEC}))
        with self.assertRaisesRegex(ValueError,'indistinguishable'):
            r.target(other,W)
