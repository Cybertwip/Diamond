/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Freestanding receiver. Reads one tile at a time across arbitrary USB
 * transfer boundaries. No allocation, libc, device addresses or OS calls. */
#include "stream.h"

static int take(dv_read_fn read_bytes, void *ctx, uint8_t *dst, size_t len)
{
    size_t done = 0;
    while (done < len) {
        int n = read_bytes(ctx, dst + done, len - done);
        if (n < 0 || (size_t)n > len - done) return DV_IO;
        if (!n) return done ? DV_INVALID : DV_END;
        done += n;
    }
    return DV_FRAME;
}

static int unpack(uint16_t *dst, const uint8_t *data, unsigned runs)
{
    if (!runs) {
        for (unsigned y = 0; y < DV_TH; ++y)
            for (unsigned x = 0; x < DV_TW; ++x)
                dst[y * DV_WIDTH + x] = dv_get16(data + 2 * (y * DV_TW + x));
        return 1;
    }
    unsigned pos = 0;
    for (unsigned i = 0; i < runs; ++i) {
        unsigned len = dv_get16(data + 4 * i);
        uint16_t color = dv_get16(data + 4 * i + 2);
        if (!len || len > DV_TILE_PIXELS - pos) return 0;
        while (len--) {
            dst[(pos / DV_TW) * DV_WIDTH + (pos % DV_TW)] = color;
            ++pos;
        }
    }
    return pos == DV_TILE_PIXELS;
}

int dv_receive(struct dv_receiver *rx, dv_read_fn read_bytes, void *ctx)
{
    uint8_t buf[DV_TILE_BYTES];
    int rc = take(read_bytes, ctx, buf, DV_HEADER);
    int had_base = rx->valid;
    rx->valid = 0;
    if (rc != DV_FRAME) return rc;
    if (buf[0] != 'D' || buf[1] != 'V' || buf[2] != 'F' || buf[3] != '1')
        return DV_INVALID;
    uint16_t sequence = dv_get16(buf + 4);
    unsigned count = dv_get16(buf + 6);
    uint32_t left = dv_get32(buf + 8), expected = dv_get32(buf + 12);
    if (!count || count > DV_TILES || left < count * 8 || left > count * (4 + DV_TILE_BYTES))
        return DV_INVALID;
    if (count != DV_TILES && (!had_base || sequence != (uint16_t)(rx->sequence + 1)))
        return DV_INVALID;
    uint32_t sum = dv_adler(1, buf, 12);
    unsigned next = 0;
    for (unsigned n = 0; n < count; ++n) {
        if (left < 8) return DV_INVALID;
        rc = take(read_bytes, ctx, buf, 4);
        if (rc != DV_FRAME) return rc == DV_END ? DV_INVALID : rc;
        unsigned index = dv_get16(buf), runs = dv_get16(buf + 2);
        if (index < next || index >= DV_TILES || runs >= DV_TILE_BYTES / 4)
            return DV_INVALID;
        next = index + 1;
        unsigned size = runs ? 4 * runs : DV_TILE_BYTES;
        if (size + 4 > left) return DV_INVALID;
        left -= size + 4;
        sum = dv_adler(sum, buf, 4);
        rc = take(read_bytes, ctx, buf, size);
        if (rc != DV_FRAME) return rc == DV_END ? DV_INVALID : rc;
        if (!unpack(rx->pixels + dv_offset(index), buf, runs)) return DV_INVALID;
        sum = dv_adler(sum, buf, size);
    }
    if (left || sum != expected) return DV_INVALID;
    rx->sequence = sequence;
    rx->valid = 1;
    return DV_FRAME;
}
