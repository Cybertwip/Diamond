// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include <stddef.h>
enum { SHOWING=1, RESTORE=2, WIRELESS=4, PREFER_WIFI=8 };
#if BOARD==2
enum { ERASE_NOTICE=16 };
#endif
struct controls {
    volatile uint8_t *fb;
    void *worker;
    void (*service)(void *);
    void (*compute)(void *, unsigned, unsigned, unsigned, unsigned, const float *, const float *, float *);
    unsigned cores, mib, configured, redraw;
#if BOARD==1
    unsigned power_blocked, pool_bytes, hyper_words;
    // Sampled by the existing worker power service and Wi-Fi input guard.
    // A heartbeat never initiates a PMIC transaction.
    uint32_t uptime_ms, input_mv, min_mv, weak_samples, adc_errors;
    uint32_t power_checks, power_errors, no_input, hold_restores;
    // Optional session-local tile references. A null header resets the session.
    unsigned (*adaptive)(void *, const uint32_t *, const float *, float *);
#endif
};
typedef unsigned (*panel_fn)(struct controls *, unsigned);
struct panel_client { struct controls io; panel_fn call; };
struct worker;
void panel_begin(struct panel_client *, struct worker *, volatile uint8_t *);
unsigned panel_poll(struct panel_client *, int);
static inline uint32_t crc32_update(uint32_t crc, const void *p, unsigned len) {
    const uint8_t *data=p;
    for (unsigned i=0;i<len;i++) {
        crc^=data[i];
        for (unsigned j=0;j<8;j++) crc=(crc>>1)^(0xedb88320u & (0u-(crc&1u)));
    }
    return crc;
}
static inline uint32_t crc32_bytes(const void *p, unsigned len) {
    return ~crc32_update(~0u,p,len);
}
