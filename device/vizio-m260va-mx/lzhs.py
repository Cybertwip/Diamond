# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Read the MT5387 LZHS members used in the Vizio VA NOR image."""
import struct

HEADER = struct.Struct("<IIB7s")
# Largest expansion possible in this variant is 34 bytes per backreference.
# Both the loader and main image expand well below this board-specific bound.
MAX_OUTPUT = 16 * 1024 * 1024


def _codebook(widths):
    """Expand canonical Huffman lengths into a fixed-width decoding table."""
    bits = max(widths)
    table = []
    for symbol in sorted(range(len(widths)), key=widths.__getitem__):
        length = widths[symbol]
        table.extend([(symbol, length)] * (1 << (bits - length)))
    assert len(table) == 1 << bits
    return table


# MediaTek's fixed canonical code lengths, in symbol order (hexadecimal).
# Format reference: Smx and lprot, https://github.com/openlgtv/epk2extract/tree/master/include/lzhs
_WIDTHS = (
    "5567777777788888788989997888699967788899788988997889999989999999"
    "787799897778889999999aaa999a9aaa7888889a68999999798999aa7999aaaa"
    "78999aaa88999aaa888aaaaa7899aaaa88aaaaab8999aabb8aaba8ababbba8bb"
    "89aaabbb99ababbb6699a9bb99aa9abb699aa997999aaaaa78bbab9989999987"
    "45666788899aaaabbbbbbccccdcdcdd8"
)
_SYMBOL = _codebook([int(c, 16) for c in _WIDTHS])
_DISTANCE = _codebook([2, 3, 4] + [5] * 7 + [6] * 22)


def _restore_thumb_calls(data):
    # The encoder makes the Thumb BL target relative to the start of the
    # member. Restore the signed halfword displacement from the PC.
    i = 0
    while i + 4 <= len(data):
        if data[i + 1] & 0xf8 == 0xf0 and data[i + 3] & 0xf8 == 0xf8:
            hi, lo = struct.unpack_from("<HH", data, i)
            target = ((hi & 0x7ff) << 11) | (lo & 0x7ff)
            relative = target - (i + 4) // 2
            struct.pack_into("<HH", data, i, 0xf000 | (relative >> 11 & 0x7ff),
                             0xf800 | (relative & 0x7ff))
            i += 4
        else:
            i += 2


def decode(member):
    """Require an exact, unpadded member. Validate the restored code before returning it."""
    if len(member) < HEADER.size:
        raise ValueError("Truncated LZHS header")
    size, packed, checksum, reserved = HEADER.unpack_from(member)
    if not 0 < size <= MAX_OUTPUT or not packed or reserved != bytes(7):
        raise ValueError("Invalid LZHS header")
    if packed != len(member) - HEADER.size:
        raise ValueError("Inconsistent LZHS member size")

    # Read ahead up to 13 bits from any bit alignment. The final symbol can
    # need a zero-extended lookup, but must consume only actual input bits.
    data = member[HEADER.size:] + bytes(3)
    output = bytearray(4096)
    limit = len(output) + size
    bit = 0
    while len(output) < limit:
        if bit >= packed * 8:
            raise ValueError("Truncated LZHS symbol stream")
        i = bit >> 3
        window = data[i] << 16 | data[i + 1] << 8 | data[i + 2]
        symbol, width = _SYMBOL[(window >> (11 - (bit & 7))) & 8191]
        bit += width
        if symbol < 256:
            output.append(symbol)
            continue
        if bit >= packed * 8:
            raise ValueError("Missing LZHS distance")
        i = bit >> 3
        window = data[i] << 16 | data[i + 1] << 8 | data[i + 2]
        high, width = _DISTANCE[(window >> (18 - (bit & 7))) & 63]
        low = (window >> (17 - (bit & 7) - width)) & 127
        bit += width + 7
        distance = (high << 7 | low) or 4096
        length = symbol - 256 + 3
        # Runs that overlap the output repeat the referenced bytes.
        start = len(output) - distance
        run = output[start:start + length]
        if length > distance:
            run = (run * ((length + distance - 1) // distance))[:length]
        output.extend(run)
    if len(output) != limit or (bit + 7) // 8 != packed:
        raise ValueError("LZHS input or output length mismatch")
    del output[:4096]
    _restore_thumb_calls(output)
    if sum(output) & 255 != checksum:
        raise ValueError("Incorrect LZHS checksum")
    return output
