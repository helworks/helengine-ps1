"""Synthetic register transitions for the R5 PresentCode object offsets."""
from pathlib import Path
import sys
import unittest

import psx_execution as p
from test_execution import Fake, ENTRY

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'symbols'))
try:
    from mips import scheduled
finally:
    sys.path.pop(0)

OUTER = 0x80060000
CALLEE = 0x80070000
SITE, CALL, SLOT, RET, USE = [ENTRY+i for i in (0x3c,0x190,0x194,0x198,0x1a8)]


class Present(Fake):
    def __init__(self, gain):
        super().__init__()
        self.regs.update({'g0.ra':OUTER, 'g0.s4':CALLEE, 'g0.v0':72})
        self.route = [ENTRY, SITE, CALL, RET, USE, OUTER]
        shift = 1 if gain == 3 else 2
        self.gain = gain
        self.code = {SITE:0x00029040 if gain==3 else 0x00029080, SITE+4:0x02429021,
                     CALL:0x0280f809, SLOT:0x26520001, USE:0x02402825}
        self.w = dict(entry=ENTRY,site=SITE,opcode=self.code[SITE],tickRegister='g0.v0',
                      shift=shift,shiftRegister='g0.s2',gain=gain,mode='jalr-delay',
                      words=[f'{self.code[SITE]:08x}','02429021'],addSite=SITE+4,
                      callSite=CALL,callTarget=CALLEE,callOpcode=self.code[CALL],
                      revisionSite=SLOT,revisionOpcode=self.code[SLOT],resultRegister='g0.s2',
                      resultPc=RET,useSite=USE,useOpcode=self.code[USE])
        self.fault = None

    def at(self,pc):
        super().at(pc)
        if pc == SLOT:
            self.regs.update({'g0.ra': RET, 'g0.INBD':1, 'g0.NPC':CALLEE})
        if self.fault and self.fault[0] == pc:
            _, key, value = self.fault
            self.regs[key] = value

    def reply(self,name,args):
        if name != 'step':
            return super().reply(name,args)
        pc = self.regs['g0.PC']
        if pc == SITE:
            self.regs['g0.s2'] = 72*(self.gain-1)
        elif pc == SITE+4:
            self.regs['g0.s2'] += 72
        elif pc == SLOT:
            self.regs['g0.s2'] += 1
        elif pc == USE:
            self.regs['g0.a1'] = self.regs['g0.s2']
        elif pc != CALL:
            raise AssertionError(hex(pc))
        self.at(self.regs['g0.NPC'])
        self.steps += 1
        return dict(unit='instructions',count=1,requested=1,frame=self.s['frame'],
                    advances=[dict(count=1,requested=1,status='completed',unit='instructions')],
                    status='completed',state='frozen')

    def run(self):
        return p.observe(self,entry=ENTRY,site=SITE,opcode=self.w['opcode'],witness=self.w)


class PresentTests(unittest.TestCase):
    def test_extractor_contract(self):
        for gain in (3,5):
            fake = Present(gain)
            words = [0]*(0x348//4)
            for pc, op in fake.code.items():
                words[(pc-ENTRY)//4] = op
            for off, op in {0x2c:0x8c820044,0x34:0x8c420004,0x38:0x3c148007,0x58:0x26940000,
                            0x198:0x26e50000,0x19c:0x27a40028,0x1a0:0x02a0f809,0x1a4:0xa3a00044}.items():
                words[off//4] = op
            extracted, = scheduled(ENTRY,words,gain)
            self.assertEqual(extracted,fake.w)
            fake.w = extracted
            self.assertEqual(fake.run()['gainTrace']['result'],72*gain+1)

    def test_a_and_b(self):
        for gain, answer in [(3,217),(5,361)]:
            fake = Present(gain)
            execution = fake.run()
            trace = execution['gainTrace']
            self.assertEqual(trace['slot']['regs']['g0.s2'],answer-1)
            self.assertEqual(trace['callee']['regs']['g0.s2'],answer)
            self.assertEqual(trace['used']['regs']['g0.a1'],answer)
            self.assertEqual(trace['result'],answer)
            self.assertEqual([s['after']['pc'] for s in trace['steps']], [SITE+4,SITE+8,SLOT,CALLEE,USE+4])
            self.assertEqual(execution['returned']['pc'],OUTER)
            self.assertFalse(fake.active)

    def test_corrupt_execution(self):
        for fault in [(CALL,'g0.s2',0), (CALL,'g0.s4',CALLEE+4), (SLOT,'g0.NPC',SLOT+4),
                      (SLOT,'g0.INBD',0), (SLOT,'g0.ra',RET+4), (CALLEE,'g0.s2',216),
                      (RET,'g0.s2',0), (USE,'g0.sp',0), (USE+4,'g0.a1',0)]:
            fake = Present(3)
            fake.fault = fault
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                fake.run()
            self.assertFalse(fake.active)

    def test_wrong_revision(self):
        fake = Present(3)
        fake.code[SLOT] += 1
        with self.assertRaisesRegex(ValueError,'delay slot'):
            fake.run()
