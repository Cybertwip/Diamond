// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "usb_glyphs.h"
#include "pixi_park.h"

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

#if __STDC_HOSTED__ || defined(USB_DEVICE)
// Small bitmap lettering keeps the screen independent of assets and fonts.
static const uint8_t letters[26][7] = {
    {14,17,17,31,17,17,17},{30,17,17,30,17,17,30},{15,16,16,16,16,16,15},
    {30,17,17,17,17,17,30},{31,16,16,30,16,16,31},{31,16,16,30,16,16,16},
    {15,16,16,23,17,17,15},{17,17,17,31,17,17,17},{14,4,4,4,4,4,14},
    {7,2,2,2,2,18,12},{17,18,20,24,20,18,17},{16,16,16,16,16,16,31},
    {17,27,21,21,17,17,17},{17,25,25,21,19,19,17},{14,17,17,17,17,17,14},
    {30,17,17,30,16,16,16},{14,17,17,17,21,18,13},{30,17,17,30,20,18,17},
    {15,16,16,14,1,1,30},{31,4,4,4,4,4,4},{17,17,17,17,17,17,14},
    {17,17,17,17,17,10,4},{17,17,17,21,21,27,17},{17,17,10,4,10,17,17},
    {17,17,10,4,4,4,4},{31,1,2,4,8,16,31}
};

static void box(volatile uint8_t *fb, int x, int y, int w, int h, unsigned rgb) {
    for (int i=0; i<h; ++i) {
        volatile uint8_t *p=fb+3*((y+i)*WIDTH+x);
        for (int j=0; j<w; ++j) {
            *p++=rgb; *p++=rgb>>8; *p++=rgb>>16;
        }
    }
}

static void label(volatile uint8_t *fb, int y, int scale, const char *s, unsigned rgb) {
    static const uint8_t plus[7]={0,4,4,31,4,4,0};
    int width=0;
    for (int i=0; s[i]; ++i) width+=7*scale;
    int x=(WIDTH-width)/2+scale;
    for (; *s; ++s, x+=7*scale) {
        if (*s==' ') continue;
        const uint8_t *g=*s=='+' ? plus : *s>='A' ? letters[*s-'A'] : usb_glyphs[*s-'0'];
        for (int i=0; i<7; ++i)
            for (int j=0; j<5; ++j)
                if (g[i]&(16u>>j)) box(fb,x+j*scale,y+i*scale,scale,scale,rgb);
    }
}

void pixi_park_screen(volatile uint8_t *fb, enum park_status status, int first) {
    const unsigned bg=0x04100f, mint=0x57e5bf;
    if (first) {
        box(fb,0,0,WIDTH,HEIGHT,bg);
        label(fb,228,3,"RAM64",0x86b4a8);
        label(fb,755,3,"HOLD POWER OR VOL +",0xb1cfc7);
        label(fb,794,3,"THEN RELEASE TO START",0xb1cfc7);
    } else box(fb,60,330,480,300,bg);
    unsigned accent=status==PARK_CHARGING ? mint :
                    status==PARK_DISCONNECTED ? 0xf4b568 : 0x99c3bd;
    // An unfilled outline avoids implying a measured state of charge.
    box(fb,193,390,203,110,accent);
    box(fb,185,398,219,94,accent);
    box(fb,194,405,201,80,bg);
    box(fb,200,399,189,92,bg);
    box(fb,412,426,12,38,accent);
    if (status==PARK_CHARGING) {
        for (int i=0; i<36; ++i) {
            box(fb,300-i,410+i,8+i*3/4,1,mint);
            box(fb,289+i/4,445+i,34-i*3/4,1,mint);
        }
    } else {
        box(fb,277,424,11,42,accent);
        box(fb,300,424,11,42,accent);
    }
    label(fb,560,5,status==PARK_CHARGING ? "CHARGING" :
          status==PARK_USB ? "USB POWER" :
          status==PARK_DISCONNECTED ? "UNPLUGGED" : "CHARGE MODE",accent);
#if !__STDC_HOSTED__
    __asm__ volatile("dsb sy" ::: "memory");
#endif
}
#endif

#if __STDC_HOSTED__
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    static uint8_t frame[BYTES];
    render(frame);
    if (argc==3) pixi_park_screen(frame,atoi(argv[2]),1);
    else if (argc==2) mark(frame,atoi(argv[1]));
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

static volatile uint8_t *verified_frame(uint32_t *crc) {
    // The reserved span is larger than one frame. Check sector-aligned
    // starts without accessing any display registers. The sample only
    // filters candidates. Require one unique, full-frame CRC match.
    _Static_assert(PIXI_PROBE%4 == 0 && PIXI_PROBE+4 <= BYTES, "invalid sample");
    unsigned checks = 0;
    uint32_t addr = 0;
    for (unsigned offset=0; offset<=PIXI_FB_SIZE-BYTES; offset+=512) {
        uint32_t candidate = PIXI_FB_BASE + offset;
        uint32_t sample = *(volatile const uint32_t *)(candidate + PIXI_PROBE);
        if (sample != PIXI_SPLASH_SAMPLE && sample != PIXI_RAM64_SAMPLE) continue;
        // Bound boot time even if this memory is full of repeated pixels.
        if (++checks > 4) return 0;
        uint32_t value = frame_crc((void *)candidate);
        if (value != PIXI_SPLASH_CRC && value != PIXI_RAM64_CRC) continue;
        if (addr) return 0;
        addr = candidate;
        *crc = value;
    }
    return (volatile uint8_t *)addr;
}
volatile uint8_t *pixi_frame(void) {
    uint32_t crc;
    return verified_frame(&crc);
}
void pixi_restore(volatile uint8_t *fb) {
    render(fb);
    __asm__ volatile("dsb sy" ::: "memory");
}
void pixi_latch(struct worker *w) {
    uint32_t crc=0;
    volatile uint8_t *fb=verified_frame(&crc);
    if (!fb) return;
    if (crc!=PIXI_RAM64_CRC) pixi_restore(fb);
    w->display_addr=(uintptr_t)fb;
}
#endif
