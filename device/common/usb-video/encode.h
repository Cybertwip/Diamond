/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_VIDEO_ENCODE_H
#define DIAMOND_VIDEO_ENCODE_H

#include "stream.h"
#include <string.h>

static inline void dv_put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static inline void dv_put32(uint8_t *p, uint32_t v)
{
    dv_put16(p, (uint16_t)v);
    dv_put16(p + 2, (uint16_t)(v >> 16));
}

/* Abandon run encoding as soon as it would cost as much as raw pixels. */
static unsigned dv_pack_tile(uint8_t *out, const uint16_t *src)
{
    unsigned runs = 0, length = 0;
    uint16_t color = src[0];
    for (unsigned y = 0; y < DV_TH; ++y) {
        for (unsigned x = 0; x < DV_TW; ++x) {
            uint16_t pixel = src[y * DV_WIDTH + x];
            if (pixel != color) {
                if (runs + 2 >= DV_TILE_BYTES / 4) {
                    for (unsigned row = 0; row < DV_TH; ++row) {
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
                        memcpy(out + 2 * row * DV_TW, src + row * DV_WIDTH, 2 * DV_TW);
#else
                        for (unsigned col = 0; col < DV_TW; ++col)
                            dv_put16(out + 2 * (row * DV_TW + col), src[row * DV_WIDTH + col]);
#endif
                    }
                    return 0;
                }
                dv_put16(out + 4 * runs, length);
                dv_put16(out + 4 * runs++ + 2, color);
                color = pixel;
                length = 0;
            }
            ++length;
        }
    }
    dv_put16(out + 4 * runs, length);
    dv_put16(out + 4 * runs + 2, color);
    return runs + 1;
}

/* dirty is one byte per tile, or NULL to send the whole surface. */
static size_t dv_encode(uint8_t packet[DV_MAX_PACKET], uint16_t sequence,
                        const uint16_t pixels[DV_PIXELS], const uint8_t *dirty)
{
    size_t pos = DV_HEADER;
    unsigned count = 0;
    for (unsigned i = 0; i < DV_TILES; ++i) {
        if (dirty && !dirty[i]) continue;
        unsigned runs = dv_pack_tile(packet + pos + 4, pixels + dv_offset(i));
        dv_put16(packet + pos, i);
        dv_put16(packet + pos + 2, runs);
        pos += 4 + (runs ? runs * 4 : DV_TILE_BYTES);
        ++count;
    }
    if (!count) return 0;
    packet[0] = 'D'; packet[1] = 'V'; packet[2] = 'F'; packet[3] = '1';
    dv_put16(packet + 4, sequence);
    dv_put16(packet + 6, count);
    dv_put32(packet + 8, pos - DV_HEADER);
    dv_put32(packet + 12, dv_adler(dv_adler(1, packet, 12), packet + DV_HEADER, pos - DV_HEADER));
    return pos;
}
#endif
