/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include <stdint.h>
#include "usb_update.h"

/* Narrow board interface for the native TV apps. */
enum { WIDTH = 1024, HEIGHT = 576 };
enum key { NONE, LEFT, RIGHT, SELECT, BACK, INPUT_KEY, POWER_KEY };
void board_init(void);
enum key board_key(void);
uint32_t board_seconds(void);
uint32_t board_ticks(void);
void board_wait(void);
void board_display(const uint32_t *pixels);
void board_log(const char *message);
enum update_result board_update(struct tv_pending *pending);
void dashboard(void);
const uint32_t *dashboard_boot_screen(void);
