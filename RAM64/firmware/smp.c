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
_Static_assert(sizeof(struct group) <= 0x4000, "SMP mailbox overlaps stacks");
#define GROUP ((struct group *)SMP_BASE)
#define REG(a) (*(volatile uint32_t *)(a))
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
static int prepare(void) { return 1; }
static int release(unsigned id) { return qemu_on(id, secondary_entry) == 0; }
#elif BOARD == 1
// See MVII/lk/mt6592_smp.c and device/j36-ultra/linux/0005-*.
extern int mt6592_prepare_secondary_rails(void);
static int prepare(void) {
    if (!mt6592_prepare_secondary_rails()) return 0;
    REG(0x10202034u) = (uintptr_t)secondary_entry;
    wake();
    return 1;
}
static int release(unsigned id) {
    static const uint32_t keys[] = {
        0,0x534c4131,0x4c415332,0x41534c33,0x534c4134,0x4c415335,0x41534c36,0x534c4137
    };
    REG(id < 4 ? 0x10202038u : 0x1020203cu) = keys[id];
    wake();
    return 1;
}
#elif BOARD == 2
// Qualcomm 32-bit SCM BOOT_SET_ADDR, followed by the MSM8916 ACC
// sequence. See the Linux v6.12 source references in RAM64/README.md.
extern int pixi_smc(unsigned fn, unsigned info, unsigned flags, unsigned entry);
static int prepare(void) {
    unsigned entry = (uintptr_t)secondary_entry;
    // Probe the SIP calling convention before choosing the atomic ABI.
    if (pixi_smc(0x82000601, 1, 0x02000601, 0) == 0)
        return pixi_smc(0x82000101, 2, 0x29, entry) == 0;
    unsigned context = 0;
    return pixi_smc(0x401222, (uintptr_t)&context, 0x29, entry) == 0;
}
static void settle(void) {
    asm volatile("dsb sy" ::: "memory");
    // Conservative minimum of two microseconds even at 2 GHz.
    for (unsigned i=0; i<8192; ++i) asm volatile("nop");
}
static int release(unsigned id) {
    uintptr_t acc = 0x0b088000 + (id << 16);
    if (REG(acc+4) & 128) return 0;
    REG(acc+4) = 0x33;
    fence();
    REG(acc+0x14) = 0x10000001;
    settle();
    REG(acc+4) = 0x31;
    fence();
    REG(acc+4) = 0x39;
    settle();
    REG(acc+4) = 0x20038;
    settle();
    REG(acc+4) = 0x20008;
    fence();
    REG(acc+4) = 0x20088;
    wake();
    return 1;
}
#else
#error Missing CPU release method
#endif

void smp_start(struct worker *w) {
    w->cores = 1;
#ifdef SMP_QEMU
    if ((uintptr_t)w != 0x40420000u) return;
#else
    if (!w->initialized || (uintptr_t)w != 0x80018000u) return;
#endif
    unsigned control;
    asm volatile("mrc p15, 0, %0, c1, c0, 0" : "=r"(control));
    if (control & 5) return; // no MMU or data cache
    GROUP->worker = w;
    for (unsigned i=1; i<SMP_LIMIT; ++i) {
        struct lane *lane = &GROUP->lanes[i];
        lane->ready = lane->request = lane->done = 0;
    }
    wake();
    if (!prepare()) return;
    for (unsigned i=1; i<SMP_LIMIT; ++i) {
        if (!release(i)) continue;
        for (unsigned wait=0; wait<1000000 && !GROUP->lanes[i].ready; ++wait) {
            if (!(wait&4095)) service_power(w);
            asm volatile("yield");
        }
        // A late core stays parked. Never assign it a row.
        if (GROUP->lanes[i].ready) GROUP->ids[w->cores++] = i;
    }
}

void smp_compute(struct worker *w, const struct tile *job) {
    unsigned count = w->cores < job->end ? w->cores : job->end;
    // The boot CPU exclusively owns page initialization, PMIC and I/O.
    if (count < 2 || !job->a || !job->out ||
        (!job->b && w->frame.h.op <= MUL)) {
        compute_rows(w,job,0);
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
    for (unsigned i=1; i<count; ++i) {
        struct lane *lane = &GROUP->lanes[GROUP->ids[i]];
        while (lane->done != lane->request) {
            service_power(w);
            asm volatile("yield");
        }
    }
    fence();
}
