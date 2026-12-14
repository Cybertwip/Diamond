// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "smp.h"
#include "power.h"

// Single producer per flag. All cores use the physical, uncached address
// space, with explicit release, completion and wakeup barriers.
struct lane {
    volatile unsigned ready, request, done;
    struct tile tile;
};
struct group {
    struct worker *worker;
    unsigned ids[SMP_LIMIT];
    struct lane lanes[SMP_LIMIT];
};
_Static_assert(sizeof(struct group) <= 0x1000, "SMP mailbox overlaps SCM arguments");
#define GROUP ((struct group *)SMP_BASE)
#define REG(a) (*(volatile uint32_t *)(uintptr_t)(a))
static inline void fence(void) { asm volatile("dmb sy" ::: "memory"); }
static inline void wake(void) { asm volatile("dsb sy; sev" ::: "memory"); }
extern void secondary_entry(void) __attribute__((visibility("hidden")));

void secondary_run(unsigned id) {
    struct lane *lane = &GROUP->lanes[id];
    fence();
    lane->ready = 1;
    wake();
    for (;;) {
        while (lane->request == lane->done) asm volatile("wfe" ::: "memory");
        fence();
        compute_rows(GROUP->worker, &lane->tile, id);
        fence();
        lane->done = lane->request;
        wake();
    }
}

#ifdef SMP_QEMU
extern int qemu_on(unsigned id, void (*entry)(void));
#elif BOARD == 2
static void settle(void) {
    asm volatile("dsb sy" ::: "memory");
    for (unsigned i=0; i<8192; ++i) asm volatile("nop");
}
#endif
#include "smp_platform.h"
#ifndef SMP_QEMU
static uint32_t ticks(void) {
#if BOARD == 1
    return REG(0x10008048u);
#else
    uint32_t lo,hi;
    asm volatile("mrrc p15,1,%0,%1,c14":"=r"(lo),"=r"(hi));
    return lo;
#endif
}
#endif

void smp_start(struct worker *w) {
    w->cores = w->smp_online = 1;
#ifdef SMP_QEMU
    if ((uintptr_t)w != 0x40420000u) return;
#else
    if (!w->initialized || (uintptr_t)w != 0x80018000u) {
        smp_problem(w,1,(uintptr_t)w);
        return;
    }
#endif
    unsigned control;
    asm volatile("mrc p15, 0, %0, c1, c0, 0" : "=r"(control));
    if (control & 5) {
        w->smp_error = 2;
        w->smp_detail = control;
        return; // MMU or data cache enabled
    }
    GROUP->worker = w;
    for (unsigned i=1; i<SMP_LIMIT; ++i) {
        struct lane *lane = &GROUP->lanes[i];
        lane->ready = lane->request = lane->done = 0;
    }
    wake();
#ifndef SMP_QEMU
    if (!prepare(w,(uintptr_t)secondary_entry)) return;
#endif
    uint32_t distributor = enable_wakeup(w);
    for (unsigned i=1; i<SMP_LIMIT; ++i) {
#ifdef SMP_QEMU
        if (qemu_on(i,secondary_entry)) continue;
#else
        if (!release(w,i)) break;
#endif
        w->smp_released |= 1u<<i;
        signal_cpu(w,i);
#ifndef SMP_QEMU
        uint32_t start = ticks();
        // Allow 100 ms per CPU. Keep the loop bounded on a stopped timer.
        const uint32_t timeout = BOARD == 1 ? 1300000u : 1920000u;
        int retry = 1;
#endif
        for (unsigned wait=0; wait<4000000 && !GROUP->lanes[i].ready; ++wait) {
            if (!(wait&1023)) {
                service_power(w);
#ifdef SMP_QEMU
                if (wait == 65536) signal_cpu(w,i);
#else
                uint32_t elapsed = ticks()-start;
                if (elapsed >= timeout) break;
                // A newly powered CPU may not yet have been listening.
                if (retry && elapsed >= timeout/4) {
                    signal_cpu(w,i);
                    retry = 0;
                }
#endif
            }
            asm volatile("yield");
        }
    }
    restore_distributor(distributor);
    // Admit only CPUs which actually reached the worker. A core that
    // missed its first deadline can still check in during the next release.
    for (unsigned i=1; i<SMP_LIMIT; ++i) {
        if ((w->smp_released & (1u<<i)) && GROUP->lanes[i].ready) {
            GROUP->ids[w->cores++] = i;
            w->smp_online |= 1u<<i;
        }
    }
    fence();
    if (w->cores < SMP_LIMIT && !w->smp_error) w->smp_error = 11;
}

void smp_compute(struct worker *w, const struct tile *job) {
    unsigned count = w->cores < job->end ? w->cores : job->end;
    // The boot CPU exclusively owns page initialization, PMIC and I/O.
    if (count < 2 || !job->a || !job->out ||
        (!job->b && w->frame.h.op <= MUL)) {
        compute_rows(w,job,0);
        w->smp_last = 1;
        return;
    }
    for (unsigned i=1; i<count; ++i) {
        struct lane *lane = &GROUP->lanes[GROUP->ids[i]];
        lane->tile = *job;
        lane->tile.first = job->end*i/count;
        lane->tile.end = job->end*(i+1)/count;
        fence();
        ++lane->request;
    }
    wake();
    struct tile lead = *job;
    lead.end /= count;
    compute_rows(w,&lead,0);
    unsigned completed = 1;
    for (unsigned i=1; i<count; ++i) {
        struct lane *lane = &GROUP->lanes[GROUP->ids[i]];
        while (lane->done != lane->request) {
            service_power(w);
            asm volatile("yield");
        }
        completed |= 1u<<GROUP->ids[i];
    }
    fence();
    w->smp_last = completed;
}
