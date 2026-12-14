// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
// The first 16 KiB contain the mailbox. Each secondary owns a 16 KiB stack.
#ifdef SMP_QEMU
#define SMP_BASE 0x40300000
#else
#define SMP_BASE 0x8f000000
#endif
#if BOARD == 1
#define SMP_LIMIT 8
#else
#define SMP_LIMIT 4
#endif
#ifndef __ASSEMBLER__
#include "worker.h"
struct tile {
    const float *a, *b;
    float *out;
    unsigned first, end;
};
void smp_start(struct worker *w);
void smp_compute(struct worker *w, const struct tile *tile);
void compute_rows(struct worker *w, const struct tile *tile, unsigned cpu);
#endif
