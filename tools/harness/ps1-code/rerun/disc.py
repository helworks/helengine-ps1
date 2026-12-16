"""Single-track PS1 Code discs. Only the 2048-byte user data comes from the build.

The caller supplies a verified Sweet Storage lease in HELWORKS_SWEET_TEMP.
Framing follows the historical docs/codex/ps1/scripts/to2352.py converter.
"""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "iteration"))
try:
    from hot_codegen.client import sweet_root
finally:
    sys.path.pop(0)

CUE = "helengine_ps1.cue"
BIN = "helengine_ps1.bin"
SOURCE = b'FILE "helengine_ps1.bin" BINARY\n  TRACK 01 MODE2/2048\n    INDEX 01 00:00:00\n'
RAW = SOURCE.replace(b"2048", b"2352")
SYNC = b"\x00" + b"\xff" * 10 + b"\x00"
SUBHEADER = b"\x00\x00\x08\x00" * 2
# Major count, minor count, major stride, minor stride, parity position.
PARITY = ((86, 24, 2, 86, 2076), (52, 43, 86, 88, 2248))


def _tables():
    forward, inverse, crc = [0]*256, [0]*256, [0]*256
    for i in range(256):
        forward[i] = (i << 1) ^ (0x11D if i & 128 else 0)
        inverse[forward[i] ^ i] = i
        e = i
        for _ in range(8):
            e = (e >> 1) ^ (0xD8018001 if e & 1 else 0)
        crc[i] = e
    return forward, inverse, crc


MUL2, DIV3, CRC = _tables()


def _edc(data):
    acc = 0
    for byte in data:
        acc = (acc >> 8) ^ CRC[(acc ^ byte) & 255]
    return acc


def _header(lba):
    # The first track begins at absolute MSF 00:02:00.
    minute, rest = divmod(lba + 150, 60 * 75)
    second, frame = divmod(rest, 75)
    if not 0 <= minute <= 99 or lba < 0:
        raise ValueError("address outside BCD range")
    msf = bytes((v // 10) * 16 + v % 10 for v in (minute, second, frame))
    return SYNC + msf + b"\x02" + SUBHEADER


def _parity(block, verify):
    # Address and mode are zero in both Mode 2 codes. Q covers P as well.
    for rows, columns, major, minor, offset in PARITY:
        size = rows * columns
        for row in range(rows):
            pos = (row // 2) * major + (row & 1)
            acc = xor = 0
            for _ in range(columns):
                byte = block[12 + pos]
                acc = MUL2[acc ^ byte]
                xor ^= byte
                pos = (pos + minor) % size
            if verify:
                # Both Reed-Solomon syndromes must vanish with stored parity.
                p, q = block[offset + row], block[offset + rows + row]
                if xor ^ p ^ q or MUL2[acc ^ p] ^ q:
                    raise ValueError("ECC " + ("P" if rows == 86 else "Q"))
            else:
                p = DIV3[MUL2[acc] ^ xor]
                block[offset + row] = p
                block[offset + rows + row] = p ^ xor


def sector(lba, user):
    if len(user) != 2048:
        raise ValueError("incomplete user sector")
    block = bytearray(2352)
    block[16:24] = SUBHEADER
    block[24:2072] = user
    block[2072:2076] = _edc(block[16:2072]).to_bytes(4, "little")
    _parity(block, False)
    block[:24] = _header(lba)
    return bytes(block)


def _count(source):
    for member in (source / CUE, source / BIN):
        if member.is_symlink() or not member.is_file():
            raise ValueError("expected regular disc member " + member.name)
    if (source / CUE).read_bytes().replace(b"\r\n", b"\n") != SOURCE:
        raise ValueError("expected helengine_ps1.bin in a single MODE2/2048 track")
    count, remainder = divmod((source / BIN).stat().st_size, 2048)
    if remainder or not count:
        raise ValueError("empty or partial MODE2/2048 track")
    _header(count - 1)
    return count


def verify(source: Path, cue: Path) -> None:
    """Validate framing, user bytes, EDC and both parity codes on disk."""
    count = _count(source)
    if cue.name != CUE or cue.read_bytes() != RAW:
        raise ValueError("invalid MODE2/2352 cue")
    with (source / BIN).open("rb") as src, cue.with_suffix(".bin").open("rb") as raw:
        for lba in range(count):
            block = bytearray(raw.read(2352))
            if len(block) != 2352 or block[:24] != _header(lba):
                raise ValueError(f"sector {lba}: framing")
            if block[24:2072] != src.read(2048):
                raise ValueError(f"sector {lba}: user data")
            if _edc(block[16:2076]):
                raise ValueError(f"sector {lba}: EDC")
            block[12:16] = bytes(4)
            _parity(block, True)
        if raw.read(1) or src.read(1):
            raise ValueError("unexpected trailing data")


def prepare(source: Path, out: Path) -> Path:
    """Write a new raw disc under the lease, then read it back before returning."""
    lease = sweet_root()
    if (not out.is_absolute() or out == lease or not out.is_relative_to(lease)
            or out.resolve() != out or ".." in out.parts):
        raise ValueError("new absolute output directory under HELWORKS_SWEET_TEMP required")
    count = _count(source)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (source / BIN).open("rb") as src, (out / BIN).open("xb") as dest:
        for lba in range(count):
            dest.write(sector(lba, src.read(2048)))
    cue = out / CUE
    with cue.open("xb") as stream:
        stream.write(RAW)
    verify(source, cue)
    return cue
