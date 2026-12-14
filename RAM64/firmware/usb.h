// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "worker.h"

enum { USB_STALL = -1, USB_LINE = -2, USB_MPS = 512, USB_EP0 = 64 };
struct usb {
    struct worker *worker;
    unsigned packet, configured, address, lines;
    unsigned rx, tx, remaining, zlp;
    uint8_t line[7];
    uint8_t control[80];
};

void usb_reset(struct usb *, struct worker *, int high_speed);
void usb_clear(struct usb *);
// Returns IN data length, zero for a status stage, USB_LINE for a pending
// seven-byte OUT stage, or USB_STALL. Each controller owns its EP0 handshake.
int usb_setup(struct usb *, const uint8_t setup[8]);
int usb_line(struct usb *, const uint8_t *data, unsigned len);
// R6M1 is lockstep. The transport must drain IN before accepting a new OUT.
int usb_receive(struct usb *, const uint8_t *, unsigned);
int usb_transmit(struct usb *, uint8_t *);
void usb_device(struct worker *);

#if (BOARD == 1 || BOARD == 2) && defined(USB_DEVICE)
// A reset must never release secondary CPUs or clear memory a second time.
int usb_start_worker(struct worker *);
static inline int usb_activate(struct usb *u) {
    if (!u->configured || !u->address) return 0;
    struct worker *w = u->worker;
    if (w->state == 3) return -1;
    if (!w->words && usb_start_worker(w)) {
        w->state = 3;
        return -1;
    }
    return 1;
}
#endif
