// SPDX-License-Identifier: GPL-2.0-only
// Fake observer window. Record every submitted command and drive the actual
// host polling, charger status and timer restore paths without a tablet.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pixi_park.h"

static volatile uint32_t *reg(uintptr_t addr);
static void sync_io(void);
static void wait_for_usb(int stream);
static unsigned control, now, waits;
static uint32_t ticks(void) {return now;}
static unsigned timer_control(void) { return control; }
static void set_timer_control(unsigned value) { control=value; }
#define REG(addr) (*reg(addr))
#include "../firmware/pixi_park.c"

static uint32_t regs[4][7], version=0x20010000, map[128];
static unsigned last, reads, screens, restored, absent;
static uint8_t pixel;

static volatile uint32_t *reg(uintptr_t addr) {
    if (addr==CORE) return &version;
    if (addr>=CORE+0x800 && addr<CORE+0xa00)
        return &map[(addr-CORE-0x800)/4];
    assert(addr>=OBS && addr<OBS+0x400000);
    unsigned apid=(addr-OBS)/0x8000;
    unsigned slot=(addr-OBS)%0x8000;
    assert(apid<4 && (slot==0 || slot==8 || slot==0x18));
    if (!slot) last=apid+1;
    return &regs[apid][slot/4];
}

static void sync_io(void) {
    if (!last) return;
    uint32_t cmd=regs[last-1][0];
    assert(cmd==((1u<<27)|(8u<<4)) || cmd==((1u<<27)|(16u<<4)));
    ++reads;
    last=0;
}

volatile uint8_t *pixi_frame(void) { return absent ? NULL : &pixel; }
void pixi_restore(volatile uint8_t *fb) {
    assert(fb==&pixel);
    ++restored;
}
void pixi_park_screen(volatile uint8_t *fb, enum park_status status, int first) {
    assert(fb==&pixel && first==(!screens));
    if (screens==0) assert(status==PARK_CHARGING);
    if (screens==1) assert(status==PARK_DISCONNECTED);
    ++screens;
}
static void wait_for_usb(int stream) {
    assert(stream && (control&0xfc)==0xf4);
    ++waits;
}

int main(void) {
    assert(!inputs().usb);
    map[1]=0x13<<8; map[2]=0x12<<8; map[3]=0x10<<8;
    version=0x50000000;
    assert(!inputs().usb && reads==0);
    version=0x20010000;
    struct inputs in=inputs();
    assert(in.usb==OBS+0x8000 && power_state(in)==PARK_UNKNOWN);
    for (int i=0; i<4; ++i) regs[i][2]=1;
    assert(power_state(in)==PARK_DISCONNECTED);
    regs[1][6]=2;
    regs[3][6]=0x20;
    assert(power_state(in)==PARK_USB);
    regs[2][6]=128;
    assert(power_state(in)==PARK_CHARGING);
    for (unsigned fault=2; fault<=8; fault*=2) {
        regs[1][2]=1|fault;
        assert(power_state(in)==PARK_UNKNOWN);
    }
    regs[1][2]=1;
    struct pixi_park park;
    control=0x203;
    now=UINT32_MAX-500000u;
    pixi_park_begin(&park);
    assert(screens==1 && park.status==PARK_CHARGING);
    regs[1][6]=0;
    for (unsigned i=0; i<100; ++i) {
        now+=19200000;
        pixi_park_poll(&park);
    }
    assert(waits==100 && screens==2 && !restored && park.status==PARK_DISCONNECTED);
    pixi_park_end(&park);
    assert(control==0x203 && restored==1);
    absent=1;
    version=0;
    pixi_park_begin(&park);
    pixi_park_poll(&park);
    pixi_park_end(&park);
    assert(control==0x203 && screens==2 && restored==1);
    return 0;
}
