"""In-memory port writes with synthetic identities. No game or emulator."""
from hashlib import sha256
from io import BytesIO
import json
from struct import pack
import unittest

from decoder import SCHEMA, decode


HEADER = dict(type='header', schema=SCHEMA, run_id='ab'*16, content_sha256='cd'*32,
              profile='8000:256:4:1:1:1:gpu=125', limit=10000000)


def write(value, frame=1, source='cpu', port='gp0', accepted=True, timestamp=7):
    return dict(type='word', frame=frame, source=source, port=port, word=value,
                timestamp=None if source == 'dma' else timestamp, accepted=accepted)


def control(value, frame=1):
    return write(value, frame, port='gp1')


def rows(*words, dropped=0):
    events = [dict(write(w) if type(w) is int else w, seq=i) for i,w in enumerate(words)]
    n = len(events)
    return [dict(HEADER, limit=n if dropped else HEADER['limit']), *events,
            dict(type='end', frames=events[-1]['frame'] if n else 0,
                 written=n, seen=n+dropped, dropped=dropped)]


def wire(records):
    return b''.join(json.dumps(r).encode('ascii') + b'\n' for r in records)


def read(records, **kw):
    packets = []
    data = wire(records)
    result = decode(BytesIO(data), on_packet=packets.append, **kw)
    return result, packets


class DecoderTests(unittest.TestCase):
    def test_core_fixture_shape(self):
        # Mirrors test_trace.cpp's default branch, including CPU byte-lane shift.
        records = rows(control(0x04000002,0), 0x020000ff, write(0,1,'dma'),
                       write(0x00100040,1,'dma'), control(0x01000000,2),
                       write(0x123400,2,timestamp=2))
        records[0]['profile'] = None
        result, packets = read(records, run_id=HEADER['run_id'], content_sha256=HEADER['content_sha256'])
        self.assertTrue(result['complete'])
        self.assertFalse(result['qualification'])
        self.assertEqual(result['sha256'],sha256(wire(records)).hexdigest())
        self.assertEqual(result['sources'],dict(cpu=4,dma=2))
        self.assertEqual(result['ports'],dict(gp0=4,gp1=2))
        self.assertEqual([p['kind'] for p in packets],['dma_direction','fill','reset_fifo','nop'])
        self.assertEqual(packets[0]['direction'],2)
        self.assertEqual(packets[1]['rgb'],[255,0,0])
        self.assertEqual((packets[1]['width'],packets[1]['height']),(64,16))
        self.assertEqual(packets[3]['header'],[0x123400])

    def test_interleaving(self):
        result, (ctrl, fill) = read(rows(write(0x02030201,0,timestamp=-1),
            control(0x05ffffff), write(0xffffffff,accepted=False),
            write(0x03ff002f,1,'dma'), write(0x20011,3,'dma')))
        self.assertEqual(ctrl['xy'],[1022,511])
        self.assertEqual(fill['xy'],[32,511])
        self.assertEqual((fill['width'],fill['height']),(32,2))
        self.assertEqual(fill['sources'],dict(cpu=1,dma=2))
        self.assertEqual((fill['firstSeq'],fill['lastSeq'],fill['words']),(0,4,3))
        self.assertEqual((fill['firstTimestamp'],fill['lastTimestamp']),(-1,None))
        self.assertEqual(result['crossFrame'],1)
        self.assertEqual(result['rejected'],1)
        self.assertEqual(result['end']['dropped'],0)

    def test_primitives(self):
        for base,count in zip(range(0x20,0x40,4),[4,7,5,9,6,9,8,12]):
            for op in range(base,base+4):
                with self.subTest(op=op):
                    _,(p,irq) = read(rows(op<<24,*([0x1f000000]*(count-1)),0x1f000000))
                    self.assertEqual((p['kind'],p['words'],irq['kind']),('polygon',count,'irq'))
        _,(p,) = read(rows(0x37030201,0xfffeffff,0x12340201,4,5,0x56780403,7,8,9))
        self.assertEqual(p['vertices'][0],[-1,-2])
        self.assertEqual(p['colors'],[[1,2,3],[4,0,0],[7,0,0]])
        self.assertEqual(p['uv'],[[1,2],[3,4],[9,0]])
        self.assertEqual((p['clut'],p['texpage']),(0x1234,0x5678))
        self.assertTrue(p['rawTexture'] and p['semiTransparent'] and p['gouraud'])
        _,(rect,pixel,tile,big,line,shaded) = read(rows(
            0x64000000,0,0,0x20003,0x68000000,0,0x70000000,0,0x7c000000,0,0,
            0x40000000,1,2,0x50000000,1,2,3))
        self.assertEqual([p['width'] for p in [rect,pixel,tile,big]],[3,1,8,16])
        self.assertEqual(rect['height'],2)
        self.assertEqual((line['words'],shaded['words']),(3,4))

    def test_polyline(self):
        sentinel = 0x5aaa5555
        _,(gouraud,flat) = read(rows(0x58000000,1,2,3,4,sentinel,write(sentinel,2),
            write(0x48000000,2),*([write(0,2)]*300),write(sentinel,2)))
        self.assertEqual(gouraud['vertexCount'],3)
        self.assertEqual(gouraud['colors'][-1],[4,0,0])
        self.assertEqual((flat['vertexCount'],len(flat['vertices'])),(300,256))
        self.assertTrue(flat['verticesTruncated'])

    def test_transfer(self):
        words = [0xa0000000,0x20001,0x10003,0x1f000000,0xdeadcafe]
        _,(up,down,copy,irq) = read(rows(*words,0xdf000000,0x40005,0,
            0x9f000000,0x70001,0x90002,0x20003,0x1f000000))
        self.assertEqual(up['payloadWords'],2)
        self.assertEqual(up['pixels'],3)
        self.assertEqual(up['payloadSha256'],sha256(pack('<II',*words[3:])).hexdigest())
        self.assertEqual(up['sha256'],sha256(pack('<5I',*words)).hexdigest())
        self.assertEqual((down['transferWords'],down['words']),(262144,3))
        self.assertEqual((copy['src'],copy['dst'],copy['pixels']),([1,7],[2,9],6))
        self.assertEqual(irq['kind'],'irq')

    def test_abort(self):
        result, packets = read(rows(0xa0000000,0,0,5,control(0x01000000),
            0x30000000,control(0),0x1f000000,control(0x02000000)))
        self.assertEqual(result['aborted'],2)
        self.assertEqual(packets[0]['payloadWords'],1)
        self.assertEqual(packets[2]['status'],'aborted')
        self.assertEqual([p['kind'] for p in packets],
            ['vram_upload','reset_fifo','polygon','reset','irq','ack_irq'])

    def test_partial(self):
        for records in [rows(0)[:-1],rows(0,dropped=2),rows(0x02000000),
                        rows(0xa0000000,0,0,1),rows(0x48000000,0,0)]:
            with self.assertRaises(ValueError):
                read(records)
            result, packets = read(records,strict=False)
            self.assertFalse(result['complete'])
            if result['incomplete']:
                self.assertEqual(packets[-1]['status'],'incomplete')

    def test_invalid(self):
        cases = {0:[dict(limit=True),dict(limit=10000001),dict(profile='8000:8:4'),
                    dict(profile='8000:8:gpu=8001'),dict(run_id='A'*32),dict(schema='v2')],
                 1:[dict(seq=1),dict(seq=False),dict(frame=-1),dict(port='gp3'),
                    dict(word=1<<32),dict(source='gpu'),dict(timestamp=1<<31),
                    dict(timestamp=None),dict(source='dma'),dict(accepted=1),
                    dict(port='gp1',accepted=False),dict(port='gp1',source='dma',timestamp=None)],
                 2:[dict(frame=0),dict(seq=0),dict(extra=1)],
                 3:[dict(written=1),dict(frames=0),dict(dropped=1),dict(seen=3,dropped=1)]}
        for index,mutations in cases.items():
            for mutation in mutations:
                records = rows(0,0)
                records[index].update(mutation)
                with self.subTest(index=index,mutation=mutation), self.assertRaises(ValueError):
                    read(records,strict=False)
        for pin in ['run_id','content_sha256']:
            with self.assertRaises(ValueError):
                read(rows(0),**{pin:'0'*len(HEADER[pin])})
        data = wire(rows(0))
        for bad in [b'', data[:-1], data+data, data.replace(b'"seq":',b'"seq":0,"seq":')]:
            with self.assertRaises(ValueError):
                decode(BytesIO(bad),strict=False)


if __name__ == '__main__':
    unittest.main()
