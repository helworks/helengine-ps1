"""Encode exact signed 16-bit rows for helengine::ps1::Ps1Delta16.

The owning asset stores the dimensions. Input samples are little-endian.
"""
from array import array
import struct
import sys

MAX_WORDS = 4096


def _pack_groups(values, index, words, linear, linked):
    """Encode signed 16-bit residuals at one bit width per 12 components."""
    out = bytearray()
    for j in range(index, index+words, 12):
        codes = []
        width = 0
        for k in range(j, min(j+12, index+words)):
            estimate = values[k-words]
            if linear:
                estimate = estimate*2-values[k-2*words]
            diff = ((values[k]-estimate+32768) & 65535)-32768
            code = (diff << 1) ^ (diff >> 15)
            codes.append(code)
            width = max(width, code.bit_length())
        flag = 0
        if linked and j != index and width:
            # Neighbouring transforms often share the same movement. The
            # preceding group is already decoded, including in a linear row.
            other = []
            bits = 0
            for k in range(j, min(j+12, index+words)):
                estimate = values[k-words]+values[k-12]-values[k-12-words]
                diff = ((values[k]-estimate+32768) & 65535)-32768
                code = (diff << 1) ^ (diff >> 15)
                other.append(code)
                bits = max(bits, code.bit_length())
            if (bits*len(other)+7)//8 < (width*len(codes)+7)//8:
                codes, width, flag = other, bits, 0x20
        out.append(flag | width)
        bits = 0
        for code in reversed(codes):
            bits = (bits << width) | code
        out.extend(bits.to_bytes((width*len(codes)+7)//8, 'little'))
    return out


def encode(rows, words, *, linked=False):
    """Optionally predict from the previous group. Allow 0..3 bytes of padding."""
    if not isinstance(words, int) or not 0 < words <= MAX_WORDS:
        raise ValueError("invalid channel count")
    raw = memoryview(rows).cast('B')
    stride = 2 * words
    if len(raw) % stride or not 1 <= len(raw) // stride <= 65535:
        raise ValueError("expected 1..65535 whole rows")
    output = bytearray(raw[:stride])
    values = array('h')
    values.frombytes(raw)
    if sys.byteorder != 'little':
        values.byteswap()
    for index in range(words, len(values), words):
        if raw[2*index:2*index+stride] == raw[2*index-stride:2*index]:
            output.extend(b'\x00\x00')
            continue
        row = bytearray()
        for start in range(index, index + words, 8):
            pos = len(row)
            row.append(0)
            for k in range(start, min(start + 8, index + words)):
                value = values[k]
                delta = value - values[k - words]
                if -128 <= delta <= 127:
                    row.append(delta & 255)
                else:
                    row[pos] |= 1 << (k - start)
                    row.extend((value & 255, value >> 8 & 255))
        mode = 0
        for linear in (False, True):
            if linear and index < 2*words:
                continue
            packed = _pack_groups(values, index, words, linear, linked)
            if len(packed) < len(row):
                row = packed
                mode = 0xc000 if linear else 0x4000
        if len(row) >= stride:
            output.extend(b'\xff\xff')
            output.extend(raw[2*index:2*index+stride])
        else:
            output.extend(struct.pack('<H', mode | len(row)))
            output.extend(row)
    return bytes(output)
