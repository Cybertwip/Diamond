// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#include "buttons.h"

// Offsets within the MT6592 GPIO block. Each bank has 16 pins and
// write-one SET/CLR registers. MODE has five 3-bit fields instead.
enum {
    PAD_DIR=0, PAD_PULLEN=0x100, PAD_PULLSEL=0x200, PAD_OUT=0x400,
    PAD_IN=0x500, PAD_MODE=0x600, PAD_SET=4, PAD_CLR=8
};
static const unsigned pads[]={MT6592_J36_KEY_DPAD_UP_GPIO,MT6592_J36_KEY_DPAD_DOWN_GPIO,
                              MT6592_J36_KEY_DPAD_LEFT_GPIO,MT6592_J36_KEY_DPAD_RIGHT_GPIO};
struct j36_dpad { unsigned inputs, armed, probe_up; };

static inline void dpad_init(struct j36_dpad *d) {
    *d=(struct j36_dpad){0};
    for (unsigned i=0;i<4;i++) {
        unsigned pin=pads[i], bank=pin/16*16, bit=1u<<(pin%16);
        unsigned reg=PAD_MODE+pin/5*16, shift=(pin%5)*3;
        unsigned mux=dpad_read(reg);
        // Some loaders leave Up assigned to the unused KPROW2 strobe.
        // Prepare the GPIO as an input before taking back just that field.
        if (pin==MT6592_J36_KPD_ROW2_PAD_TAKEN_BY_DPAD_UP &&
            ((mux>>shift)&7)==MT6592_J36_KPD_MUX_MODE) {
            dpad_write(bank+PAD_DIR+PAD_CLR,bit);
            dpad_write(reg,mux&~(7u<<shift));
            mux=dpad_read(reg);
        }
        if ((mux>>shift)&7) continue;
        dpad_write(bank+PAD_DIR+PAD_CLR,bit);
        dpad_write(bank+PAD_PULLSEL+PAD_SET,bit);
        dpad_write(bank+PAD_PULLEN+PAD_SET,bit);
        d->inputs|=1u<<i;
    }
    d->probe_up=d->inputs&1;
}

// Diamond's key_gpio_read_driven, restricted to Up. On affected boards
// the pull-up alone reads low even when released. The switch grounds the
// pin when held, so keep the pulse bounded and return to input immediately.
static inline unsigned dpad_up_high(void) {
    const unsigned pin=MT6592_J36_KEY_DPAD_UP_GPIO, bank=pin/16*16, bit=1u<<(pin%16);
    if ((dpad_read(PAD_MODE+pin/5*16)>>((pin%5)*3))&7) return 1;
    if (dpad_read(bank+PAD_DIR)&bit) return 1;
    dpad_write(bank+PAD_PULLEN+PAD_CLR,bit);
    dpad_write(bank+PAD_OUT+PAD_SET,bit);
    dpad_write(bank+PAD_DIR+PAD_SET,bit);
    for (volatile unsigned i=0;i<40;i++) {} // mt6592_keys.c gpio_short_settle
    unsigned value=dpad_read(bank+PAD_IN);
    dpad_write(bank+PAD_DIR+PAD_CLR,bit);
    dpad_write(bank+PAD_PULLSEL+PAD_SET,bit);
    dpad_write(bank+PAD_PULLEN+PAD_SET,bit);
    return value&bit;
}

static inline unsigned dpad_sample(struct j36_dpad *d,int active) {
    if (!active) return 0;
    unsigned pressed=0;
    for (unsigned i=0;i<4;i++) {
        if (!(d->inputs&(1u<<i))) continue;
        unsigned pin=pads[i];
        unsigned high=dpad_read(PAD_IN+pin/16*16)&(1u<<(pin%16));
        // The first menu opens well after pull-up settling. Once a
        // passive release is seen, use ordinary reads for this board.
        if (i==0 && d->probe_up) {
            if (high) d->probe_up=0;
            else high=dpad_up_high();
        }
        if (!high) pressed|=1u<<i;
    }
    // Only real samples can release a direction held across boot.
    d->armed|=d->inputs&~pressed;
    return pressed&d->armed;
}
