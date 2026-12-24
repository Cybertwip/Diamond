// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#pragma once
#include "worker.h"

// Diamond addresses memory in 32-bit words. Widen before multiplying.
#define HYPER_SCRATCH (3u * DIM * DIM)
#define HYPER_BYTES (16ull * 4 * (POOL_TOTAL_WORDS - HYPER_SCRATCH))
#define HYPER_INFO 15u
#define HYPER_TRIM 16u
#define HYPER_STATS 17u
#define HYPER_MATH 18u // MATMUL through GELU in Diamond order
#define HYPER_FULL ((enum status)8)
#define HYPER_CORRUPT ((enum status)9)

enum status hyper_dispatch(struct worker *w, unsigned *reply);
unsigned hyper_wifi(void *worker, const uint32_t *header, const float *data, float *out)
    __attribute__((visibility("hidden")));
