// SPDX-License-Identifier: MPL-2.0
#pragma once
#include <stdint.h>
#include <stdatomic.h>

// One anonymous session per launch. Only counters cross the process boundary.
#define HR_MAGIC 0x4859504552363402ULL
#define HR_MIB (1024ULL * 1024)
#define HR_BLOCK (256 * 1024)
#define HR_MIN_MB 16
#define HR_MAX_MB 1048576
#define HR_FACTOR 16
enum HRIndex {
    HR_VERSION, HR_CAPACITY, HR_PID, HR_RESERVED, HR_PEAK, HR_TOUCHED,
    HR_HOT, HR_STORED, HR_PACKED, HR_RAW, HR_RESTORES, HR_DENIED,
    HR_WRITTEN, HR_VERIFIED, HR_RESULT, HR_OFFSET, HR_BUDGET, HR_HOST,
    HR_CPU_BLOCKS, HR_VRAM_BLOCKS, HR_COUNT
};
enum HRResult {
    HR_RUNNING, HR_PASS, HR_ALLOC_FAILED, HR_CORRUPT, HR_OVERFLOW,
    HR_LIMIT, HR_PAGER_ERROR, HR_NOT_ROUTED, HR_CANCELLED
};
static inline uint64_t hr_read(const void *p, enum HRIndex i) {
    return atomic_load_explicit((const _Atomic uint64_t *)p+i,memory_order_acquire);
}
static inline void hr_write(void *p, enum HRIndex i, uint64_t n) {
    atomic_store_explicit((_Atomic uint64_t *)p+i,n,memory_order_release);
}
