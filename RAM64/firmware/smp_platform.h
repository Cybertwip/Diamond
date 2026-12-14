// SPDX-License-Identifier: GPL-2.0-only
#pragma once
// Physical startup for J36 and Pixi. CPU0 is the only writer. The hosted
// test supplies fake registers so it can exercise these paths without PSCI.
#include "worker.h"

static void smp_problem(struct worker *w, unsigned reason, uint32_t detail) {
    if (!w->smp_error) {
        w->smp_error = reason;
        w->smp_detail = detail;
    }
}

#ifdef SMP_QEMU
#define GICD 0x08000000u
#elif BOARD == 1
#define GICD 0x10211000u
#define JUMP 0x10202034u
#define KEY0 0x10202038u
#define KEY1 0x1020203cu
extern int mt6592_prepare_mp0(void);
extern int mt6592_prepare_mp1_cpu(unsigned n);
static const uint32_t keys[] = {
    0,0x534c4131,0x4c415332,0x41534c33,0x534c4134,0x4c415335,0x41534c36,0x534c4137
};

static int prepare(struct worker *w, uint32_t entry) {
    // A retained release key is only recognizable in its own cluster's
    // slot. Never power a cluster with a stale key and an old jump vector.
    for (unsigned cluster=0; cluster<2; ++cluster) {
        uintptr_t slot = cluster ? KEY1 : KEY0;
        uint32_t old = REG(slot);
        if (!old) continue;
        unsigned first = cluster ? 4 : 1, limit = cluster ? 8 : 4;
        while (first<limit && old!=keys[first]) ++first;
        if (first==limit) {
            smp_problem(w,3+cluster,old);
            return 0;
        }
        REG(slot) = 0;
        fence();
        if (REG(slot)) {
            smp_problem(w,3+cluster,old);
            return 0;
        }
    }
    if (!mt6592_prepare_mp0()) {
        smp_problem(w,5,0);
        return 0;
    }
    REG(JUMP) = entry;
    fence();
    if (REG(JUMP)!=entry) {
        smp_problem(w,6,REG(JUMP));
        return 0;
    }
    return 1;
}

static int release(struct worker *w, unsigned id) {
    // Linux starts the three other MP0 cores before powering MP1. A rail
    // timeout on MP1 must not take a working MP0 offline.
    if (id>=4 && !mt6592_prepare_mp1_cpu(id-4)) {
        smp_problem(w,7,id);
        return 0;
    }
    REG(id<4 ? KEY0 : KEY1) = keys[id];
    return 1;
}
#elif BOARD == 2
#define GICD 0x0b000000u
extern uint64_t pixi_smc(unsigned fn, unsigned info, unsigned a0,
                         unsigned a1, unsigned a2, unsigned a3);

// Qualcomm SCM returns command status in r0 and availability in r1.
static int available(unsigned command) {
    return pixi_smc(0x82000601,1,command,0,0,0) == (1ull<<32);
}
static int prepare(struct worker *w, uint32_t entry) {
    int status;
    if (available(0x02000601)) {
        // SET_ADDR_MC uses three inline arguments plus a physical pointer
        // to the remaining three. The fourth through sixth arguments are
        // the two remaining affinity masks and the AArch32 cold-boot flag.
        if (available(0x02000111)) {
            uintptr_t extra = SMP_BASE+0x1000;
            REG(extra) = REG(extra+4) = UINT32_MAX;
            REG(extra+8) = 2;
            fence();
            status = (int)pixi_smc(0x02000111,6,entry,UINT32_MAX,UINT32_MAX,extra);
            if (!status) return 1;
        }
        status = (int)pixi_smc(0x82000101,2,0x29,entry,0,0);
        if (status) smp_problem(w,8,status);
    } else {
        unsigned context = 0;
        status = (int)pixi_smc(0x401222,(uintptr_t)&context,0x29,entry,0,0);
        if (status) smp_problem(w,9,status);
    }
    return status == 0;
}
static int release(struct worker *w, unsigned id) {
    (void)w;
    uintptr_t acc = 0x0b088000 + (id << 16);
    // An already powered CPU may still be waiting in the monitor. Give
    // it the wake interrupt without toggling its reset or power gate.
    if (REG(acc+4) & 128) return 1;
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
    return 1;
}
#else
#error Missing CPU release method
#endif

// Both platform boot monitors expect ARM's IPI_WAKEUP (SGI 0). SEV by
// itself only wakes a WFE waiter. Preserve the loader's distributor state.
static uint32_t enable_wakeup(struct worker *w) {
    uint32_t ctl = REG(GICD);
    if (!(ctl & 1u)) {
        REG(GICD) = ctl | 1u;
        fence();
        if (!(REG(GICD) & 1u)) smp_problem(w,10,ctl);
    }
    return ctl;
}
static void signal_cpu(struct worker *w, unsigned id) {
    fence();
    REG(GICD+0xf00u) = 1u << (16+id);
    w->smp_signalled |= 1u << id;
    wake();
}
static void restore_distributor(uint32_t saved) {
    if (!(saved & 1u)) {
        REG(GICD) = saved;
        fence();
    }
}
