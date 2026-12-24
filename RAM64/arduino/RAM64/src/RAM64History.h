// SPDX-License-Identifier: MPL-2.0
#pragma once
#include "RAM64.h"

// Fixed-size telemetry records. Under physical pressure, discard this
// history only and retry the newest sample. No pointers into packed data.
template<uint8_t Width> class RAM64History {
    static_assert(Width > 0 && Width <= RAM64_PAGE, "Choose 1..128 bytes per record");
    ram64_pool_t *pool;
    ram64_handle_t handle;
    uint16_t records, next, filled;
public:
    RAM64History() : pool(nullptr), handle(0), records(0), next(0), filled(0) {}
    RAM64History(const RAM64History&) = delete;
    RAM64History& operator=(const RAM64History&) = delete;
    ~RAM64History() { if (handle) ram64_free(pool,handle); }

    bool begin(ram64_pool_t *p, uint16_t n) {
        if (handle || !p || !n) return false;
        pool=p;
        records=n;
        handle=ram64_alloc(pool,(uint32_t)records*Width);
        return handle!=0;
    }
    uint16_t count() const { return filled; }
    bool read(uint16_t age, void *out) const {
        if (age>=filled) return false;
        uint16_t i=next>age ? next-1-age : records-1-(age-next);
        return ram64_read(pool,handle,(uint32_t)i*Width,out,Width);
    }
    bool push(const void *sample) {
        if (!handle || !sample) return false;
        if (!ram64_write(pool,handle,(uint32_t)next*Width,sample,Width)) {
            if (!ram64_free(pool,handle)) return false;
            handle=ram64_alloc(pool,(uint32_t)records*Width);
            filled=next=0;
            if (!handle || !ram64_write(pool,handle,0,sample,Width)) return false;
        }
        if (++next==records) next=0;
        if (filled<records) ++filled;
        return true;
    }
};
