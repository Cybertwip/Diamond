// SPDX-License-Identifier: MPL-2.0
// A normal child process. No link against the allocator and no private
// allocation entry point. Verify that ordinary malloc reached the pool.
#include "Shared.h"
#include <dlfcn.h>
#include <errno.h>
#include <malloc/malloc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static _Atomic uint64_t *stats;
static int finish(enum HRResult result) {
    stats[HR_RESULT]=result;
    return result==HR_PASS ? 0 : 1;
}

// A different nonzero, compressible repeating sequence for each block.
// Include the absolute block number to detect aliases or reordered restores.
static void pattern(uint64_t *words, size_t index) {
    uint64_t x=(index+1)*0x9e3779b97f4a7c15ULL;
    for (int i=0;i<32;i++) {
        x^=x>>12; x^=x<<25; x^=x>>27;
        words[i]=x*0x2545f4914f6cdd1dULL;
    }
    for (size_t n=256;n<HR_BLOCK;n*=2)
        memcpy((uint8_t *)words+n,words,n);
}

int main(void) {
    void *(*get_report)(void)=dlsym(RTLD_DEFAULT,"hyperram_report");
    if (!get_report || !(stats=get_report())) return 73;
    size_t total=stats[HR_CAPACITY];
    uint8_t *memory=malloc(total);
    if (!memory) return finish(HR_ALLOC_FAILED);
    malloc_zone_t *zone=malloc_zone_from_ptr(memory);
    if (!zone || !zone->zone_name || strcmp(zone->zone_name,"HyperRAM") ||
        stats[HR_RESERVED]!=total) return finish(HR_NOT_ROUTED);
    static uint64_t expected[HR_BLOCK/8];
    for (size_t off=0;off<total;off+=HR_BLOCK) {
        if (stats[HR_RESULT]==HR_CANCELLED) return 2;
        pattern(expected,off/HR_BLOCK);
        memcpy(memory+off,expected,HR_BLOCK);
        stats[HR_WRITTEN]=off+HR_BLOCK;
    }
    if (stats[HR_TOUCHED]!=total || !stats[HR_PACKED]) return finish(HR_NOT_ROUTED);
    // Try one more managed allocation. Do not count ordinary allocation
    // failure as exhaustion unless this pool rejected it.
    uint64_t denied=stats[HR_DENIED];
    errno=0;
    void *extra=malloc(HR_BLOCK);
    if (extra || errno!=ENOMEM || stats[HR_DENIED]!=denied+1) return finish(HR_OVERFLOW);
    for (size_t off=0;off<total;off+=HR_BLOCK) {
        if (stats[HR_RESULT]==HR_CANCELLED) return 2;
        pattern(expected,off/HR_BLOCK);
        if (memcmp(memory+off,expected,HR_BLOCK)) {
            const uint8_t *bytes=(const uint8_t *)expected;
            size_t i=0;
            while (i<HR_BLOCK && memory[off+i]==bytes[i]) i++;
            stats[HR_OFFSET]=off+i;
            return finish(HR_CORRUPT);
        }
        stats[HR_VERIFIED]=off+HR_BLOCK;
    }
    // Keep the peak and final counts visible. Process exit releases all pages.
    return finish(stats[HR_RESTORES] ? HR_PASS : HR_NOT_ROUTED);
}
