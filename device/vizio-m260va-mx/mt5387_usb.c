/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* MT5387 V2.19, single-device MUSB host in polling mode. See the USB
 * register evidence in docs/emulator.md. The wrapper requires word writes. */
#include "mt5387_usb.h"
#include <string.h>

enum {
    PHY_ID = 0x420, FIFO_BYTES = 0x6ec, CORE = 0x800,
    POWER = CORE+0x01, INDEX = CORE+0x0e,
    TXMAX = CORE+0x10, TXCSR = CORE+0x12, RXMAX = CORE+0x14, RXCSR = CORE+0x16,
    RXCOUNT = CORE+0x18, TXTYPE = CORE+0x1a, TXINTERVAL = CORE+0x1b,
    RXTYPE = CORE+0x1c, RXINTERVAL = CORE+0x1d, FIFO = CORE+0x20, DEVCTL = CORE+0x60,
    TXSIZE = CORE+0x62, RXSIZE = CORE+0x63, TXADDR = CORE+0x64, RXADDR = CORE+0x66,
    TARGET = CORE+0x80, TX_EP = 1, RX_EP = 2,
    EP0_RX = 1, EP0_TX = 2, EP0_SETUP = 8, EP0_REQ = 32, EP0_STATUS = 64,
    EP0_FAILURE = 0x94, TX_MODE = 0x2000, TX_GO = 1, TX_FAILURE = 0xa4,
    RX_GO = 32, RX_READY = 1, RX_FAILURE = 0x4c
};

static uint32_t get(struct mt5387_usb *d, unsigned reg) {
    return d->base[reg/4] >> (8*(reg%4));
}

static void put(struct mt5387_usb *d, unsigned reg, unsigned mask, unsigned value) {
    unsigned offset = 8*(reg%4);
    uint32_t word = d->base[reg/4];
    d->base[reg/4] = (word & ~(mask << offset)) | ((value & mask) << offset);
}

static void delay(void *ctx, unsigned ms) {
    struct mt5387_usb *d = ctx;
    uint32_t start = d->micros();
    for (uint32_t i = 0; i < 10000000; ++i) {
        if (d->micros()-start >= ms*1000) return;
    }
    d->failed = 1;
}

static int wait_csr(struct mt5387_usb *d, unsigned reg, unsigned mask, unsigned value,
                    unsigned errors) {
    uint32_t start = d->micros();
    for (uint32_t i = 0; i < 10000000; ++i) {
        unsigned csr = get(d, reg);
        if (csr & errors) break;
        if ((csr & mask) == value) return 0;
        if (d->micros()-start >= 500000) break;
    }
    d->failed = 1;
    return -1;
}

static void fifo(struct mt5387_usb *d, unsigned ep, const uint8_t *src, uint8_t *dst, unsigned n) {
    volatile uint32_t *port = d->base + FIFO/4 + ep;
    for (unsigned i = 0; i < n; i += 4) {
        unsigned bytes = n-i < 4 ? n-i : 4;
        if (bytes < 4) d->base[FIFO_BYTES/4] = bytes;
        uint32_t word = 0;
        if (src) {
            memcpy(&word, src+i, bytes);
            *port = word;
        } else {
            word = *port;
            memcpy(dst+i, &word, bytes);
        }
    }
    d->base[FIFO_BYTES/4] = 4;
}

/* Standard control requests used by the single-drive enumerator. */
static int control(void *ctx, unsigned address, unsigned packet, const uint8_t setup[8],
                   uint8_t *data) {
    struct mt5387_usb *d = ctx;
    unsigned size = setup[6] | ((unsigned)setup[7] << 8);
    if (d->failed || !packet || packet > 64 || address > 1 ||
        (size && (!data || !(setup[0] & 128)))) return -1;
    put(d, INDEX, 255, 0);
    d->base[TARGET/4] = d->base[TARGET/4+1] = address;
    put(d, TXTYPE, 255, d->speed);
    put(d, TXINTERVAL, 255, 16);
    fifo(d, 0, setup, NULL, 8);
    put(d, TXCSR, 65535, EP0_TX | EP0_SETUP);
    if (wait_csr(d, TXCSR, EP0_TX, 0, EP0_FAILURE)) return -1;
    unsigned received = 0;
    while (received < size) {
        put(d, TXCSR, 65535, EP0_REQ);
        if (wait_csr(d, TXCSR, EP0_RX, EP0_RX, EP0_FAILURE)) return -1;
        unsigned n = get(d, RXCOUNT) & 127;
        if (n > size-received || n > packet) return -1;
        fifo(d, 0, NULL, data+received, n);
        put(d, TXCSR, 65535, 0);
        received += n;
        if (n < packet) break;
    }
    if (size) {
        put(d, TXCSR, 65535, EP0_STATUS | EP0_TX);
        if (wait_csr(d, TXCSR, EP0_TX, 0, EP0_FAILURE)) return -1;
    } else {
        put(d, TXCSR, 65535, EP0_STATUS | EP0_REQ);
        if (wait_csr(d, TXCSR, EP0_REQ, 0, EP0_FAILURE)) return -1;
    }
    put(d, TXCSR, 65535, 0);
    return (int)received;
}

static int bulk(void *ctx, unsigned address, unsigned endpoint, unsigned packet,
                uint8_t *data, unsigned size) {
    struct mt5387_usb *d = ctx;
    unsigned rx = endpoint & 128, ep = rx ? RX_EP : TX_EP;
    if (d->failed || address != 1 || !(endpoint & 15) || !packet || packet > 512 ||
        !size || !data || (get(d, DEVCTL) & 0x1d) != 0x1d) return -1;
    put(d, INDEX, 255, ep);
    unsigned *ready = rx ? &d->rx_ready : &d->tx_ready;
    if (!*ready) {
        unsigned capacity = 8u << (get(d, rx ? RXSIZE : TXSIZE) & 15);
        if (capacity < packet) return -1;
        d->base[TARGET/4+ep*2+!!rx] = address;
        put(d, rx ? RXMAX : TXMAX, 65535, packet);
        put(d, rx ? RXTYPE : TXTYPE, 255, d->speed | 0x20 | (endpoint & 15));
        put(d, rx ? RXINTERVAL : TXINTERVAL, 255, 16);
        put(d, rx ? RXCSR : TXCSR, 65535, rx ? 0x80 : TX_MODE | 0x40);
        *ready = endpoint;
    }
    if (*ready != endpoint) return -1;
    for (unsigned pos = 0; pos < size;) {
        unsigned n = size-pos < packet ? size-pos : packet;
        if (rx) {
            put(d, RXCSR, 65535, RX_GO);
            if (wait_csr(d, RXCSR, RX_READY, RX_READY, RX_FAILURE)) return -1;
            if ((get(d, RXCOUNT) & 65535) != n) return -1;
            fifo(d, ep, NULL, data+pos, n);
            put(d, RXCSR, 65535, 0);
        } else {
            fifo(d, ep, data+pos, NULL, n);
            put(d, TXCSR, 65535, TX_MODE | TX_GO);
            if (wait_csr(d, TXCSR, TX_GO, 0, TX_FAILURE)) return -1;
        }
        pos += n;
    }
    return (int)size;
}

int mt5387_usb_host(struct mt5387_usb *d, struct tv_usb_host *host) {
    if (!d || !d->base || !d->micros || !host || (get(d, PHY_ID) & 65535) != 0x1f0f ||
        (get(d, DEVCTL) & 0xbd) != 0x1d || (get(d, POWER) & 0x0e)) return -1;
    /* Do not steal endpoints from a running stack or resize its FIFOs. */
    if (get(d, CORE+6) || (get(d, CORE+8) & 65535) || (get(d, CORE+11) & 255)) return -1;
    put(d, INDEX, 255, TX_EP);
    unsigned tx = (get(d, TXADDR) & 65535)*8;
    unsigned txsz = get(d, TXSIZE) & 31;
    put(d, INDEX, 255, RX_EP);
    unsigned rx = (get(d, RXADDR) & 65535)*8;
    unsigned rxsz = get(d, RXSIZE) & 31;
    put(d, INDEX, 255, 0);
    if (tx < 64 || rx < 64 || txsz > 9 || rxsz > 9 ||
        (tx < rx+(8u << rxsz) && rx < tx+(8u << txsz))) return -1;
    d->failed = d->tx_ready = d->rx_ready = 0;
    put(d, POWER, 8, 8);
    delay(d, 60);
    put(d, POWER, 8, 0);
    delay(d, 20);
    if (d->failed || (get(d, DEVCTL) & 0xbd) != 0x1d) return -1;
    d->speed = (get(d, POWER) & 16) ? 0x40 : 0x80;
    d->base[FIFO_BYTES/4] = 4;
    *host = (struct tv_usb_host){d, delay, control, bulk};
    return 0;
}
