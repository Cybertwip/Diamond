// SPDX-License-Identifier: GPL-2.0-only
// Replay the boot-controller operations without opening any physical devices.
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include "smp.h"
#define VECTOR 0x8000a000u
static struct worker w;
static uint32_t ctl, sgi, regs[16];
static unsigned events;
static void fence(void) {}
static void wake(void) { ++events; }
static volatile uint32_t *reg(uintptr_t address);
#define REG(addr) (*reg(addr))
#if BOARD == 2
static void settle(void) {}
#endif
#include "smp_platform.h"

static volatile uint32_t *reg(uintptr_t address) {
    if (address == GICD) return &ctl;
    if (address == GICD+0xf00) return &sgi;
#if BOARD == 1
    assert(address >= JUMP && address <= KEY1);
    return regs+(address-JUMP)/4;
#else
    if (address >= SMP_BASE+0x1000 && address <= SMP_BASE+0x1008)
        return regs+8+(address-SMP_BASE-0x1000)/4;
    unsigned cpu = (address-0x0b088000u)>>16;
    unsigned offset = (address-0x0b088000u)&0xffffu;
    assert(cpu && cpu<4 && (offset==4 || offset==0x14));
    return &regs[2*cpu+(offset==0x14)];
#endif
}

#if BOARD == 1
static int mp1;
int mt6592_prepare_mp0(void) { return 1; }
int mt6592_prepare_mp1_cpu(unsigned n) {
    assert(n == 0 && REG(JUMP)==VECTOR);
    ++mp1;
    return 0;
}

static void board_test(void) {
    REG(KEY0)=0xdeadbeef;
    assert(!prepare(&w,VECTOR) && w.smp_error==3 && !REG(JUMP));
    memset(&w,0,sizeof w);
    REG(KEY0)=keys[2]; REG(KEY1)=keys[7];
    assert(prepare(&w,VECTOR));
    assert(REG(JUMP)==VECTOR && !REG(KEY0) && !REG(KEY1));
    for (unsigned i=1;i<4;++i) {
        assert(release(&w,i) && REG(KEY0)==keys[i] && !mp1);
    }
    assert(!release(&w,4) && w.smp_error==7 && w.smp_detail==4);
    assert(mp1==1 && !REG(KEY1));
}
#else
static unsigned mode, mc, old;
uint64_t pixi_smc(unsigned fn, unsigned info, unsigned a, unsigned b, unsigned c, unsigned d) {
    if (fn==0x82000601) {
        assert(info==1 && (a==0x02000601 || a==0x02000111));
        return mode==0 ? 0 : 1ull<<32;
    }
    if (fn==0x02000111) {
        ++mc;
        assert(info==6 && a==VECTOR && b==UINT32_MAX && c==UINT32_MAX);
        assert(REG(d)==UINT32_MAX && REG(d+4)==UINT32_MAX && REG(d+8)==2);
        return mode==1 ? 0 : UINT32_MAX;
    }
    ++old;
    assert(a==0x29 && b==VECTOR);
    if (!mode) assert(fn==0x401222);
    else assert(fn==0x82000101 && info==2);
    return mode==3 ? UINT32_MAX : 0;
}

static void board_test(void) {
    assert(prepare(&w,VECTOR) && old==1 && !mc); // legacy
    mode=1;
    assert(prepare(&w,VECTOR) && old==1 && mc==1);
    mode=2;
    assert(prepare(&w,VECTOR) && old==2 && mc==2); // fallback
    mode=3;
    assert(!prepare(&w,VECTOR) && w.smp_error==8 && w.smp_detail==UINT32_MAX);
    regs[2]=0x80;
    assert(release(&w,1) && regs[2]==0x80 && !regs[3]);
    assert(release(&w,2) && regs[4]==0x20088 && regs[5]==0x10000001);
}
#endif

int main(void) {
    board_test();
    memset(&w,0,sizeof w);
    ctl=2;
    uint32_t saved=enable_wakeup(&w);
    assert(ctl==3 && saved==2);
    for (unsigned i=1;i<SMP_LIMIT;++i) {
        signal_cpu(&w,i);
        assert(sgi==(1u<<(16+i)));
        assert(w.smp_signalled==(1u<<(i+1))-2 && events==i);
    }
    restore_distributor(saved);
    assert(ctl==2);
    return 0;
}
