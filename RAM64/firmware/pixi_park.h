// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdint.h>

enum park_status { PARK_UNKNOWN, PARK_DISCONNECTED, PARK_USB, PARK_CHARGING };
void pixi_park(uintptr_t tags);
volatile uint8_t *pixi_frame(void);
void pixi_park_screen(volatile uint8_t *fb, enum park_status status, int first);
void pixi_restore(volatile uint8_t *fb);
