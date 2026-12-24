// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "panel/api.h"
#include "panel_config.h"
#include "power.h"
#include "smp.h"
#ifdef RAM64_HYPER
#include "hyper.h"
#endif

static void service(void *cookie) { service_power(cookie); }

#if BOARD==1
// The USB controller and LAN callbacks run serially on CPU0. A USB header
// may be partially received. Preserve every byte while borrowing the lanes.
static void compute(void *cookie, unsigned op, unsigned m, unsigned n, unsigned k,
                    const float *a, const float *b, float *out) {
    struct worker *w=cookie;
    struct header saved=w->frame.h;
    w->frame.h.op=op; w->frame.h.m=m; w->frame.h.n=n; w->frame.h.k=k;
    smp_compute(w,&(struct tile){a,b,out,0,m});
    w->frame.h=saved;
    w->solved++;
}
#endif
void panel_begin(struct panel_client *p, struct worker *w, volatile uint8_t *fb) {
    p->call=NULL;
    if (!fb) return;
#if BOARD==1
    j36_step(12);
#endif
    // The panel includes the radio firmware. Keep the inherited power
    // service alive even while hashing uncached DRAM before the first poll.
    uint32_t crc=~0u;
    for (unsigned pos=0;pos<PANEL_SIZE;) {
        unsigned n=PANEL_SIZE-pos;
        if (n>8192) n=8192;
        crc=crc32_update(crc,(const uint8_t *)PANEL_ENTRY+pos,n);
        service_power(w);
        pos+=n;
    }
    if (~crc!=PANEL_CRC) {
#if BOARD==1
        j36_step(17);
#endif
        return;
    }
    // The freestanding worker links no libc. Avoid a compiler-emitted
    // memset when the panel's control structure grows.
    p->io.fb=fb;
    p->io.worker=w;
    p->io.service=service;
    p->io.cores=p->io.mib=p->io.configured=0;
    p->io.redraw=1;
#if BOARD==1
    p->io.compute=compute;
    p->io.adaptive=NULL;
    p->io.power_blocked=0;
    p->io.pool_bytes=p->io.hyper_words=0;
    p->io.uptime_ms=p->io.input_mv=p->io.min_mv=0;
    p->io.weak_samples=p->io.adc_errors=0;
    p->io.power_checks=p->io.power_errors=p->io.no_input=p->io.hold_restores=0;
#else
    p->io.compute=NULL;
#endif
    p->call=(panel_fn)PANEL_ENTRY;
#if BOARD==1
    j36_step(13);
#endif
    p->call(&p->io,1);
#if BOARD==1
    j36_step(14);
#endif
}
unsigned panel_poll(struct panel_client *p, int configured) {
    if (!p->call) return 0;
    struct worker *w=p->io.worker;
    p->io.cores=(w->words && w->state==1) ? w->cores : 0;
    p->io.mib=POOL_TOTAL_MIB;
#if BOARD==1
    p->io.pool_bytes=POOL_TOTAL_BYTES;
#ifdef RAM64_POWER_STATS
    p->io.power_checks=w->power_checks;
    p->io.power_errors=w->power_errors;
    p->io.no_input=w->power_no_input;
    p->io.hold_restores=w->power_restored;
#endif
#ifdef RAM64_HYPER
    p->io.hyper_words=(uint32_t)(w->storage / 4);
    p->io.adaptive=p->io.hyper_words && w->initialized ? hyper_wifi : NULL;
#endif
#endif
    p->io.configured=configured;
    return p->call(&p->io,0);
}
