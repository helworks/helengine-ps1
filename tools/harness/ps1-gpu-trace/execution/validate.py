"""Cross-check cold Mednafen dispatches against GP0/GP1 submissions.

This compares the two journals, not pixels or elapsed GPU cycles. Keep both
returned file hashes independently to detect coordinated edits or substitutions.
"""
from array import array
from bisect import bisect_left
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import decoder
    from decoder import require, uint
    from draw_state import Tracker
finally:
    sys.path.pop(0)

SCHEMA = 'helworks.ps1.gpu.dispatch.v1'
DRAW = set('type index frame seen_words opcode part seq seqs words state'.split())


def _records(stream, digest):
    while raw := stream.readline(2049):
        require(len(raw) <= 2048 and raw.endswith(b'\n') and b'\r' not in raw, 'incomplete record')
        digest.update(raw)
        row = json.loads(raw.decode('ascii'), object_pairs_hook=decoder.unique)
        require(type(row) is dict, 'expected record')
        yield row


def _equal(actual, expected):
    # Python equality by itself accepts true for 1, and 0.0 for 0.
    return actual == expected and json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


class _Index:
    """Compact wire index. The decoder independently verifies the exact bytes."""
    def __init__(self, path):
        self.frames = array('Q')
        self.words = array('I')
        self.gp0 = array('I')
        self.controls = array('I')
        self.resets = array('I')
        digest = sha256()
        with path.open('rb') as stream:
            rows = _records(stream, digest)
            self.header = next(rows, {})
            require(self.header.keys() == decoder.FIELDS['header'], 'submission header')
            decoder._header(self.header, None, None)
            for r in rows:
                if r.get('type') == 'end':
                    require(uint(r.get('frames')) and next(rows, None) is None, 'submission end')
                    self.end = r['frames']
                    break
                seq = len(self.frames)
                require(seq < self.header['limit'] and r.keys() == decoder.FIELDS['word'], 'word')
                decoder._word(r, seq, self.frames[-1] if seq else 0)
                self.frames.append(r['frame'])
                self.words.append(r['word'])
                if r['port'] == 'gp1':
                    self.controls.append(seq)
                    if r['word'] >> 24 in (0, 1):
                        self.resets.append(seq)
                elif r['accepted']:
                    self.gp0.append(seq)
            else:
                raise ValueError('missing submission end')
        self.sha = digest.hexdigest()


def _parts(packet):
    op = packet['opcode']
    count = len(packet['header'])
    quad = 0x20 <= op < 0x40 and op & 8
    extra = 1 + bool(op & 4) + bool(op & 16) if quad else 0
    yield 'first', count - extra
    if quad:
        yield 'quad', extra
    if packet['kind'] == 'polyline':
        # Last GP0 word is the terminator, not a segment. Ignore the decoder's
        # bounded vertex preview and check every continuation on the wire.
        for _ in range(packet['vertexCount'] - 2):
            yield 'pline', 1 + int(packet['gouraud'])


class _Check:
    def __init__(self, index, rows):
        self.wire = index
        self.rows = rows
        self.current = next(rows, {})
        self.tracker = Tracker()
        self.pos = self.control = self.count = self.frame = self.seen = 0
        self.delayed = self.flushed = 0
        self.parts = Counter()
        self.kinds = Counter()
        self.flags = Counter()

    def controls(self, seen):
        # A GP1 may run between halves of a QUAD or while a draw waits in FIFO.
        w = self.wire
        while self.control < len(w.controls) and w.controls[self.control] < seen:
            word = w.words[w.controls[self.control]]
            self.tracker.accept(dict(port='gp1', opcode=word >> 24, header=[word], status='complete'))
            self.control += 1

    def packet(self, p):
        if p['port'] == 'gp1':
            return
        w = self.wire
        start = self.pos
        self.pos += p['words']
        require(self.pos <= len(w.gp0) and w.gp0[start] == p['firstSeq']
                and w.gp0[self.pos - 1] == p['lastSeq'], 'packet alignment')
        op = p['opcode']
        if op != 2 and not 0x20 <= op < 0xa0:
            self.controls(p['lastSeq'] + 1)
            self.tracker.accept(p)
            return
        require(p['status'] == 'complete', 'aborted primitive')
        for part, length in _parts(p):
            seqs = w.gp0[start:start + length].tolist()
            require(len(seqs) == length, 'short command')
            self.draw(p, part, seqs, start)
            start += length
        require(start + (p['kind'] == 'polyline') == self.pos, 'packet length')

    def draw(self, p, part, seqs, start):
        w, r = self.wire, self.current
        reset = bisect_left(w.resets, seqs[0])
        boundary = w.resets[reset] if reset < len(w.resets) else None
        if boundary is not None and (r.get('type') == 'end' or
                                     uint(r.get('seq')) and r['seq'] > boundary):
            # Only a suffix still fitting the actual 32-word FIFO can be
            # discarded. A submission alone cannot prove it was dispatched.
            require(bisect_left(w.gp0, boundary) - start <= 32, 'impossible FIFO flush')
            self.flushed += 1
            return
        require(r.keys() == DRAW and r['type'] == 'draw' and uint(r['index'])
                and r['index'] == self.count, 'missing or unordered dispatch')
        seen, frame = r['seen_words'], r['frame']
        require(uint(seen, len(w.words)) and seen >= self.seen and seen > seqs[-1]
                and (boundary is None or seen <= boundary)
                and bisect_left(w.gp0, seen) - start <= 32, 'dispatch FIFO position')
        upper = w.frames[seen] if seen < len(w.frames) else w.end
        require(uint(frame) and max(self.frame, w.frames[seen-1]) <= frame <= upper, 'dispatch frame')
        require(uint(r['seq']) and r['seq'] == p['firstSeq'] and r['part'] == part
                and uint(r['opcode']) and r['opcode'] == p['opcode']
                and _equal(r['seqs'], seqs) and _equal(r['words'], [w.words[i] for i in seqs]),
                'dispatch words or part')
        self.controls(seen)
        # Only first dispatch sets an embedded TPAGE. For a continuation or
        # VRAM copy, use a state-neutral fill to read the tracker snapshot.
        state = self.tracker.accept(p if part == 'first' and p['opcode'] < 0x80 else
                                    dict(port='gp0', opcode=2, header=[2 << 24], status='complete'))
        state['source'] = 'mednafen_dispatch'
        require(_equal(r['state'], state), 'dispatch state')
        self.flags.update(k for k, enabled in (
            ('dither', state['dither']), ('draw_to_display', state['draw_to_display']),
            ('force_mask', state['mask']['force']), ('check_mask', state['mask']['check']),
            ('texture_disabled', state['tpage']['texture_disabled']),
            ('display_disabled', state['display']['disabled'])) if enabled)
        self.delayed += int(frame > w.frames[seqs[-1]])
        self.kinds[p['kind']] += 1
        self.parts[part] += 1
        self.frame, self.seen = frame, seen
        self.count += 1
        self.current = next(self.rows, {})


def validate(submissions: Path, execution: Path, *, submissions_sha256=None, execution_sha256=None) -> dict:
    """Supply independently recorded SHA-256 pins when rechecking archived evidence."""
    wire = _Index(submissions)
    require(submissions_sha256 is None or submissions_sha256 == wire.sha, 'submission SHA-256')
    digest = sha256()
    with execution.open('rb') as stream:
        rows = _records(stream, digest)
        require(_equal(next(rows, {}), dict(wire.header, schema=SCHEMA)), 'dispatch header')
        check = _Check(wire, rows)
        decoded = decoder.decode(submissions, on_packet=check.packet)
        require(decoded['sha256'] == wire.sha and check.pos == len(wire.gp0), 'submission changed')
        end = dict(type='end', frames=wire.end, seen=check.count, written=check.count,
                   dropped=0, unlinked=0)
        require(_equal(check.current, end) and next(rows, None) is None, 'dispatch end or extra draw')
    require(execution_sha256 is None or execution_sha256 == digest.hexdigest(), 'dispatch SHA-256')
    return dict(qualification=False, header=wire.header, frames=wire.end,
                submissions_sha256=wire.sha, execution_sha256=digest.hexdigest(),
                words=len(wire.words), rejected=decoded['rejected'], draws=check.count,
                last_draw_frame=check.frame if check.count else None,
                trailing_frames=wire.end-check.frame if check.count else wire.end,
                parts=dict(check.parts), kinds=dict(check.kinds), state_flags=dict(check.flags),
                deferred_frames=check.delayed, possible_fifo_discards=check.flushed)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('submissions', type=Path)
    parser.add_argument('execution', type=Path)
    args = parser.parse_args()
    print(json.dumps(validate(args.submissions, args.execution), sort_keys=True))
