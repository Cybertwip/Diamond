// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "worker.h"

#if BOARD == 1 && defined(USB_DEVICE)
// Continue the MVII LK handoff on the batteryless J36s. Only the dedicated
// physical entry opts in. LK checks live CHRDET and the inherited charger
// watchdog enable before servicing it. Never enable charging or change limits.
void lk_park_charger_service(void);
int lk_park_charger_checked(void);
int lk_rtc_ensure_power_hold(void);
void j36_step(unsigned code);
void j36_park_screen(void);
static inline void j36_keep_power(struct worker *w) {
    w->hold_status = lk_rtc_ensure_power_hold();
#ifdef RAM64_POWER_STATS
    int charger = lk_park_charger_checked();
    ++w->power_checks;
    if (charger == 0) ++w->power_no_input;
    if (charger == 0 || charger == 2) ++w->power_skipped;
    if (w->hold_status > 0) ++w->power_restored;
    if (charger < 0 || w->hold_status < 0) ++w->power_errors;
    // CHRDET may disappear briefly during USB resets. Recheck it on the
    // short interval and pause radio startup until input returns. The LK
    // helper still skips all charger writes when CHRDET is absent.
    w->power_retry = charger <= 0 || w->hold_status < 0;
#else
    lk_park_charger_service();
#endif
}
static inline void service_at(struct worker *w, uint32_t now) {
    // APXGPT4 runs at 13 MHz. Unsigned subtraction handles counter wrap.
    uint32_t interval = 13000000u;
#ifdef RAM64_POWER_STATS
    // Keep margin inside the stock four-second window. Retry failed
    // transactions after 100 ms, without busy-looping on the PMIC.
    interval = w->power_retry ? 1300000u : 6500000u;
#endif
    if (now - w->charger_ticks >= interval) {
        w->charger_ticks = now;
        j36_keep_power(w);
    }
}
static inline void service_power(struct worker *w) {
    if (w->charger_active)
        service_at(w, *(volatile uint32_t *)0x10008048u);
}

// Keep servicing the inherited hold even if the APXGPT counter stops
// progressing. Only the USB polling CPU owns this state and the PMIC.
struct j36_clock_guard { uint32_t previous, stalled; };
static inline void j36_poll_power(struct worker *w, struct j36_clock_guard *g, uint32_t now) {
    if (now != g->previous) {
        g->previous = now;
        g->stalled = 0;
        service_at(w, now);
    } else if (++g->stalled == 100000u) {
        g->stalled = 0;
        j36_keep_power(w);
    }
}

// Zero the startup pool in small chunks between EP0 polls. The job needs
// at most three 32x32 matrices. Keep both bulk and mailbox traffic gated
// until the contiguous pool is clear. Extra banks are scrubbed on demand.
static inline int j36_clear_next(struct worker *w) {
    if (w->cleared >= w->words) return 1;
    uint32_t n = w->words - w->cleared;
    if (n > CHUNK) n = CHUNK;
    volatile float *p = w->ram + w->cleared;
    for (uint32_t i=0; i<n; ++i) p[i] = 0;
    w->cleared += n;
    return w->cleared == w->words;
}
#else
static inline void service_power(struct worker *w) { (void)w; }
#endif
