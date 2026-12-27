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

/* Reserve each band its worst-case space inside the output packet. Workers
 * can compress and checksum disjoint tile rows without temporary frames. */
struct dv_band {
    uint8_t *start;
    size_t size;
    unsigned count;
    uint32_t sum;
};

static inline struct dv_band dv_encode_band(uint8_t *packet, const uint16_t *pixels,
                                            const uint8_t *dirty, unsigned first, unsigned end)
{
    uint8_t *start = packet + DV_HEADER + first * (DV_TILE_BYTES + 4);
    size_t pos = 0;
    unsigned count = 0;
    for (unsigned i = first; i < end; ++i) {
        if (dirty && !dirty[i]) continue;
        unsigned runs = dv_pack_tile(start + pos + 4, pixels + dv_offset(i));
        dv_put16(start + pos, i);
        dv_put16(start + pos + 2, runs);
        pos += 4 + (runs ? runs * 4 : DV_TILE_BYTES);
        ++count;
    }
    return (struct dv_band){start, pos, count, dv_adler(0, start, pos)};
}

static inline size_t dv_finish_frame(uint8_t *packet, uint16_t sequence,
                                     const struct dv_band *bands, unsigned n)
{
    size_t size = 0;
    unsigned count = 0;
    for (unsigned i = 0; i < n; ++i) {
        count += bands[i].count;
        size += bands[i].size;
    }
    if (!count) return 0;
    packet[0] = 'D'; packet[1] = 'V'; packet[2] = 'F'; packet[3] = '1';
    dv_put16(packet + 4, sequence);
    dv_put16(packet + 6, count);
    dv_put32(packet + 8, size);
    uint32_t sum = dv_adler(1, packet, 12);
    uint32_t a = sum & 65535, b = sum >> 16;
    uint8_t *out = packet + DV_HEADER;
    for (unsigned i = 0; i < n; ++i) {
        const struct dv_band *part = &bands[i];
        if (!part->size) continue;
        /* A zero-seeded band's second sum needs the preceding first sum
         * once per byte. Reduce the length first to stay within uint32_t. */
        b = (b + (part->sum >> 16) + (uint32_t)(part->size % 65521) * a) % 65521;
        a = (a + (part->sum & 65535)) % 65521;
        if (out != part->start) memmove(out, part->start, part->size);
        out += part->size;
    }
    dv_put32(packet + 12, (b << 16) | a);
    return DV_HEADER + size;
}

/* dirty is one byte per tile, or NULL to send the whole surface. */
static inline size_t dv_encode(uint8_t packet[DV_MAX_PACKET], uint16_t sequence,
                               const uint16_t pixels[DV_PIXELS], const uint8_t *dirty)
{
    struct dv_band band = dv_encode_band(packet, pixels, dirty, 0, DV_TILES);
    return dv_finish_frame(packet, sequence, &band, 1);
}
#endif
