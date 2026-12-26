/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_GAMEPAD_REPORTS_H
#define DIAMOND_GAMEPAD_REPORTS_H
#include <stdint.h>
#if __STDC_HOSTED__
#include <string.h>
#endif

struct pad_state {
    uint16_t buttons; /* GIP main input button bits */
    uint16_t triggers[2];
    int16_t axes[4]; /* evdev: positive Y is down */
};
static void pad_word(uint8_t *p, uint16_t v) { p[0]=(uint8_t)v; p[1]=(uint8_t)(v>>8); }

static inline void gip_report(const struct pad_state *s, uint8_t seq, uint8_t out[18]) {
    out[0]=0x20; out[1]=0; out[2]=seq; out[3]=14;
    pad_word(out+4,s->buttons);
    for (int i=0;i<2;i++) pad_word(out+6+2*i,s->triggers[i]);
    for (int i=0;i<4;i++) {
        int v=s->axes[i];
        if (i&1) v=v==INT16_MIN?INT16_MAX:-v;
        pad_word(out+10+2*i,(uint16_t)v);
    }
}

static const uint8_t hid_descriptor[] = {
    0x05,1, 0x09,5, 0xa1,1, /* Generic Desktop / Game Pad */
    0x05,9, 0x19,1, 0x29,12, 0x15,0, 0x25,1, 0x75,1, 0x95,12, 0x81,2,
    0x75,4, 0x95,1, 0x81,3,
    0x05,1, 0x09,0x39, 0x15,0, 0x25,7, 0x35,0, 0x46,0x3b,1,
    0x65,0x14, 0x75,4, 0x95,1, 0x81,0x42, 0x65,0, 0x75,4, 0x81,3,
    0x09,0x30, 0x09,0x31, 0x09,0x33, 0x09,0x34,
    0x16,0,0x80, 0x26,0xff,0x7f, 0x35,0, 0x45,0, 0x75,16, 0x95,4, 0x81,2,
    0x09,0x32, 0x09,0x35, 0x15,0, 0x26,0xff,3, 0x95,2, 0x81,2, 0xc0
};
static inline void hid_report(const struct pad_state *s, uint8_t out[15]) {
    const unsigned bits[]={4,5,6,7,12,13,0,0,3,2,14,15};
    uint16_t b=0;
    for(unsigned i=0;i<12;i++)
        if ((i==6||i==7)?s->triggers[i-6]!=0:((s->buttons>>bits[i])&1)) b |= 1u<<i;
    pad_word(out,b);
    const int x=((s->buttons>>11)&1)-((s->buttons>>10)&1);
    const int y=((s->buttons>>9)&1)-((s->buttons>>8)&1);
    const uint8_t hat[]={7,0,1,6,8,2,5,4,3};
    out[2]=hat[(y+1)*3+x+1];
    for(int i=0;i<4;i++) pad_word(out+3+2*i,s->axes[i]);
    for(int i=0;i<2;i++) pad_word(out+11+2*i,s->triggers[i]);
}
#endif
