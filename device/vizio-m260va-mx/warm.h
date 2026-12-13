/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#pragma once
#include "mt5387.h"

/* Diamond's own ABI. The V2.19 boot environment has not been shown to
 * provide this contract. Only a trusted, quiescent board owner may call it. */
enum { TV_WARM_V1 = 0x314d5744, TV_PREPARE = 1, TV_RUN = 2, TV_MENU = 3 };
struct tv_warm {
    uint32_t action;
    uint32_t timer_hz;
    struct tv_osd arena;
    const volatile uint32_t *plane;
    uint32_t kernel_base, kernel_bytes;
    uint32_t prepared_fdt;
    const struct tv_services *services;  /* Required for the on-device dashboard. */
};
