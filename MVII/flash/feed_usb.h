// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#ifndef MVII_FEED_USB_H
#define MVII_FEED_USB_H

#include <stdint.h>

/* The ROM owns USB until both ends have agreed to switch. No CPU reset,
 * DRAM initialization or storage command is involved in the handover. */
void feed_usb_attach(void);
int feed_usb_high_speed(void);
int feed_usb_read(uint8_t *dst, uint32_t length);
void feed_usb_reply(const uint8_t *header, uint32_t header_size,
                    const uint8_t *body, uint32_t length);

#endif
