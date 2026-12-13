/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* USB Mass Storage Class, bulk-only SCSI, LUN 0. Read-only by design. */
#include "usb_storage.h"
#include <string.h>

static uint32_t big32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}

static unsigned little16(const uint8_t *p) {
    return (unsigned)p[0] | ((unsigned)p[1] << 8);
}

static int descriptor(struct tv_usb_host *h, unsigned address, unsigned mps, unsigned type,
                      uint8_t *data, unsigned size) {
    uint8_t setup[8] = {0x80, 6, 0, type, 0, 0, size, size >> 8};
    return h->control(h->context, address, mps, setup, data) == (int)size;
}

static int configure(struct tv_msc *d) {
    struct tv_usb_host *h = &d->host;
    uint8_t desc[512];
    if (!descriptor(h, 0, 8, 1, desc, 8) || desc[0] != 18 || desc[1] != 1) return -1;
    unsigned mps = desc[7];
    if (mps != 8 && mps != 16 && mps != 32 && mps != 64) return -1;
    const uint8_t address[8] = {0, 5, 1};
    if (h->control(h->context, 0, mps, address, NULL)) return -1;
    h->wait_ms(h->context, 10);
    if (!descriptor(h, 1, mps, 2, desc, 9) || desc[0] != 9 || desc[1] != 2) return -1;
    unsigned length = little16(desc+2);
    if (length < 32 || length > sizeof(desc) || !descriptor(h, 1, mps, 2, desc, length) ||
        desc[0] != 9 || desc[1] != 2 || little16(desc+2) != length || !desc[5]) return -1;
    int found = 0;
    for (unsigned i = 9; i < length;) {
        const uint8_t *p = desc+i;
        if (length-i < 2 || p[0] < 2 || p[0] > length-i) return -1;
        if (p[1] == 4) {
            if (found) break;
            if (p[0] < 9) return -1;
            found = !p[3] && p[4] == 2 && p[5] == 8 && p[6] == 6 && p[7] == 0x50;
        } else if (found && p[1] == 5) {
            if (p[0] < 7 || !(p[2] & 15) || (p[2] & 0x70) || (p[3] & 3) != 2) return -1;
            unsigned size = little16(p+4);
            if (size != 8 && size != 16 && size != 32 && size != 64 && size != 512) return -1;
            if (p[2] & 128) {
                if (d->in) return -1;
                d->in = p[2];
                d->in_size = size;
            } else {
                if (d->out) return -1;
                d->out = p[2];
                d->out_size = size;
            }
        }
        i += p[0];
    }
    if (!d->in || !d->out) return -1;
    const uint8_t config[8] = {0, 9, desc[5]};
    return h->control(h->context, 1, mps, config, NULL) ? -1 : 0;
}

/* 0 = complete, 1 = device check condition, -1 = transport failure.
 * A transport error requires a new port reset and enumeration. */
static int command(struct tv_msc *d, const uint8_t *cdb, unsigned cdb_size, unsigned bytes) {
    struct tv_usb_host *h = &d->host;
    uint8_t cbw[31] = {'U','S','B','C'};
    uint8_t csw[13];
    if (bytes > sizeof(d->cache) || cdb_size > 16) return -1;
    ++d->tag;
    for (unsigned i = 0; i < 4; ++i) {
        cbw[4+i] = d->tag >> (8*i);
        cbw[8+i] = bytes >> (8*i);
    }
    cbw[12] = bytes ? 128 : 0;
    cbw[14] = cdb_size;
    memcpy(cbw+15, cdb, cdb_size);
    if (h->bulk(h->context, 1, d->out, d->out_size, cbw, 31) != 31) return -1;
    if (bytes && h->bulk(h->context, 1, d->in, d->in_size, d->cache, bytes) != (int)bytes)
        return -1;
    if (h->bulk(h->context, 1, d->in, d->in_size, csw, 13) != 13 ||
        memcmp(csw, "USBS", 4) || memcmp(csw+4, cbw+4, 4) || big32(csw+8) || csw[12] > 1)
        return -1;
    return csw[12];
}

int tv_msc_open(struct tv_msc *disk, const struct tv_usb_host *host) {
    if (!disk || !host || !host->wait_ms || !host->control || !host->bulk) return -1;
    memset(disk, 0, sizeof(*disk));
    disk->host = *host;
    if (configure(disk)) return -1;
    const uint8_t inquiry[6] = {0x12, 0, 0, 0, 36};
    const uint8_t ready[6] = {0};
    const uint8_t sense[6] = {3, 0, 0, 0, 18};
    const uint8_t capacity[10] = {0x25};
    if (command(disk, inquiry, 6, 36) || disk->cache[0] != 0) return -1;
    for (unsigned retry = 0; ; ++retry) {
        int rc = command(disk, ready, 6, 0);
        if (!rc) break;
        if (rc < 0 || retry == 9 || command(disk, sense, 6, 18)) return -1;
        host->wait_ms(host->context, 100);
    }
    if (command(disk, capacity, 10, 8) || big32(disk->cache+4) != 512) return -1;
    uint32_t last = big32(disk->cache);
    if (last == UINT32_MAX) return -1;
    disk->sectors = last + 1;
    return 0;
}

int tv_msc_sector(void *ctx, uint32_t lba, uint8_t *out) {
    struct tv_msc *d = ctx;
    if (!d || !out || lba >= d->sectors) return -1;
    if (!lba || lba < d->first || lba - d->first >= d->count) {
        /* A fresh mount always re-reads sector zero, even at confirmation. */
        unsigned count = sizeof(d->cache)/512;
        if (count > d->sectors-lba) count = d->sectors-lba;
        uint8_t read10[10] = {0x28, 0, lba >> 24, lba >> 16, lba >> 8, lba, 0, 0, count};
        d->count = 0;
        if (command(d, read10, sizeof(read10), count*512)) {
            d->sectors = 0;
            return -1;
        }
        d->first = lba;
        d->count = count;
    }
    memcpy(out, d->cache+(lba-d->first)*512, 512);
    return 0;
}
