// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "usb_glyphs.h"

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
    const unsigned text[] = {10,11,12,13,(code/10)%10,code%10};
    for (unsigned y=0;y<21;y++) {
        volatile uint8_t *p = fb + ((HEIGHT/2+159+y)*WIDTH + WIDTH/2-54)*3;
        for (unsigned x=0;x<108;x++) {
            unsigned bits = usb_glyphs[text[x/18]][y/3];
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
    if (!w->display_addr || w->usb_step==code) return;
    mark((void *)w->display_addr,code);
    __asm__ volatile("dsb sy" ::: "memory");
    w->usb_step=code;
}
static uint32_t frame_crc(const volatile uint8_t *fb) {
    uint32_t crc = ~0u;
    for (unsigned i=0; i<BYTES; ++i) {
        crc ^= fb[i];
        for (unsigned bit=0; bit<8; ++bit)
            crc = (crc>>1) ^ (0xedb88320u & (0u-(crc&1u)));
    }
    return ~crc;
}

void pixi_latch(struct worker *w) {
    // The reserved span is larger than one frame. Check sector-aligned
    // starts without accessing any display registers. The sample only
    // filters candidates. Require one unique, full-frame CRC match.
    _Static_assert(PIXI_PROBE%4 == 0 && PIXI_PROBE+4 <= BYTES, "invalid sample");
    unsigned checks = 0;
    uint32_t addr = 0, crc = 0;
    for (unsigned offset=0; offset<=PIXI_FB_SIZE-BYTES; offset+=512) {
        uint32_t candidate = PIXI_FB_BASE + offset;
        uint32_t sample = *(volatile const uint32_t *)(candidate + PIXI_PROBE);
        if (sample != PIXI_SPLASH_SAMPLE && sample != PIXI_RAM64_SAMPLE) continue;
        // Bound boot time even if this memory is full of repeated pixels.
        if (++checks > 4) return;
        uint32_t value = frame_crc((void *)candidate);
        if (value != PIXI_SPLASH_CRC && value != PIXI_RAM64_CRC) continue;
        if (addr) return;
        addr = candidate;
        crc = value;
    }
    if (!addr) return;
    if (crc != PIXI_RAM64_CRC) render((void *)addr);
    __asm__ volatile("dsb sy" ::: "memory");
    w->display_addr=addr;
}
#endif
