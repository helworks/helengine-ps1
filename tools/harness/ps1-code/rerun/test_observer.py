"""Synthetic PSX stops using only local metadata and in-memory regions."""
import json
import struct
import unittest

import game
import observer
from test_checkpoint import Session
from test_game import ram_fixture


def fixture(tag='A'):
    ram,build,w,args = ram_fixture(tag)
    row = game.sample(ram,build,w,**args)
    args.pop('component')
    text = b'\0'.join(v.encode('ascii') for v in args.pop('hud')) + b'\0'
    ram[0x30000:0x30000+len(text)] = text
    build['memory'] = dict(heap=[0x80018000,0x801f0000])
    return ram, build, w, args, row


class Stop(Session):
    def __init__(self, ram):
        super().__init__()
        self.frame = 900
        self.ram = ram
        self.offsets = []
        self.edit = lambda r: None
        self.pc = 0x80010000

    def __call__(self, name, args):
        if name == 'status':
            return super().__call__(name,args)
        if name == 'get_state' and args == {'cpu':'main'}:
            return dict(state={'g0.PC':self.pc})
        if name != 'read_memory_batch':
            raise AssertionError(name)
        req, = args['ranges']
        offset, n = req['address'],req['length']
        if req['memory_type'] != 'ram' or n != 65536:
            raise AssertionError(req)
        self.offsets.append(offset)
        part = dict(req,index=0,hex=self.ram[offset:offset+n].hex())
        boundary = dict(runtime_generation=self.launch,stop_epoch='f900#s3',memory_mapping_epoch='f900#s3',
                        clocks=[dict(domain='mednafen.frame',value=self.frame)])
        reply = dict(state='frozen',consistency='frozen_boundary',boundary=boundary,reads=[part],total_bytes=n)
        if offset == n:
            self.edit(reply)
        return reply


class ObserverTests(unittest.TestCase):
    def test_read_and_replay(self):
        rows = []
        for tag,host in [('A',900),('A',975),('B',1050)]:
            ram,build,w,args,row = fixture(tag)
            stop = Stop(ram)
            stop.frame = host
            current = observer.observe(stop,build,w,session_frame=host,**args)
            self.assertEqual(current,row)
            self.assertEqual(stop.offsets,list(range(0,2**21,65536)))
            rows.append(current)
        self.assertEqual(game.validate(*rows)['resultB'],186)

    def test_actual_vptr_metadata(self):
        # Real symbolic addresses in synthetic RAM, no game binary or guest dump.
        ram,build,w,args,row = fixture()
        symbols = json.loads((game.SYMBOLS/'targets.json').read_bytes())['symbols']
        objects = build['images'][0]['objects']
        for index,key,offset in [(0,'vptrComponent',0x20000),(1,'vptrState',0x21000)]:
            objects[index]['vptr'] = symbols[key]
            struct.pack_into('<I',ram,offset,symbols[key])
        # An address in code, one unaligned occurrence and a wrong-scenario object.
        for off in (0x10100,0x22001,0x24000):
            struct.pack_into('<I',ram,off,symbols['vptrComponent'])
        self.assertEqual(observer.from_ram(ram,build,w,**args),row)

    def test_ambiguous_or_missing_component(self):
        for case in ('stale','vptr','scenario','outside','truncated'):
            ram,build,w,args,_ = fixture()
            if case=='stale':
                ram[0x25000:0x25050] = ram[0x20000:0x20050]
            elif case=='vptr':
                ram[0x21000] ^= 1
            elif case=='scenario':
                ram[0x20028] ^= 1
            elif case=='outside':
                build['memory']['heap'][1] = 0x80021000
            else:
                ram.pop()
            with self.subTest(case=case), self.assertRaises(ValueError):
                observer.from_ram(ram,build,w,**args)

    def test_hud_not_filtered_by_expected_result(self):
        for replacement in (b'RESULT 111\0', b'REV 1  GAIN 5\0', b'RESULT 112\0', b'RESULT 000112\0'):
            ram,build,w,args,_ = fixture()
            ram[0x40000:0x40000+len(replacement)] = replacement
            with self.subTest(text=replacement), self.assertRaisesRegex(ValueError,'HUD'):
                observer.from_ram(ram,build,w,**args)
        ram[0x30000:0x50000] = bytes(0x20000)
        with self.assertRaisesRegex(ValueError,'HUD'):
            observer.from_ram(ram,build,w,**args)

    def test_batch_drift(self):
        ram,build,w,args,_ = fixture()
        for change in (lambda r:r['boundary'].update(stop_epoch='different'),
                       lambda r:r['boundary'].update(memory_mapping_epoch='different'),
                       lambda r:r['boundary'].update(runtime_generation='different'),
                       lambda r:r['boundary']['clocks'][0].update(value=901),
                       lambda r:r.update(state='running'),
                       lambda r:r['reads'][0].update(address=0),
                       lambda r:r['reads'][0].update(hex='ff')):
            stop = Stop(ram)
            stop.edit = change
            with self.subTest(change=change), self.assertRaises(ValueError):
                observer.observe(stop,build,w,**args)

    def test_stop_drift(self):
        ram,build,w,args,_ = fixture()
        for key,value in [('pc',1),('pid',18),('cue','ff'*32)]:
            stop = Stop(ram)
            stop.edit = lambda _: setattr(stop,key,value)
            with self.subTest(key=key), self.assertRaises(ValueError):
                observer.observe(stop,build,w,**args)
        with self.assertRaisesRegex(ValueError,'session frame'):
            observer.observe(Stop(ram),build,w,session_frame=901,**args)
