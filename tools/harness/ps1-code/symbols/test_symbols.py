from pathlib import Path
import json
import sys
import struct
import unittest

from artifacts import Elf, digest, iso, programs
import mips
import runtime
import ps1_symbols as ps
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'execution'))
from psx_execution import gain_plan

ROOT=Path(__file__).resolve().parents[5]/'builds/helengine-ps1'
ASSETS=ROOT/'skeletal/menu/assets'
NATIVE=ROOT/'ps1'
DISC=NATIVE/'scene-modules/build-out/helengine_ps1.bin'


def instructions(shift=1,middle=0):
    return struct.pack('<5I',0,2<<16|3<<11|shift<<6,middle,3<<21|2<<16|16<<11|33,9<<26|16<<21|4<<16|1)


class Symbols(unittest.TestCase):
    def test_r5_contract(self):
        report=json.loads(Path(__file__).with_name('targets.json').read_bytes())
        media=report['media']
        self.assertFalse(report['qualification'])
        for variant in ('A','B'):
            w=report['targets'][variant]
            self.assertEqual(w['gain'],ps.GAINS[variant])
            self.assertEqual(gain_plan(w,w['entry'],w['site'],w['opcode']),[w['opcode'],0x02429021])
            self.assertEqual(w['entry']-media['loadBase']+2048,media['functionOffsetInExe'])
            self.assertEqual(media['functionOffsetInExe']+media['exeOffsetInDisc'],media['functionOffsetInDisc'])
            self.assertEqual(media['changedDiscBytes'],[media['functionOffsetInDisc']+i for i in (60,220)])
            self.assertTrue(all(len(bytes.fromhex(value))==32 for value in report['builds'][variant].values()))

    def test_scheduled(self):
        for gain,shift_word in ((3,0x29040),(5,0x29080)):
            data=bytearray(0x348)
            samples={0x2c:0x8c820044,0x34:0x8c420004,0x38:0x3c148003,0x3c:shift_word,
                     0x40:0x02429021,0x58:0x2694ff00,0x80:0x0280f809,0x190:0x0280f809,
                     0x194:0x26520001,0x198:0x26e50000,0x19c:0x27a40028,
                     0x1a0:0x02a0f809,0x1a4:0xa3a00044,0x1a8:0x02402825}
            for offset,word in samples.items():
                struct.pack_into('<I',data,offset,word)
            w,=mips.witnesses(0x80020000,data,gain)
            self.assertEqual((w['mode'],w['callTarget'],w['revisionSite'],w['useOpcode']),
                             ('jalr-delay',0x8002ff00,0x80020194,0x02402825))
            self.assertEqual(gain_plan(w,w['entry'],w['site'],w['opcode']),[shift_word,0x02429021])
            ram=bytearray(2**21)
            ram[0x20000:0x20000+len(data)]=data
            w.update(symbol=ps.METHODS[0],member='BOOT.EXE',functionSha256=digest(data))
            symbols=[dict(name=w['symbol'],address=w['entry'],sha256=w['functionSha256'],bytes=len(data))]
            objects=[dict(name='_ZTV21HarnessSceneComponent',vptr=0x80010008),
                     dict(name='_ZTV12HarnessState',vptr=0x80010088)]
            layout=dict(state_offset=68,tick_offset=4,scenario_offset=40)
            build=dict(images=[dict(member=w['member'],symbols=symbols,objects=objects)],
                       source=dict(codeGain=gain),fields=dict(layout=layout,complete=True))
            struct.pack_into('<I36xI24xI',ram,0x30000,0x80010008,6,0x80030100)
            struct.pack_into('<II',ram,0x30100,0x80010088,9)
            result=9*gain+1
            trace=dict(gain=gain,tick=9,result=result,call=dict(regs={'g0.s4':w['callTarget'],'g0.s2':result-1}),
                       callee=dict(pc=w['callTarget']),used=dict(regs={'g0.a1':result}))
            execution=dict(entry=dict(pc=w['entry'],regs={'g0.a0':0x80030000}),
                           site=dict(pc=w['site'],opcode=shift_word,regs={'g0.INBD':0,'g0.NPC':w['site']+4,'g0.v0':9}),
                           after=dict(pc=w['site']+4,regs={'g0.s2':9<<w['shift']}),gainTrace=trace)
            receiver=dict(layout,component=0x80030000)
            self.assertEqual(runtime.compare_frame(ram,build,w,execution,receiver)['result'],result)
            trace['used']['regs']['g0.a1']+=1
            with self.assertRaisesRegex(ValueError,'product and use'):
                runtime.compare_frame(ram,build,w,execution,receiver)
            self.assertFalse(list(mips.witnesses(0x80020000,data,8-gain)))
            for pos,value in ((0x38,0x3c140000),(0x44,0x24120001),(0x80,0x08000000),
                              (0x190,0),(0x194,0x26520002),(0x1a8,0)):
                bad=bytearray(data)
                struct.pack_into('<I',bad,pos,value)
                self.assertFalse(list(mips.witnesses(0x80020000,bad,gain)))

    def test_relocatable_getter(self):
        objects=ROOT/'skeletal/scene-module-candidates'
        raw=(objects/'00888b29cdd55e3e8999e900.o').read_bytes()
        with self.assertRaisesRegex(ValueError,'MIPS'):
            Elf(raw)
        elf=Elf(raw,relocatable=True)
        with self.assertRaisesRegex(ValueError,'relocatable'):
            elf.bind(0,b'')
        record=json.loads(Path(__file__).with_name('initial.json').read_bytes())
        getter=next(r for r in record['attempts'] if r['label']=='freestanding')['common']
        words=[int(w,16) for w in getter['relocatableWords']]
        self.assertEqual(ps.direct_getter(struct.pack('<III',*words)),4)
        for change in (0,1,2):
            altered=words.copy()
            altered[change]^=1
            self.assertIsNone(ps.direct_getter(struct.pack('<III',*altered)))
        symbol=dict(name=getter['tickGetter'],fieldOffset=4,address=0x80011000,sha256='test')
        image=dict(member='BOOT.EXE',symbols=[symbol])
        result=ps.field_layout(ROOT/'unused',{},[image])
        self.assertEqual(result['layout'],dict(tick_offset=4))
        self.assertFalse(result['complete'])
        image['symbols'].append(dict(symbol,fieldOffset=8))
        with self.assertRaisesRegex(ValueError,'conflicting field'):
            ps.field_layout(ROOT/'unused',{},[image])

    def test_source(self):
        a={k:(ASSETS/k).read_bytes() for k in (ps.COMPONENT,ps.STATE,ps.SCENE)}
        self.assertEqual(ps.source(ASSETS,'A')['componentLines']['result'],210)
        b=dict(a)
        b[ps.COMPONENT]=a[ps.COMPONENT][:526]+b'5'+a[ps.COMPONENT][527:]
        self.assertEqual(ps.source_bytes(b,'B')['codeGain'],5)
        for k in a:
            with self.subTest(k=k),self.assertRaises(ValueError):
                ps.source_bytes({**b,k:b[k]+b' '},'B')

    def test_media_negative(self):
        self.assertEqual(digest(DISC.read_bytes()),'0843f1a969b5a3730cca971a263b5a627c2ca6d2c3cd603395edee9b60f3f6d2')
        images=list(programs(NATIVE))
        self.assertEqual([m['member'] for _,m in images],['BOOT.EXE','MOD00000.BIN','MOD00001.BIN'])
        self.assertTrue((NATIVE/'scene-modules/modules/MOD00002.elf').is_file())
        self.assertFalse(any(k in e.functions for e,_ in images for k in ps.METHODS))
        for e,info in images:
            raw=bytearray(iso(DISC.read_bytes())[info['member']][2048 if info['member']=='BOOT.EXE' else 128:])
            raw[0]^=1
            with self.assertRaisesRegex(ValueError,'media mismatch'):
                e.bind(info['base'],raw)

    def test_bad_headers(self):
        blob=bytearray((NATIVE/'scene-modules/modules/MOD00000.elf').read_bytes())
        blob[18]=40
        with self.assertRaisesRegex(ValueError,'MIPS'):
            Elf(blob)
        with self.assertRaises(ValueError):
            iso(DISC.read_bytes()[:40960])

    def test_frame_diagnostic_abi(self):
        elf,image=next(programs(NATIVE))
        name='helengine_ps1_frame_diagnostics'
        (address,length,index),=elf.objects[name]
        self.assertEqual(length,32)
        image['objects']=[dict(name=name,address=address)]
        ram=bytearray(2**21)
        start=runtime.offset(address)
        ram[start:start+32]=elf.read((address,length,index))
        self.assertEqual(runtime.frame_diagnostics(ram,dict(images=[image]))['completedFrames'],0)
        ram[start+4]=1
        with self.assertRaisesRegex(ValueError,'incomplete diagnostics'):
            runtime.frame_diagnostics(ram,dict(images=[image]))

    def test_shift_pair(self):
        for gain in (3,5):
            data=instructions(1 if gain==3 else 2)
            w,=mips.witnesses(0x80010000,data,gain)
            self.assertEqual(w['tickRegister'],'g0.v0')
            self.assertEqual(w['resultRegister'],'g0.a0')
            self.assertEqual(w['resultPc'],0x80010014)
            self.assertEqual(list(mips.witnesses(w['entry'],data,8-gain)),[])
            execution=dict(entry=dict(pc=w['entry']),site=dict(pc=w['site'],opcode=w['opcode'],
                regs={'g0.v0':72,'g0.INBD':0,'g0.NPC':w['site']+4}),
                after=dict(pc=w['site']+4,regs={'g0.v1':72<<w['shift']}))
            self.assertEqual(mips.evidence(w,execution,72)['predictedResult'],72*gain+1)
            with self.assertRaises(ValueError):
                mips.evidence(w,execution,73)

    def test_member_candidates_follow_load_delay(self):
        data=struct.pack('<IIIIII',0x00808025,0x8e020040,0x8c430008,0x8c430004,0x03e00008,0)
        loads=list(mips.member_loads(0x80010000,data))
        self.assertEqual([(x['register'],x['offsets']) for x in loads],
                         [('g0.v0',[64]),('g0.v1',[64,4])])

    def test_freestanding_fixture(self):
        native=ROOT/'skeletal/native'
        (elf,image),=list(programs(native))
        self.assertEqual(image['member'],'BOOT.EXE')
        self.assertEqual(elf.digest,'9b7f353e9a4b4a9cbf0dc571fddcc5b386b8bfc31bd038b55a569812d8e6f4eb')
        name='_ZN20SkeletalRayComponent6UpdateEv'
        symbol,=elf.functions[name]
        self.assertEqual(len(elf.read(symbol)),960)
        self.assertTrue(list(mips.member_loads(symbol[0],elf.read(symbol))))
        with self.assertRaisesRegex(ValueError,'missing Code scene'):
            ps.generated(native)

    def test_unsafe_sequence(self):
        for data in [instructions(middle=3<<26), instructions(middle=9<<26|2<<16|8),
                     struct.pack('<I',0x03e00008)+instructions()[4:],
                     instructions()[:-4]+struct.pack('<I',0x26040002)]:
            self.assertEqual(list(mips.witnesses(0x80010000,data,3)),[])

    def test_inactive_overlay(self):
        ram=bytearray(2**21)
        payload=instructions()
        ram[0x10000:0x10000+len(payload)]=payload
        w,=mips.witnesses(0x80010000,payload,3)
        w.update(symbol='synthetic',member='fixture',functionSha256=digest(payload))
        symbols=[dict(name='synthetic',address=w['entry'],sha256=digest(payload),bytes=len(payload))]
        objects=[dict(name='_ZTV21HarnessSceneComponent',vptr=0x80020008),
                 dict(name='_ZTV12HarnessState',vptr=0x80020088)]
        build=dict(images=[dict(member='fixture',symbols=symbols,objects=objects)],source=dict(codeGain=3))
        struct.pack_into('<III',ram,0x30000,0x80020008,0x80030100,6)
        struct.pack_into('<II',ram,0x30100,0x80020088,72)
        layout=dict(component=0x80030000,state_offset=4,tick_offset=4,scenario_offset=8)
        execution=dict(entry=dict(pc=w['entry'],regs={'g0.a0':layout['component']}),site=dict(pc=w['site'],opcode=w['opcode'],
                regs={'g0.v0':72,'g0.INBD':0,'g0.NPC':w['site']+4}),
                after=dict(pc=w['site']+4,regs={'g0.v1':144}),gainTrace=dict(gain=3,tick=72,result=217))
        self.assertEqual(runtime.compare_frame(ram,build,w,execution,layout)['result'],217)
        with self.assertRaisesRegex(ValueError,'different receiver'):
            runtime.compare_frame(ram,build,w,execution,dict(layout,component=0x80030004))
        for place in (0x10000,0x30000,0x30004,0x30008,0x30100,0x30104):
            with self.subTest(offset=place),self.assertRaises(ValueError):
                altered=bytearray(ram)
                altered[place]^=1
                runtime.compare_frame(altered,build,w,execution,layout)


if __name__=='__main__':
    unittest.main()
