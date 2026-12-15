// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "usb_glyphs.h"
#include "pixi_park.h"
#include "pixi_rgb.h"

// OEM 9006W aboot format from device/alcatel-9006w/splash.py.
// Render once, without reprogramming clocks, DSI, MDSS or backlight.
enum { WIDTH = 600, HEIGHT = 1024, BYTES = WIDTH*HEIGHT*3 };
static void diamond(volatile uint8_t *fb) {
    for (int y=-119;y<=119;y++) {
        int ay=y<0 ? -y : y;
        volatile uint8_t *p=fb+3*((HEIGHT/2+y)*WIDTH+WIDTH/2);
        int edge=119-ay;
        pixi_span(p-3*edge,edge,y<0 ? 0x99ffe4 : 0x14ae89);
        pixi_span(p,edge+1,y<0 ? 0x41e2b6 : 0x08765b);
        if (ay<64) pixi_span(p-3*(63-ay),127-2*ay,0x071513);
        if (ay<40) pixi_span(p-3*(39-ay),79-2*ay,0x5aefc8);
    }
}
static void render(volatile uint8_t *fb) {
    pixi_span(fb,WIDTH*HEIGHT,0x071513);
    diamond(fb);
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
static void box(volatile uint8_t *fb, int x, int y, int w, int h, unsigned rgb) {
    for (int i=0; i<h; ++i) pixi_span(fb+3*((y+i)*WIDTH+x),w,rgb);
}
// Small bitmap lettering keeps the screen independent of assets and fonts.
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

static void battery(volatile uint8_t *fb, enum park_status status) {
    const unsigned bg=0x04100f, mint=0x57e5bf;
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
}
void pixi_park_screen(volatile uint8_t *fb, enum park_status status, int first) {
    const unsigned bg=0x04100f;
    if (first) {
        pixi_span(fb,WIDTH*HEIGHT,bg);
        label(fb,228,3,"RAM64",0x86b4a8);
        label(fb,755,3,"WAITING FOR USB HOST",0xb1cfc7);
        label(fb,794,3,"CONNECT DATA TO START",0xb1cfc7);
    } else box(fb,60,330,480,300,bg);
    battery(fb,status);
#if !__STDC_HOSTED__
    __asm__ volatile("dsb sy" ::: "memory");
#endif
}
void pixi_clear_overlay(volatile uint8_t *fb,enum park_status status,int running,int toast) {
    // Both diamond and charge icon are below the notice and inside the menu.
    const int top=(HEIGHT-480)/2;
    unsigned bg=running ? 0x071513 : 0x04100f;
    if (toast) box(fb,32,top+23,WIDTH-64,54,bg);
    else {
        box(fb,24,top+16,WIDTH-48,448,bg);
        if (running) diamond(fb);
        else battery(fb,status);
    }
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
    const volatile uint32_t *words=(const volatile uint32_t *)fb;
    for (unsigned i=0; i<BYTES/4; ++i) {
        crc ^= words[i];
        for (unsigned bit=0; bit<32; ++bit)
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
