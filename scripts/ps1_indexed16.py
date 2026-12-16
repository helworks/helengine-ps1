"""Losslessly index one page of PS1 VRAM words without changing bit 15."""
from struct import iter_unpack, pack

MAX_PIXELS = 4096


def encode(pixels):
    """Return a little-endian count and a raw page or palette and byte indices."""
    if not 0 < len(pixels) <= 2 * MAX_PIXELS or len(pixels) % 2:
        raise ValueError("expected 1..4096 little-endian texels")
    palette = {}
    indices = bytearray()
    for value, in iter_unpack('<H', pixels):
        index = palette.setdefault(value, len(palette))
        if index >= 256 or 2 * len(palette) >= len(pixels) // 2:
            return bytes(2) + bytes(pixels)
        indices.append(index)
    return pack(f'<H{len(palette)}H', len(palette), *palette) + indices
