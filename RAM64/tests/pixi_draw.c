// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <assert.h>
#include <string.h>
#define main pixi_renderer_main
#include "../firmware/pixi_display.c"
#undef main

static _Alignas(4) uint8_t frame[BYTES],expected[BYTES];

static void test_span(void) {
    for (unsigned offset=4;offset<8;offset++) {
        for (unsigned n=0;n<=WIDTH;n++) {
            const uint32_t rgb=0xa3c852;
            unsigned bytes=3*n+16;
            memset(expected,0x39,bytes);
            memset(frame,0x39,bytes);
            for (unsigned i=0;i<3*n;i++) expected[offset+i]=rgb>>(8*(i%3));
            pixi_span(frame+offset,n,rgb);
            assert(!memcmp(frame,expected,bytes));
        }
    }
}
static void test_diamond(void) {
    render(frame);
    for (int y=-HEIGHT/2;y<HEIGHT/2;y++) {
        for (int x=-WIDTH/2;x<WIDTH/2;x++) {
            int d=abs(x)+abs(y);
            unsigned color=d<40 ? 0x5aefc8 : d<64 || d>=120 ? 0x071513 :
                y<0 ? (x<0 ? 0x99ffe4 : 0x41e2b6) : (x<0 ? 0x14ae89 : 0x08765b);
            int pos=3*((y+HEIGHT/2)*WIDTH+x+WIDTH/2);
            for (unsigned i=0;i<3;i++) assert(frame[pos+i]==(uint8_t)(color>>(8*i)));
        }
    }
}
static void test_restore(int running,enum park_status state) {
    if (running) render(frame);
    else pixi_park_screen(frame,state,1);
    memcpy(expected,frame,BYTES);
    int top=(HEIGHT-480)/2;
    box(frame,32,top+23,WIDTH-64,54,0xffffff);
    pixi_clear_overlay(frame,state,running,1);
    assert(!memcmp(expected,frame,BYTES));
    box(frame,24,top+16,WIDTH-48,448,0xffffff);
    pixi_clear_overlay(frame,state,running,0);
    assert(!memcmp(expected,frame,BYTES));
}
int main(void) {
    test_span();
    test_diamond();
    test_restore(1,PARK_UNKNOWN);
    for (int state=PARK_UNKNOWN;state<=PARK_CHARGING;state++) test_restore(0,state);
}
