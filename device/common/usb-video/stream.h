/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Diamond video over an ordered byte stream. All wire integers are little endian.
 * Header: "DVF1", u16 sequence, u16 tile count, u32 body bytes, u32 Adler-32
 * over the first 12 bytes and body. A complete tile set starts a new sequence.
 * Tiles in increasing raster order: u16 index, u16 number of (u16 length,
 * u16 RGB565) runs. Zero runs means a raw tile in row-major order.
 */
#ifndef DIAMOND_VIDEO_STREAM_H
#define DIAMOND_VIDEO_STREAM_H

#include <stddef.h>
#include <stdint.h>

enum {
    DV_WIDTH = 640, DV_HEIGHT = 480, DV_PIXELS = DV_WIDTH * DV_HEIGHT,
    DV_TW = 32, DV_TH = 16, DV_COLS = DV_WIDTH / DV_TW,
    DV_TILE_PIXELS = DV_TW * DV_TH, DV_TILES = DV_PIXELS / DV_TILE_PIXELS,
    DV_HEADER = 16, DV_TILE_BYTES = DV_TILE_PIXELS * 2,
    DV_MAX_PACKET = DV_HEADER + DV_TILES * (4 + DV_TILE_BYTES)
};

static inline uint16_t dv_get16(const uint8_t *p)
{
    return (uint16_t)(p[0] | ((uint32_t)p[1] << 8));
}

static inline uint32_t dv_get32(const uint8_t *p)
{
    return dv_get16(p) | ((uint32_t)dv_get16(p + 2) << 16);
}

static inline size_t dv_offset(unsigned tile)
{
    return (tile / DV_COLS) * DV_TH * DV_WIDTH + (tile % DV_COLS) * DV_TW;
}

static inline uint32_t dv_adler(uint32_t sum, const uint8_t *p, size_t bytes)
{
    uint32_t a = sum & 65535, b = sum >> 16;
    while (bytes) {
        /* Reduce before the largest possible partial sum overflows. */
        size_t n = bytes > 5552 ? 5552 : bytes;
        bytes -= n;
        while (n--) { a += *p++; b += a; }
        a %= 65521;
        b %= 65521;
    }
    return (b << 16) | a;
}

/* Only present pixels after DV_FRAME. The staging surface must be separate
 * from the visible scanout. Discard the transport on failure and start the
 * next connection with a zero-initialized receiver and a complete frame. */
struct dv_receiver {
    uint16_t pixels[DV_PIXELS];
    uint16_t sequence;
    uint8_t valid;
};

enum dv_result { DV_IO = -2, DV_INVALID = -1, DV_END = 0, DV_FRAME = 1 };
/* Return up to capacity bytes, zero at EOF, negative on I/O failure. */
typedef int (*dv_read_fn)(void *ctx, uint8_t *dst, size_t capacity);
int dv_receive(struct dv_receiver *rx, dv_read_fn read_bytes, void *ctx);

#endif
