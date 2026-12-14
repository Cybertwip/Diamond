// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <stdint.h>

// OEM 9006W aboot format from device/alcatel-9006w/splash.py.
// Render once, without reprogramming clocks, DSI, MDSS or backlight.
enum { WIDTH = 600, HEIGHT = 1024, BYTES = WIDTH*HEIGHT*3 };
static void render(volatile uint8_t *dst) {
    for (int y=-HEIGHT/2; y<HEIGHT/2; ++y) {
        for (int x=-WIDTH/2; x<WIDTH/2; ++x) {
            int ax = x < 0 ? -x : x, ay = y < 0 ? -y : y;
            uint32_t rgb = 0x071513;
            if (ax+ay <= 119) {
                if (y < 0) rgb = x < 0 ? 0x99ffe4 : 0x41e2b6;
                else rgb = x < 0 ? 0x14ae89 : 0x08765b;
                if (ax+ay < 64) rgb = 0x071513;
                if (ax+ay < 40) rgb = 0x5aefc8;
            }
            *dst++ = rgb;
            *dst++ = rgb >> 8;
            *dst++ = rgb >> 16;
        }
    }
}

// One small indicator below the diamond. Paint only on stage changes.
// Code 00 erases it after the host completes configuration.
static void mark(volatile uint8_t *fb, unsigned code) {
    static const uint8_t glyphs[][7] = {
        {14,17,19,21,25,17,14}, {4,12,4,4,4,4,14}, {14,17,1,2,4,8,31},
        {30,1,1,14,1,1,30}, {2,6,10,18,31,2,2}, {31,16,16,30,1,1,30},
        {14,16,16,30,17,17,14}, {31,1,2,4,8,8,8}, {14,17,17,14,17,17,14},
        {14,17,17,15,1,1,14}, {17,17,17,17,17,17,14}, {15,16,16,14,1,1,30},
        {30,17,17,30,17,17,30}, {0}
    };
    const unsigned text[] = {10,11,12,13,(code/10)%10,code%10};
    for (unsigned y=0;y<21;y++) {
        volatile uint8_t *p = fb + ((HEIGHT/2+159+y)*WIDTH + WIDTH/2-54)*3;
        for (unsigned x=0;x<108;x++) {
            unsigned bits = glyphs[text[x/18]][y/3];
            uint32_t rgb = code && (bits & (16u >> ((x/3)%6))) ? 0xffcf80 : 0x071513;
            *p++=rgb; *p++=rgb>>8; *p++=rgb>>16;
        }
    }
}

#if __STDC_HOSTED__
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    static uint8_t frame[BYTES];
    render(frame);
    if (argc==2) mark(frame,atoi(argv[1]));
    return fwrite(frame,1,BYTES,stdout) != BYTES;
}
#else
#include "worker.h"
void pixi_step(struct worker *w, unsigned code) {
    if (!w->display_ready || w->usb_step==code) return;
    mark((void *)0x83000000u,code);
    __asm__ volatile("dsb sy" ::: "memory");
    w->usb_step=code;
}
void pixi_latch(struct worker *w) {
    // The reserved region alone doesn't prove this is the live scanout.
    // Require a byte-stream CRC match to the local Diamond splash first.
    volatile uint8_t *fb = (void *)0x83000000u;
    uint32_t crc = ~0u;
    for (unsigned i=0; i<BYTES; ++i) {
        crc ^= fb[i];
        for (unsigned bit=0; bit<8; ++bit)
            crc = (crc>>1) ^ (0xedb88320u & (0u-(crc&1u)));
    }
    if (~crc != PIXI_RAM64_CRC) {
        if (~crc != PIXI_SPLASH_CRC) return;
        render(fb);
    }
    __asm__ volatile("dsb sy" ::: "memory");
    w->display_ready=1;
}
#endif
