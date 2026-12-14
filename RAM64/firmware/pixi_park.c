// SPDX-License-Identifier: GPL-2.0-only
// USB enumeration is authoritative even when aboot omits the charger
// argument. PM8916 is read only and supplies the display status.
#include "pixi_park.h"

// APPS EE 0, SID 0, v2/v3 SPMI arbiter. The 9006W DT gives the observer
// window 4 MiB. Resolve APIDs from the hardware mapping, never guess them.
#define CORE 0x0200f000u
#define OBS  0x02c00000u
#if !__STDC_HOSTED__
#define REG(addr) (*(volatile uint32_t *)(uintptr_t)(addr))
static void sync_io(void) { asm volatile("dsb sy" ::: "memory"); }
static uint32_t ticks(void) {
    uint32_t lo,hi;
    asm volatile("mrrc p15,1,%0,%1,c14":"=r"(lo),"=r"(hi));
    return lo;
}
static unsigned timer_control(void) {
    unsigned value;
    asm volatile("mrc p15,0,%0,c14,c1,0":"=r"(value));
    return value;
}
static void set_timer_control(unsigned value) {
    asm volatile("mcr p15,0,%0,c14,c1,0; isb"::"r"(value):"memory");
}
static void wait_for_usb(int stream) {
    // EVNTI=15 generates an event every ~3.4 ms while waiting for setup.
    if (stream) asm volatile("wfe" ::: "memory");
    else asm volatile("yield");
}
#endif

static uintptr_t observer(unsigned peripheral) {
    for (unsigned apid=0; apid<128; ++apid)
        if (((REG(CORE+0x800+4*apid)>>8)&0xfff)==peripheral)
            return OBS+0x8000*apid;
    return 0;
}

static int sample(uintptr_t channel, unsigned offset) {
    if (!channel) return -1;
    // EXT_READL, one byte. Only the observer command port is writable.
    REG(channel)=(1u<<27) | (offset<<4);
    sync_io();
    for (unsigned i=0; i<4096; ++i) {
        unsigned status=REG(channel+8);
        if (status&14) return -1;
        if (status&1) {
            sync_io();
            return REG(channel+0x18)&255;
        }
    }
    return -1;
}


static struct inputs inputs(void) {
    unsigned version=REG(CORE);
    if (version<0x20010000 || version>=0x50000000) return (struct inputs){0};
    return (struct inputs){observer(0x13),observer(0x12),observer(0x10)};
}

static enum park_status power_state(struct inputs in) {
    int usb=sample(in.usb,0x10);
    if (usb<0) return PARK_UNKNOWN;
    if (!(usb&2)) return PARK_DISCONNECTED;
    // Same real-time bits as the board's pm8916-diamond-monitor.c.
    // VBUS or a programmed charger enable alone cannot prove charging.
    int present=sample(in.battery,8), status=sample(in.charger,0x10);
    if (present>=0 && (present&128) && status>=0 && (status&32))
        return PARK_CHARGING;
    return PARK_USB;
}

void pixi_park_begin(struct pixi_park *park) {
    park->frame=pixi_frame();
    park->in=inputs();
    park->status=power_state(park->in);
    if (park->frame) pixi_park_screen(park->frame,park->status,1);
    park->saved=timer_control();
    set_timer_control((park->saved&~0xfcu)|0xf4u);
    park->stream=(timer_control()&0xfc)==0xf4;
    park->last=ticks();
}

void pixi_park_poll(struct pixi_park *park) {
    uint32_t now=ticks();
    if (now-park->last>=2u*19200000u) {
        park->last=now;
        enum park_status status=power_state(park->in);
        if (park->frame && status!=park->status)
            pixi_park_screen(park->frame,status,0);
        park->status=status;
    }
    wait_for_usb(park->stream);
}

void pixi_park_end(struct pixi_park *park) {
    set_timer_control(park->saved);
    if (park->frame) pixi_restore(park->frame);
}
