"""Compare test_dense.cpp stdout against independent hashlib digests."""
import hashlib
import sys


def expected():
    for rgb in (bytes(range(1, 10)) + bytes(3), bytes(range(1, 10)) + b'\xff'*3,
                bytes.fromhex('ff000000ff000000ff')):
        yield hashlib.sha256(rgb).hexdigest()
    outer = hashlib.sha256()
    for name, addr, size in [('cpu', 0x1f800000, 1024), ('cpu', 0x1fc00000, 524288),
                             ('ram', 0, 2097152), ('spu', 0, 524288), ('gpu', 0, 1048576)]:
        data = b''.join(bytes([(p >> 13) & 255])*8192 for p in range(addr, addr+size, 8192))[:size]
        h = hashlib.sha256(data)
        yield h.hexdigest()
        outer.update(f'{name}:{addr}:{size}:'.encode() + h.digest())
    yield outer.hexdigest()


if __name__ == '__main__':
    if sys.stdin.read().splitlines() != list(expected()):
        raise SystemExit('unexpected RGB or memory digest')
    print('3 RGB frames, 5 PSX windows and the combined memory digest matched')
