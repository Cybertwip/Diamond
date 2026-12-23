// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "power.h"

// w->words is the eager, contiguous pool. J36 can continue initializing
// it between USB polls without touching any extension or reserved memory.
#ifdef RAM64_BANKED
struct bank { uint32_t start, words; };
#include "pool_map.h"

#ifdef RAM64_HYPER
#include "hyper.h"
#endif
static inline unsigned capacity(const struct worker *w) {
#ifdef RAM64_HYPER
    // Only solver scratch may be directly addressed. The rest backs SAVE/LOAD.
    if (w->initialized) return HYPER_SCRATCH;
#endif
    return w->initialized ? POOL_TOTAL_WORDS : w->words;
}

// Return the physically contiguous prefix of a checked logical interval.
// The generated table contains only aligned, usable RAM. Never form an
// address by adding a logical offset across a reserved gap.
static float *span(struct worker *w, unsigned pos, unsigned *length, int zero) {
    if (pos < w->words) {
        if (*length > w->words-pos) *length = w->words-pos;
        return w->ram+pos;
    }
    pos -= w->words;
    for (unsigned i=0; i<sizeof banks/sizeof banks[0]; ++i) {
        if (pos >= banks[i].words) {
            pos -= banks[i].words;
            continue;
        }
        if (*length > banks[i].words-pos) *length = banks[i].words-pos;
        if (zero) {
            // A full page can be invalidated without stalling USB for a
            // gigabyte of stores. Partial zeroes retain neighbouring data.
            unsigned left = PAGE_WORDS - pos%PAGE_WORDS;
            if (*length > left) *length = left;
        }
        float *base = (float *)(uintptr_t)banks[i].start;
        for (unsigned p=pos/PAGE_WORDS; p*PAGE_WORDS < pos+*length; ++p) {
            unsigned page = (banks[i].start-0x80000000u)/(4*PAGE_WORDS) + p;
            uint32_t bit = 1u << (page%32);
            uint32_t *slot = w->initialized + page/32;
            service_power(w);
            if (zero && *length == PAGE_WORDS) {
                *slot &= ~bit;
                return NULL;
            }
            if (!(*slot & bit)) {
                // Scrub even on a partial PUT. GET and math must never
                // expose DRAM left by the bootloader or a previous boot.
                volatile float *at = base+p*PAGE_WORDS;
                for (unsigned j=0; j<PAGE_WORDS; ++j) at[j] = 0;
                *slot |= bit;
            }
        }
        return base+pos;
    }
    __builtin_unreachable(); // every caller checks capacity before translation
}

static inline float *direct(struct worker *w, unsigned pos, unsigned length) {
    unsigned n = length;
    float *p = span(w,pos,&n,0);
    return n == length ? p : NULL;
}
#else
static inline unsigned capacity(const struct worker *w) { return w->words; }
static inline float *span(struct worker *w, unsigned pos, unsigned *length, int zero) {
    (void)length;
    (void)zero;
    return w->ram+pos;
}
static inline float *direct(struct worker *w, unsigned pos, unsigned length) {
    (void)length;
    return w->ram+pos;
}
#endif

// Work in FP32 words throughout, including transfers split across banks.
static void pool_transfer(struct worker *w, unsigned pos, float *data, unsigned count, unsigned op) {
    while (count) {
        unsigned n = count;
        float *p = span(w,pos,&n,op == ZERO);
        if (op == GET) {
            for (unsigned i=0; i<n; ++i) data[i] = p[i];
        } else if (op == PUT) {
            for (unsigned i=0; i<n; ++i) p[i] = data[i];
        } else if (p) {
            for (unsigned i=0; i<n; ++i) {
                if (!(i & 16383)) service_power(w);
                p[i] = 0;
            }
        }
        if (data) data += n;
        pos += n;
        count -= n;
    }
}
