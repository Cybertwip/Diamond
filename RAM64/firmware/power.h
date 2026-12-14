// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "worker.h"

#if BOARD == 1 && defined(USB_DEVICE)
// Continue the MVII LK handoff on the batteryless J36s. Only the dedicated
// physical entry opts in. LK checks live CHRDET and the inherited charger
// watchdog enable before servicing it. Never enable charging or change limits.
void lk_park_charger_service(void);
static inline void service_at(struct worker *w, uint32_t now) {
    // APXGPT4 runs at 13 MHz. Unsigned subtraction handles counter wrap.
    if (now - w->charger_ticks >= 13000000u) {
        w->charger_ticks = now;
        lk_park_charger_service();
    }
}
static inline void service_power(struct worker *w) {
    if (w->charger_active)
        service_at(w, *(volatile uint32_t *)0x10008048u);
}
#else
static inline void service_power(struct worker *w) { (void)w; }
#endif
