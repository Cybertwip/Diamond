// SPDX-License-Identifier: GPL-2.0-only
// Fake observer window. Record every submitted command and drive the actual
// key debounce, charger status and timer restore paths without a tablet.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "pixi_park.h"

static volatile uint32_t *reg(uintptr_t addr);
static void sync_io(void);
static void wait_for_sample(int stream);
static unsigned control, step;
static unsigned timer_control(void) { return control; }
static void set_timer_control(unsigned value) { control=value; }
#define REG(addr) (*reg(addr))
#include "../firmware/pixi_park.c"

static uint32_t regs[4][7], version=0x20010000, map[128], volume=1;
static unsigned last, reads, screens, restored, absent;
static uint8_t pixel;

static volatile uint32_t *reg(uintptr_t addr) {
    if (addr==CORE) return &version;
    if (addr==VOL_UP) return &volume;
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
static void wait_for_sample(int stream) {
    assert(stream && (control&0xfc)==0xf4);
    ++step;
    assert(step<64);
    if (step==10) regs[1][6]=0; // no automatic boot on cable removal
    // Held at boot, then released. Ignore a brief tap. Require a fresh hold.
    int pressed=step<15 || step==17 || (step>=43 && step<54);
    if (absent) volume=!pressed;
    else regs[0][6]=pressed;
}

int main(int argc, char **argv) {
    if (argc==2) {
        uint8_t fdt[4096];
        size_t len=fread(fdt,1,sizeof fdt,stdin);
        assert(charger_fdt(fdt,len)==atoi(argv[1]));
        for (size_t i=0; i<len; ++i) assert(!charger_fdt(fdt,i));
        return 0;
    }
    assert(!inputs().pon);
    map[0]=8<<8; map[1]=0x13<<8; map[2]=0x12<<8; map[3]=0x10<<8;
    version=0x50000000;
    assert(!inputs().pon && !cable_wake(inputs()) && reads==0);
    version=0x20010000;
    struct inputs in=inputs();
    assert(in.pon==OBS && in.usb==OBS+0x8000 && power_state(in)==PARK_UNKNOWN);
    for (int i=0; i<4; ++i) regs[i][2]=1;
    regs[0][6]=0x10;
    assert(!cable_wake(in) && power_state(in)==PARK_DISCONNECTED);
    regs[1][6]=2;
    assert(cable_wake(in) && power_state(in)==PARK_USB);
    regs[0][6]=2;
    assert(cable_wake(in));
    regs[0][6]=0x80;
    assert(!cable_wake(in));
    regs[3][6]=0x20;
    assert(power_state(in)==PARK_USB);
    regs[2][6]=128;
    assert(power_state(in)==PARK_CHARGING);
    for (unsigned fault=2; fault<=8; fault*=2) {
        regs[1][2]=1|fault;
        assert(power_state(in)==PARK_UNKNOWN);
    }
    regs[1][2]=1;
    struct key invalid={1,11};
    assert(!start_key(&invalid,-1) && !start_key(&invalid,0));
    regs[0][6]=1;
    control=0x203;
    parked(in);
    assert(step==54 && control==0x203 && screens==2 && restored==1);
    step=0; absent=1; volume=0;
    parked((struct inputs){0});
    assert(step==54 && control==0x203 && screens==2 && restored==1);
    return 0;
}
