// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "panel/api.h"
#include "panel_config.h"
#include "power.h"
#include "smp.h"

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
    if (!fb || crc32_bytes((void *)PANEL_ENTRY,PANEL_SIZE)!=PANEL_CRC) return;
    p->io=(struct controls){.fb=fb,.worker=w,.service=service};
#if BOARD==1
    p->io.compute=compute;
#endif
    p->call=(panel_fn)PANEL_ENTRY;
    p->call(&p->io,1);
}
unsigned panel_poll(struct panel_client *p, int configured) {
    if (!p->call) return 0;
    struct worker *w=p->io.worker;
    p->io.cores=(w->words && w->state==1) ? w->cores : 0;
    p->io.mib=POOL_TOTAL_MIB;
    p->io.configured=configured;
    return p->call(&p->io,0);
}
