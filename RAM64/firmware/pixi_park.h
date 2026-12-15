// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdint.h>

enum park_status { PARK_UNKNOWN, PARK_DISCONNECTED, PARK_USB, PARK_CHARGING };
struct inputs { uintptr_t usb, battery, charger; };
struct pixi_park {
    struct inputs in;
    volatile uint8_t *frame;
    unsigned saved, last;
    int stream;
    enum park_status status;
};
void pixi_park_begin(struct pixi_park *);
void pixi_park_poll(struct pixi_park *);
void pixi_park_end(struct pixi_park *);
volatile uint8_t *pixi_frame(void);
void pixi_park_screen(volatile uint8_t *fb, enum park_status status, int first);
void pixi_restore(volatile uint8_t *fb);
void pixi_clear_overlay(volatile uint8_t *fb,enum park_status status,int running,int toast);
