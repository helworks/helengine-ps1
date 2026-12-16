"""Stream helworks.ps1.gpu.v1 JSONL writes. Packets describe submissions only.

on_packet receives dictionaries in completion order. The original JSONL holds
the words, including timestamps, rejected writes and any VRAM payload padding.
Do not publish callback output until decode has validated the terminal record.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from struct import pack


SCHEMA = 'helworks.ps1.gpu.v1'
U64 = (1 << 64) - 1
FIELDS = {
    'header': set('type schema run_id content_sha256 profile limit'.split()),
    'word': set('type seq frame source port word timestamp accepted'.split()),
    'end': set('type frames seen written dropped'.split()),
}
GP0 = {0:'nop', 1:'clear_cache', 2:'fill', 0x1f:'irq', 0xe1:'draw_mode',
       0xe2:'texture_window', 0xe3:'draw_area_start', 0xe4:'draw_area_end',
       0xe5:'draw_offset', 0xe6:'mask_bit'}
GP1 = {0:'reset', 1:'reset_fifo', 2:'ack_irq', 3:'display_disable', 4:'dma_direction',
       5:'display_start', 6:'display_range_x', 7:'display_range_y', 8:'display_mode',
       9:'texture_disable'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def uint(value, maximum=U64):
    return type(value) is int and 0 <= value <= maximum


def unique(pairs):
    row = dict(pairs)
    require(len(row) == len(pairs), 'duplicate JSON field')
    return row


def _header(row, run_id, content):
    require(row['schema'] == SCHEMA and uint(row['limit'],10_000_000) and row['limit'], 'header')
    for name, size, pin in [('run_id',32,run_id), ('content_sha256',64,content)]:
        value = row[name]
        require(type(value) is str and len(value) == size and re.fullmatch('[0-9a-f]+',value)
                and (pin is None or pin == value), name)
    token = row['profile']
    if token is not None:
        match = type(token) is str and re.fullmatch(
            r'([1-9][0-9]{2,3}):(2|8|256)(?:(?::(?:[1-9]|1[0-6])){4})?'
            r'(?::gpu=([1-9][0-9]{2,3}))?(?::after=([1-9][0-9]{0,6}))?',token)
        require(match and (not match[4] or int(match[1]) > 100)
                and int(match[1]) <= 8000 and int(match[3] or 100) <= 8000, 'profile')


def _word(r, seq, frame):
    require(uint(r['seq']) and r['seq'] == seq, 'word sequence')
    require(uint(r['frame']) and r['frame'] >= frame, 'frame order')
    require(uint(r['word'],0xffffffff) and r['port'] in ('gp0','gp1'), 'port or word')
    require(type(r['accepted']) is bool and (r['accepted'] or r['port']=='gp0'), 'acceptance')
    t = r['timestamp']
    if r['source'] == 'cpu':
        require(type(t) is int and -(1<<31) <= t < 1<<31, 'CPU timestamp')
    else:
        require(r['source'] == 'dma' and t is None and r['port']=='gp0', 'DMA source')


def _shape(port, op):
    if port == 'gp1':
        return GP1.get(op, 'get_info' if 0x10 <= op <= 0x1f else 'unknown'), 1
    if op < 0x20 or op >= 0xe0:
        return GP0.get(op,'unknown'), 3 if op == 2 else 1
    if op < 0x40:
        n = 4 if op & 8 else 3
        return 'polygon', 1+n*(1+bool(op & 4))+(n-1)*bool(op & 16)
    if op < 0x60:
        return ('polyline' if op & 8 else 'line'), 3+bool(op & 16)
    if op < 0x80:
        return 'rectangle', 2+bool(op & 4)+(op & 0x18 == 0)
    if op < 0xa0:
        return 'vram_copy', 4
    return ('vram_upload' if op < 0xc0 else 'vram_download'), 3


def _xy(w):
    return [w & 1023, (w >> 16) & 511]


def _signed(n):
    return ((n & 2047) ^ 1024) - 1024


def _vertex(w):
    return [_signed(w), _signed(w >> 16)]


def _rgb(w):
    return [(w >> bit) & 255 for bit in (0,8,16)]


def _uv(w):
    return [w & 255, (w >> 8) & 255]


def _geometry(p):
    h, kind, op = p['header'], p['kind'], p['opcode']
    if kind == 'fill':
        x,y = _xy(h[1])
        width,height = _xy(h[2])
        p.update(rgb=_rgb(h[0]), xy=[x & ~15,y], width=(width+15)&~15, height=height)
    elif kind.startswith('vram_'):
        width,height = _xy(h[-1])
        p.update(width=width or 1024, height=height or 512)
        if kind != 'vram_upload':
            p['src'] = _xy(h[1])
        if kind != 'vram_download':
            p['dst'] = _xy(h[-2])
        p['pixels'] = p['width'] * p['height']
        if kind != 'vram_copy':
            p['transferWords'] = (p['pixels']+1)//2
    elif kind in ('polygon','line','polyline','rectangle'):
        texture = bool(op & 4) and kind in ('polygon','rectangle')
        shaded = bool(op & 16) and kind != 'rectangle'
        n = {'rectangle':1, 'polygon':4 if op & 8 else 3}.get(kind,2)
        p.update(textured=texture, gouraud=shaded, semiTransparent=bool(op & 2),
                 rawTexture=texture and bool(op & 1), vertices=[], colors=[_rgb(h[0])],uv=[])
        i = 1
        for j in range(n):
            if j and shaded:
                p['colors'].append(_rgb(h[i]))
                i += 1
            p['vertices'].append(_vertex(h[i]))
            i += 1
            if texture:
                p['uv'].append(_uv(h[i]))
                if j == 0:
                    p['clut'] = h[i] >> 16
                if j == 1:
                    p['texpage'] = h[i] >> 16
                i += 1
        p['vertexCount'] = n
        if kind == 'rectangle':
            side = (0,1,8,16)[(op >> 3)&3]
            p.update(width=side or (h[i]&1023), height=side or ((h[i]>>16)&511))
    elif kind == 'draw_offset':
        p['offset'] = [_signed(h[0]),_signed(h[0]>>11)]
    elif kind in ('draw_area_start','draw_area_end'):
        p['xy'] = [h[0]&1023,(h[0]>>10)&1023]
    elif kind == 'display_start':
        p['xy'] = [h[0]&1022,(h[0]>>10)&511]
    elif kind == 'dma_direction':
        p['direction'] = h[0]&3
    elif kind == 'display_disable':
        p['disabled'] = bool(h[0]&1)


class _Packet:
    def __init__(self,r):
        op = r['word'] >> 24
        kind, self.length = _shape(r['port'],op)
        self.p = dict(kind=kind, port=r['port'], opcode=op, firstSeq=r['seq'],firstFrame=r['frame'],
                      firstTimestamp=r['timestamp'], words=0, sources=dict(cpu=0,dma=0),header=[])
        self.digest = sha256()
        self.payload = None
        self.next_color = None

    def add(self,r):
        p, word = self.p, r['word']
        raw = pack('<I',word)
        self.digest.update(raw)
        p['words'] += 1
        p['sources'][r['source']] += 1
        p.update(lastSeq=r['seq'],lastFrame=r['frame'],lastTimestamp=r['timestamp'])
        if p['words'] <= self.length:
            p['header'].append(word)
            if p['words'] != self.length:
                return False
            _geometry(p)
            if p['kind'] == 'vram_upload':
                self.payload = sha256()
                p['payloadWords'] = 0
                return False
            return p['kind'] != 'polyline'
        if self.payload is not None:
            self.payload.update(raw)
            p['payloadWords'] += 1
            return p['payloadWords'] == p['transferWords']
        # GP0 polylines terminate between segments. Keep a bounded vertex
        # preview, a total and the exact wire hash even for a missing sentinel.
        if self.next_color is None:
            if word & 0xf000f000 == 0x50005000:
                return True
            if p['gouraud']:
                self.next_color = _rgb(word)
                return False
        p['vertexCount'] += 1
        if p['vertexCount'] <= 256:
            if self.next_color is not None:
                p['colors'].append(self.next_color)
            p['vertices'].append(_vertex(word))
        self.next_color = None
        return False

    def finish(self,status):
        p = self.p
        p.update(status=status, sha256=self.digest.hexdigest())
        if self.payload is not None:
            p['payloadSha256'] = self.payload.hexdigest()
        if p['kind'] == 'polyline' and 'vertexCount' in p:
            p['verticesTruncated'] = p['vertexCount'] > len(p['vertices'])
        if status != 'complete':
            p['expectedHeaderWords'] = self.length
        return p


def decode(path, *, on_packet=None, strict=True, run_id=None, content_sha256=None):
    """Decode a path or binary stream. Strict mode requires a complete capture.

    Permissive mode can inspect a missing end, dropped suffix or partial packet.
    Both modes reject malformed records, interior gaps and inconsistent totals.
    """
    if not hasattr(path,'readline'):
        with Path(path).open('rb') as stream:
            return decode(stream,on_packet=on_packet,strict=strict,run_id=run_id,content_sha256=content_sha256)
    header = end = pending = None
    digest = sha256()
    kinds, sources, ports = Counter(), dict(cpu=0,dma=0), dict(gp0=0,gp1=0)
    seq = frame = rejected = 0
    stats = dict(packets=0,crossFrame=0,aborted=0,incomplete=0)

    def emit(packet,status='complete'):
        data = packet.finish(status)
        stats['packets'] += 1
        stats['crossFrame'] += int(data['lastFrame'] != data['firstFrame'])
        if status != 'complete':
            stats[status] += 1
        kinds[data['kind']] += 1
        if on_packet is not None:
            on_packet(data)

    while raw := path.readline(2049):
        require(isinstance(raw,bytes) and len(raw)<=2048 and raw.endswith(b'\n') and b'\r' not in raw,
                'expected complete LF record')
        digest.update(raw)
        row = json.loads(raw.decode('ascii'),object_pairs_hook=unique)
        require(end is None and type(row) is dict and type(row.get('type')) is str
                and row.keys() == FIELDS.get(row['type']), 'record shape or after end')
        if header is None:
            require(row['type']=='header','missing header')
            _header(row,run_id,content_sha256)
            header = row
            continue
        if row['type'] == 'end':
            require(all(uint(row[k]) for k in ('frames','seen','written','dropped'))
                    and row['frames'] >= frame and row['seen'] == seq + row['dropped']
                    and row['written'] == seq == min(row['seen'],header['limit']), 'end totals')
            if ':after=' in (header['profile'] or ''):
                require(row['frames'] > int(header['profile'].split(':after=')[1]), 'CPU never switched')
            end = row
            continue
        require(row['type']=='word' and seq < header['limit'], 'word outside limit')
        _word(row,seq,frame)
        seq += 1
        frame = row['frame']
        sources[row['source']] += 1
        ports[row['port']] += 1
        if not row['accepted']:
            rejected += 1
            continue
        if row['port']=='gp1':
            control = _Packet(row)
            control.add(row)
            if pending and control.p['kind'] in ('reset','reset_fifo'):
                emit(pending,'aborted')
                pending = None
            emit(control)
        else:
            if pending is None:
                pending = _Packet(row)
            if pending.add(row):
                emit(pending)
                pending = None
    require(header is not None, 'missing header')
    if pending:
        emit(pending,'incomplete')
    complete = end is not None and not end['dropped'] and not stats['incomplete']
    require(not strict or complete, 'missing end, dropped words or incomplete packet')
    return dict(qualification=False,header=header,end=end,complete=complete,kinds=dict(kinds),
                rejected=rejected,sources=sources,ports=ports,sha256=digest.hexdigest(),**stats)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path',type=Path)
    parser.add_argument('--partial',action='store_true')
    parser.add_argument('--packets',action='store_true')
    args = parser.parse_args()
    emit = (lambda packet: print(json.dumps(packet,separators=(',',':')))) if args.packets else None
    print(json.dumps(decode(args.path,strict=not args.partial,on_packet=emit),sort_keys=True))
