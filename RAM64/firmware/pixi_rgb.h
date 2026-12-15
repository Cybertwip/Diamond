// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include <stdint.h>

// Little-endian 9006W scanout is packed BGR888. Four pixels share three
// aligned stores. A clipped span can start on any of four byte offsets.
// Avoid unaligned transfers and reads from the live display buffer.
static inline void pixi_span(volatile uint8_t *p,unsigned n,uint32_t rgb) {
    typedef uint32_t __attribute__((may_alias)) pixel_word;
    while (n && ((uintptr_t)p&3u)) {
        *p++=rgb; *p++=rgb>>8; *p++=rgb>>16;
        --n;
    }
    if (n>=4) {
        rgb&=0xffffffu;
        const uint32_t a=rgb|(rgb<<24),b=(rgb>>8)|(rgb<<16),c=(rgb>>16)|(rgb<<8);
        volatile pixel_word *words=(volatile pixel_word *)p;
        do {
            *words++=a; *words++=b; *words++=c;
            n-=4;
        } while (n>=4);
        p=(volatile uint8_t *)words;
    }
    while (n--) { *p++=rgb; *p++=rgb>>8; *p++=rgb>>16; }
}
