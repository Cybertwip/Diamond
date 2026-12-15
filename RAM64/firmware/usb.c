// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "usb.h"

// Private lab testing only. pid.codes 1209:0001 through 1209:0003 are shared
// test IDs. Obtain assigned IDs before redistribution. No serial string:
// the OS must distinguish multiple copies by hub port, never a shared ID.
static const uint8_t device[] = {
    18,1,0,2, 0xef,2,1,64, 9,0x12,BOARD,0,
#ifdef RAM64_PANEL
    BOARD==1 ? 3 : 2,1, // J36 1.03 staggered startup, Pixi 1.02 incremental display
#else
    0,1,
#endif
    1,2,0,1
};
static const uint8_t qualifier[] = {10,6,0,2,0xef,2,1,64,1,0};
static const uint8_t config[] = {
    // Batteryless J36s depend on bus power. Declare the USB 2.0 high
    // power configuration. This has no effect until the host configures it.
    9,2,75,0,2,1,0,BOARD==1 ? 0x80 : 0xc0,BOARD==1 ? 250 : 1,
    8,11,0,2,2,2,1,0,              // CDC function association
    9,4,0,0,1,2,2,1,0,
    5,0x24,0,0x10,1,               // CDC 1.10
    5,0x24,1,0,1,                  // call management
    4,0x24,2,2,                    // abstract control management
    5,0x24,6,0,1,                  // union
    7,5,0x82,3,16,0,9,             // notifications
    9,4,1,0,2,10,0,0,0,
    7,5,1,2,64,0,0,                // bulk OUT
    7,5,0x81,2,64,0,0              // bulk IN
};
_Static_assert(sizeof config == 75, "configuration length");

void usb_clear(struct usb *u) {
    u->rx = u->tx = u->remaining = u->zlp = 0;
}

void usb_reset(struct usb *u, struct worker *w, int high_speed) {
    u->worker = w;
    u->packet = high_speed ? 512 : 64;
    u->configured = u->lines = u->address = 0;
    usb_clear(u);
    // Default 115200 8N1. Line speed is informational for native USB.
    const uint8_t initial[] = {0,0xc2,1,0,0,0,8};
    for (unsigned i=0;i<7;i++) u->line[i] = initial[i];
}

static unsigned le16(const uint8_t *p) { return p[0] | (p[1]<<8); }

static int descriptor(struct usb *u, unsigned type, unsigned id) {
    uint8_t *p = u->control;
    if (type == 3) {
        p[1] = 3;
        if (!id) {
            p[2] = 9;
            p[3] = 4;
            return p[0] = 4;
        }
        if (id > 2) return USB_STALL;
        const char *s = id == 1 ? "Diamond" : "RAM64";
        unsigned n = 2;
        while (*s) {
            p[n++] = *s++;
            p[n++] = 0;
        }
        return p[0] = n;
    }
    if (id) return USB_STALL;
    const uint8_t *src;
    unsigned n;
    if (type == 1) { src=device; n=sizeof device; }
    else if (type == 6) { src=qualifier; n=sizeof qualifier; }
    else if (type == 2 || type == 7) { src=config; n=sizeof config; }
    else return USB_STALL;
    for (unsigned i=0;i<n;i++) p[i] = src[i];
    p[1] = type;
    if (src == config && ((type == 2) == (u->packet == 512))) {
        p[65] = p[72] = 0;
        p[66] = p[73] = 2;
    }
    return n;
}

int usb_setup(struct usb *u, const uint8_t s[8]) {
    unsigned v = le16(s+2), index = le16(s+4), len = le16(s+6);
    int n = USB_STALL;
    uint8_t *p = u->control;
    switch ((s[0]<<8)|s[1]) {
    case 0x8006: n = descriptor(u,v>>8,v&255); break;
    case 0x0005:
        if (v>127 || index || len || u->configured) break;
        u->address = v;
        return 0;
    case 0x0009:
        if (v>1 || index || len || (v && !u->address)) break;
        u->configured = v;
        u->lines = 0;
        usb_clear(u);
        return 0;
    case 0x8008: p[0] = u->configured; n=1; break;
    case 0x8000: case 0x8100: case 0x8200:
        p[0] = s[0] == 0x80 && BOARD!=1; p[1] = 0; n=2; break;
    case 0x810a:
        if (index>1 || !u->configured) break;
        p[0]=0; n=1; break;
    case 0x010b:
        if (u->configured && index<=1 && !v && !len) return 0;
        break;
    case 0x0201: // clear endpoint halt and reset its toggle in hardware
        if (u->configured && !v && !len && (index==1 || index==0x81 || index==0x82)) {
            usb_clear(u);
            return 0;
        }
        break;
    case 0xa121:
        if (index || !u->configured) break;
        for (unsigned i=0;i<7;i++) p[i]=u->line[i];
        n=7; break;
    case 0x2120:
        if (!index && u->configured && len==7) return USB_LINE;
        break;
    case 0x2122:
        if (index || !u->configured || len) break;
        if ((u->lines ^ v) & 1) usb_clear(u);
        u->lines = v;
        return 0;
    }
    return n > (int)len ? (int)len : n;
}

int usb_line(struct usb *u, const uint8_t *data, unsigned len) {
    if (len != 7) return USB_STALL;
    for (unsigned i=0;i<len;i++) u->line[i] = data[i];
    return 0;
}

int usb_receive(struct usb *u, const uint8_t *data, unsigned len) {
    if (!u->configured || u->remaining || u->zlp || len>u->packet) return -1;
    struct frame *f = &u->worker->frame;
    uint8_t *bytes = (uint8_t *)f;
    while (len--) {
        uint8_t b = *data++;
        if (u->rx < 4 && b != (uint8_t)(MAGIC >> (8*u->rx))) {
            u->rx = b == (uint8_t)MAGIC;
            bytes[0] = b;
            continue;
        }
        bytes[u->rx++] = b;
        if (u->rx < sizeof f->h) continue;
        if (f->h.count > CHUNK) {
            usb_clear(u);
            return -1;
        }
        if (u->rx == sizeof f->h + 4*f->h.count) {
            u->rx = 0;
            if (len) return -1;
            execute(u->worker);
            u->tx = 0;
            u->remaining = sizeof f->h + 4*f->h.count;
            u->zlp = !(u->remaining & (u->packet-1));
            return 1;
        }
    }
    return 0;
}

// A zero length packet terminates a reply ending on a packet boundary.
// -1 means there is no packet to queue.
int usb_transmit(struct usb *u, uint8_t *out) {
    if (!u->remaining) {
        if (!u->zlp) return -1;
        u->zlp = 0;
        return 0;
    }
    unsigned n = u->remaining < u->packet ? u->remaining : u->packet;
    const uint8_t *data = (const uint8_t *)&u->worker->frame;
    for (unsigned i=0;i<n;i++) out[i] = data[u->tx++];
    u->remaining -= n;
    return n;
}
