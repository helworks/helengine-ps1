"""Incremental Mode 2 Form 1 converter for small gameplay discs."""
from functools import lru_cache
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rerun"))
try:
    import disc
finally:
    sys.path.pop(0)

try:
    import numpy as np
except ImportError:
    np = None


@lru_cache(maxsize=1)
def _tables():
    # EDC is linear over XOR. Each byte contributes its CRC followed by
    # as many zero-byte updates as there are bytes remaining in the sector.
    crc = np.array(disc.CRC, dtype=np.uint32)
    contributions = np.empty((2056, 256), dtype=np.uint32)
    contributions[-1] = crc
    for i in range(2054, -1, -1):
        prev = contributions[i + 1]
        contributions[i] = (prev >> 8) ^ crc[prev & 255]

    # Precompute each column's contribution to the first parity symbol.
    # The second is the first XOR all bytes in the row.
    mul = np.array(disc.MUL2, dtype=np.uint8)
    div = np.array(disc.DIV3, dtype=np.uint8)
    values = np.arange(256, dtype=np.uint8)
    codes = []
    for rows, columns, major, minor, offset in disc.PARITY:
        row = np.arange(rows)
        column = np.arange(columns)[:, None]
        index = 12 + (row // 2 * major + row % 2 + column * minor) % (rows * columns)
        weights = np.empty((columns, 256), dtype=np.uint8)
        acc = mul
        for i in reversed(range(columns)):
            acc = mul[acc]
            weights[i] = div[acc ^ values]
        codes.append((index, column, weights, offset, rows))
    return contributions, codes


def _tails(users):
    # Mode 2 zeros the four address/mode bytes for ECC. Only the header
    # depends on LBA, so identical sectors can move without recomputing ECC.
    if np is None or len(users) <= 2:
        return [disc.sector(0, user)[2072:] for user in users]
    contributions, codes = _tables()
    blocks = np.zeros((len(users), 2352), dtype=np.uint8)
    blocks[:, 16:24] = np.frombuffer(disc.SUBHEADER, dtype=np.uint8)
    blocks[:, 24:2072] = np.frombuffer(b"".join(users), dtype=np.uint8).reshape(-1, 2048)
    edc = np.bitwise_xor.reduce(contributions[np.arange(2056), blocks[:, 16:2072]], axis=1)
    blocks[:, 2072:2076] = edc.astype("<u4").view(np.uint8).reshape(-1, 4)
    for index, column, weights, offset, rows in codes:
        data = blocks[:, index]
        p = np.bitwise_xor.reduce(weights[column, data], axis=1)
        blocks[:, offset:offset + rows] = p
        blocks[:, offset + rows:offset + 2 * rows] = p ^ np.bitwise_xor.reduce(data, axis=1)
    return [row.tobytes() for row in blocks[:, 2072:]]


class DiscConverter:
    """Keep only the last disc's unique user sectors and EDC/ECC bytes."""

    def __init__(self):
        self._cache = {}

    def prepare(self, source: Path, out: Path) -> Path:
        lease = disc.sweet_root()
        if (not out.is_absolute() or out == lease or not out.is_relative_to(lease)
                or out.resolve() != out or ".." in out.parts):
            raise ValueError("new absolute output directory under HELWORKS_SWEET_TEMP required")
        count = disc._count(source)
        image = (source / disc.BIN).read_bytes()
        if len(image) != count * 2048:
            raise ValueError("disc size changed during conversion")
        users = [image[i:i+2048] for i in range(0, len(image), 2048)]
        missing = list(dict.fromkeys(user for user in users if user not in self._cache))
        tails = {user: self._cache[user] for user in users if user in self._cache}
        for start in range(0, len(missing), 512):
            batch = missing[start:start+512]
            tails.update(zip(batch, _tails(batch), strict=True))
        raw = b"".join(disc._header(lba) + user + tails[user] for lba, user in enumerate(users))
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        track, cue = out / disc.BIN, out / disc.CUE
        with track.open("xb") as stream:
            stream.write(raw)
        with cue.open("xb") as stream:
            stream.write(disc.RAW)
        if track.read_bytes() != raw or cue.read_bytes() != disc.RAW:
            raise ValueError("raw disc readback mismatch")
        self._cache = tails
        return cue
