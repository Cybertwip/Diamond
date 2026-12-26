// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#ifndef MVII_FEED_LZ4_H
#define MVII_FEED_LZ4_H

#include <stdint.h>

// Decode one independent LZ4 block. Input is right-aligned in the same
// SRAM buffer as output. Bound every copy against unread input and output.
static int feed_lz4_length(const uint8_t **src, const uint8_t *end,
                           uint32_t nibble, uint32_t limit, uint32_t *length) {
    uint32_t n = nibble;
    if (n == 15u) {
        uint32_t extra;
        do {
            if (*src == end) return 0;
            extra = *(*src)++;
            n += extra;
            if (n > limit) return 0;
        } while (extra == 255u);
    }
    *length = n;
    return n <= limit;
}

static int feed_lz4_decode(uint8_t *out, uint32_t size,
                           const uint8_t *src, const uint8_t *end) {
    uint32_t pos = 0;
    while (src < end) {
        uint32_t token = *src++;
        uint32_t length;
        if (!feed_lz4_length(&src, end, token >> 4, size - pos, &length) ||
            (uint32_t)(end - src) < length || out + pos > src) return 0;
        while (length--) out[pos++] = *src++;
        if (src == end) return pos == size;
        if (end - src < 2 || size - pos < 4u) return 0;
        uint32_t offset = (uint32_t)src[0] | ((uint32_t)src[1] << 8);
        src += 2;
        if (!offset || offset > pos ||
            !feed_lz4_length(&src, end, token & 15u, size - pos - 4u, &length))
            return 0;
        length += 4;
        if (out + pos + length > src) return 0;
        // Long uniform runs are common in padded images. Expand them
        // with aligned word stores, keeping the same input/output bounds.
        if (offset == 1u && length >= 16u) {
            typedef uint32_t word __attribute__((may_alias));
            uint32_t fill = (uint32_t)out[pos - 1u] * 0x01010101u;
            while ((uintptr_t)(out + pos) & 3u) {
                out[pos++] = (uint8_t)fill;
                --length;
            }
            while (length >= 4u) {
                *(word *)(out + pos) = fill;
                pos += 4u;
                length -= 4u;
            }
        }
        while (length--) {
            out[pos] = out[pos - offset];
            ++pos;
        }
    }
    return 0;
}
#endif
