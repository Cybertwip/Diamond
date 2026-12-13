/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include "usb_storage.h"

enum { MT5387_USB_BASE = 0x20029000 };

/* Exclusive warm handoff only. The previous stack must already have
 * stopped DMA, masked USB interrupts and assigned separate TX1/RX2 FIFOs.
 * This driver does not initialize clocks, PHY, muxes or VBUS. */
struct mt5387_usb {
    volatile uint32_t *base;
    uint32_t (*micros)(void);
    unsigned speed, tx_ready, rx_ready;
    int failed;
};

int mt5387_usb_host(struct mt5387_usb *device, struct tv_usb_host *host);
