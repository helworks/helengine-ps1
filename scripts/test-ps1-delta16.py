"""Pipe fixtures to the native PS1 decoder test, without storing raw assets."""
from array import array
import random
import struct
import subprocess
import sys

from ps1_delta16 import encode


def fixture(data, words, pad=0, *, linked=False):
    encoded = encode(data, words, linked=linked)+bytes(pad)
    return struct.pack('<III', words, len(data)//(words*2), len(encoded))+data+encoded


def cases():
    if sys.byteorder != 'little':
        raise RuntimeError('This host fixture uses little-endian signed shorts')
    for invalid, words in ((b'',1), (b'\0\0',0), (b'abc',1), (b'\0\0',4097),
                           (bytes(131072),1), (bytes(18),4)):
        try:
            encode(invalid,words)
        except ValueError:
            continue
        raise AssertionError('Invalid input accepted')
    rng = random.Random(26243)
    # One 12-channel group per joint, plus a short final group. Include
    # wraparound and a perfectly linear track with a zero-bit prediction.
    for words in (12, 24, 25, 59*12):
        for step in (1, -33, 125, -414, 1501, -13007, 32767):
            data = array('h', (((frame*step + 13*i + 32768) & 65535)-32768
                               for frame in range(32) for i in range(words)))
            yield fixture(data.tobytes(), words, words % 4)
    # A shared displacement can wrap signed endpoints and can be applied
    # to a short final group. Interleave linked and independent groups.
    for words in (13, 17, 23, 24, 25, 36, 59*12, 4096):
        for step in (1, 137, -32768):
            data = array('h', (((frame*step + 313*i + (frame*frame*(i%3) if i//12%3==2 else 0)
                                  + 32768) & 65535)-32768 for frame in range(8) for i in range(words)))
            raw = data.tobytes()
            assert len(encode(raw,words,linked=True)) <= len(encode(raw,words))
            yield fixture(raw, words, words%4, linked=True)
    for width in range(1, 17):
        words = 53
        data = array('h', [0]*words)
        # Negative 2**(width-1) has a ZigZag code with exactly width bits.
        data.extend((-(1 << (width-1)) if i < 12 else (i & 1) for i in range(words)))
        yield fixture(data.tobytes(), words)
    for words in (1,2,3,4,7,8,9,12,13,16,31,32,33,60,660,684,744,1536,4096):
        for count in (1,2,3,17,43):
            earlier = [rng.randint(-32768,32767) for _ in range(words)]
            values = array('h', earlier)
            for frame in range(1,count):
                if frame % 5 == 1:
                    row = earlier
                elif frame % 5 == 2:
                    row = [rng.randint(-32768,32767) for _ in earlier]
                else:
                    row = [max(-32768,min(32767,x+rng.randint(-128,127))) for x in earlier]
                    if frame % 5 == 3:
                        row[-1] = -32768 if row[-1] > 0 else 32767
                values.extend(row)
                earlier = row
            yield fixture(values.tobytes(),words,count%4)
            yield fixture(values.tobytes(),words,count%4,linked=True)


if __name__ == '__main__':
    inputs = list(cases())
    result = subprocess.run([sys.argv[1], '--check'],input=b''.join(inputs),
                            stdout=subprocess.PIPE,check=True)
    print(result.stdout.decode().strip())
    if result.stdout != f'DELTA16_OK cases={len(inputs)}\n'.encode():
        raise RuntimeError('Incomplete native decoder run')
