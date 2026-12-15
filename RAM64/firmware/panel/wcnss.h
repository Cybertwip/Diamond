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
enum { NV_SIZE=29816, NV_FRAGMENT=3072 };
enum nv_status pixi_nv_probe(void);
int pixi_nv_read(unsigned sector,uint32_t data[128]);
int pixi_nv_sector(unsigned index,uint32_t data[128]);

// Only for a fresh APPS endpoint on a running Pronto. No state in this
// interface denotes association, an IP address or a functioning WLAN HAL.
enum wcnss_step {
    WC_IDLE, WC_BUSY, WC_OPENING, WC_VERSION, WC_SENDING, WC_ACK, WC_CBC,
    WC_CALIBRATED, WC_NO_NV, WC_BAD_NV, WC_PROTOCOL, WC_TIMEOUT, WC_DOWN
};
enum wcnss_step wcnss_begin(volatile uint32_t *smem,volatile uint32_t *mailbox,
                            enum nv_status nv,uint32_t now);
enum wcnss_step wcnss_poll(uint32_t now);
