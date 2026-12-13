/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include <stdint.h>

/* Single, reset, directly attached device on a dedicated host port.
 * Transfers return the number of bytes transferred, or a negative error.
 * The controller owns data toggles, transfer timeouts and DMA coherency. */
struct tv_usb_host {
    void *context;
    void (*wait_ms)(void *context, unsigned ms);
    int (*control)(void *context, unsigned address, unsigned packet_size,
                   const uint8_t setup[8], uint8_t *data);
    int (*bulk)(void *context, unsigned address, unsigned endpoint, unsigned packet_size,
                uint8_t *data, unsigned size);
};

struct tv_msc {
    struct tv_usb_host host;
    unsigned in, out, in_size, out_size;
    uint32_t tag, sectors, first, count;
    _Alignas(4096) uint8_t cache[8192];
};

int tv_msc_open(struct tv_msc *disk, const struct tv_usb_host *host);
int tv_msc_sector(void *disk, uint32_t lba, uint8_t *out);
