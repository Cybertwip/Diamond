// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include <stdint.h>
// MSM8916, legacy SMEM v11. The control channel and the WLAN data path
// have different lifetimes. Neither constitutes a Wi-Fi association.
enum wcnss_channel { WCNSS_ABSENT, WCNSS_CLOSED, WCNSS_OPEN, WCNSS_INVALID };
struct wcnss_status {
    unsigned smem;
    enum wcnss_channel ctrl, wlan;
};
struct wcnss_status wcnss_probe(const volatile uint32_t *smem);
enum nv_status { NV_IO, NV_LAYOUT, NV_ABSENT, NV_PRESENT };
enum nv_status pixi_nv_probe(void);
int pixi_nv_read(unsigned sector,uint32_t data[128]);
