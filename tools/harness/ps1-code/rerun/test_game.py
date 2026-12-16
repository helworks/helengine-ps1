"""In-memory fixtures only. No emulator, persisted dumps or restore receipts."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import struct
import unittest

import game


def digest(value):
    return sha256(value.encode('ascii')).hexdigest()


def examples():
    """Synthetic F900 A/A/B rows for integration tests. No real run is implied."""
    def row(tag, gain):
        return dict(frame=900, completed=230, tick=[37], signature=digest('state'+tag),
                    rgb=digest('rgb'+tag), codeSha256=digest('PresentCode'+tag),
                    hud=[f'RESULT {gain*37+1}', f'REV 1  GAIN {gain}']*2)
    before = row('A', 3)
    return before, deepcopy(before), row('B', 5)


def ram_fixture(tag):
    row = examples()[0 if tag == 'A' else 2]
    ram = bytearray(2**21)
    component, state, entry, diagnostics = 0x80020000, 0x80021000, 0x80010000, 0x80012000
    gain = 3 if tag == 'A' else 5
    body = struct.pack('<II', 0x00029040 if tag == 'A' else 0x00029080, 0x02429021)
    ram[0x10000:0x10008] = body
    struct.pack_into('<8I', ram, 0x12000, 0x48454650, 2, 0, 230, 0, 0, 1, 0)
    struct.pack_into('<I', ram, 0x20000, 0x80011000)
    struct.pack_into('<I', ram, 0x20000+40, 6)
    struct.pack_into('<I', ram, 0x20000+68, state)
    struct.pack_into('<II', ram, 0x21000, 0x80011100, 37)
    symbol = '_ZN21HarnessSceneComponent11PresentCodeEv'
    function = dict(name=symbol, address=entry, bytes=len(body), sha256=sha256(body).hexdigest())
    image = dict(member='BOOT.EXE', symbols=[function], objects=[
        dict(name='_ZTV21HarnessSceneComponent',vptr=0x80011000),
        dict(name='_ZTV12HarnessState',vptr=0x80011100),
        dict(name='helengine_ps1_frame_diagnostics',address=diagnostics)])
    build = dict(version=tag,source=dict(codeGain=gain,scenario=6,codeRevision=1),images=[image],
                 fields=dict(complete=True,layout=dict(state_offset=68,tick_offset=4,scenario_offset=40)))
    w = dict(member='BOOT.EXE',symbol=symbol,gain=gain,entry=entry,site=entry,
             functionSha256=function['sha256'],words=[f'{x:08x}' for x in struct.unpack('<II',body)])
    args = dict(component=component, **{k:row[k] for k in ('frame','signature','rgb','hud')})
    return ram, build, w, args


class Game(unittest.TestCase):
    def test_example(self):
        result = game.validate(*examples())
        self.assertEqual((result['frame'],result['completed'],result['tick']), (900,230,37))
        self.assertEqual((result['resultA'],result['resultB']), (112,186))
        self.assertFalse(any(result[k] for k in ('qualification','restorationVerified','executionVerified')))

    def test_sample(self):
        rows = []
        for tag in 'AAB':
            ram,build,w,args = ram_fixture(tag)
            row = game.sample(ram,build,w,**args)
            self.assertEqual(row['codeSha256'],w['functionSha256'])
            rows.append(row)
        self.assertEqual(game.validate(*rows)['tick'],37)

    def test_ram_mutations(self):
        for offset in [0x10000,0x12000,0x12004,0x12014,0x20000,0x20028,0x20044,0x21000,0x21004]:
            ram,build,w,args = ram_fixture('A')
            ram[offset] ^= 1
            with self.subTest(offset=hex(offset)), self.assertRaises(ValueError):
                game.sample(ram,build,w,**args)
        for key in ('scenario','codeRevision','codeGain'):
            ram,build,w,args = ram_fixture('A')
            build['source'][key] += 1
            with self.subTest(source=key), self.assertRaises(ValueError):
                game.sample(ram,build,w,**args)

    def test_reject_mismatch(self):
        for index, key, value in [(1,'signature',digest('another')), (1,'rgb',digest('different')),
                                  (1,'codeSha256',digest('different')), (2,'frame',901),
                                  (2,'completed',229), (2,'tick',[38]), (0,'tick',[37,37]),
                                  (0,'tick',[]), (0,'tick',[True]), (2,'tick',[0]),
                                  (0,'frame',True), (0,'rgb','0'*63), (2,'hud',[]),
                                  (1,'hud',['RESULT 112','REV 1  GAIN 3']),
                                  (2,'hud',['RESULT 186','REV 1  GAIN 5','RESULT 112','REV 1  GAIN 3'])]:
            rows = examples()
            rows[index][key] = value
            with self.subTest(index=index,key=key), self.assertRaises(ValueError):
                game.validate(*rows)

    def test_unchanged(self):
        for key in ('codeSha256','rgb','signature'):
            a,r,b = examples()
            b[key] = a[key]
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'unchanged'):
                game.validate(a,r,b)

    def test_other_tick_same_arithmetic(self):
        a,r,b = examples()
        b.update(tick=[148], hud=['RESULT 741','REV 1  GAIN 5']*2)
        with self.assertRaisesRegex(ValueError,'point'):
            game.validate(a,r,b)

    def test_uint32_collision(self):
        rows = examples()
        for row,gain in zip(rows,(3,3,5)):
            row.update(tick=[2**31],hud=['RESULT 2147483649',f'REV 1  GAIN {gain}'])
        with self.assertRaisesRegex(ValueError,'indistinguishable'):
            game.validate(*rows)

    def test_historical_values_only(self):
        # R5 captures are cold launches. Their frame and CPU probes are separate.
        # Reusing one row tests the comparator without implying a historical restore.
        path = Path(__file__).resolve().parents[5]/'docs/codex/platform-resume/ps1-code/observations.json'
        if not path.is_file():
            self.skipTest('optional historical observations outside PS1 checkout')
        variants = json.loads(path.read_bytes())['variants']
        for frame, pair in [(900,(112,186)),(1100,(445,741))]:
            a,b = [dict(v['matchedSamples'][str(frame)],frame=frame,codeSha256=v['cpu']['codeSha256'])
                   for v in variants]
            result = game.validate(a,deepcopy(a),b)
            self.assertEqual((result['resultA'],result['resultB']), pair)
            self.assertFalse(result['restorationVerified'])
