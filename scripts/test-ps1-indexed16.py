"""Compare little-endian page encoders against the PS1 C++ reader."""
from random import Random
import struct
import subprocess
import sys

from ps1_indexed16 import encode


def cases():
    for raw in (b'', b'x', bytes(8194)):
        try:
            encode(raw)
        except ValueError:
            continue
        else:
            raise AssertionError("Invalid page accepted")
    random = Random(0xC1A)
    for n in (1, 2, 3, 7, 31, 256, 511, 2048, 4096):
        for count in (1, 2, 7, 63, 128, 255, 256, 257, 4096):
            palette = random.sample(range(65536), count)
            data = struct.pack(f'<{n}H', *(palette[i%count] for i in range(n)))
            packed = encode(data)
            colors = min(n, count)
            expected = colors if colors <= 256 and 2*colors < n else 0
            assert struct.unpack_from('<H', packed)[0] == expected
            assert len(packed) <= 2+len(data)
            yield struct.pack('<II', n, len(packed))+data+packed


if __name__ == '__main__':
    records = list(cases())
    result = subprocess.run([sys.argv[1], '--check'], input=b''.join(records),
                            check=True, stdout=subprocess.PIPE)
    assert result.stdout == f'INDEXED16_OK cases={len(records)}\n'.encode()
    print(result.stdout.decode().strip())
