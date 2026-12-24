// SPDX-License-Identifier: MPL-2.0
#ifndef DIAMOND_RAM64_H
#define DIAMOND_RAM64_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

#define RAM64_FACTOR 16UL
#define RAM64_PAGE 128u
#ifdef __cplusplus
extern "C" {
#endif

// A handle belongs to one pool and becomes invalid on free. Zero is failure.
typedef uint16_t ram64_handle_t;
typedef struct {
    uint8_t *data;
    uint16_t bytes, used, top;
} ram64_pool_t;

bool ram64_init(ram64_pool_t *pool, void *storage, uint16_t bytes);
uint32_t ram64_capacity(const ram64_pool_t *pool);
uint32_t ram64_available(const ram64_pool_t *pool);
uint16_t ram64_used(const ram64_pool_t *pool);
ram64_handle_t ram64_alloc(ram64_pool_t *pool, uint32_t bytes);
bool ram64_free(ram64_pool_t *pool, ram64_handle_t handle);
bool ram64_read(const ram64_pool_t *pool, ram64_handle_t handle,
                uint32_t offset, void *out, uint16_t count);
bool ram64_write(ram64_pool_t *pool, ram64_handle_t handle,
                 uint32_t offset, const void *src, uint16_t count);

// Fixed addresses for the AVR ABI. These blocks share the physical budget.
void *ram64_malloc(ram64_pool_t *pool, size_t bytes);
void *ram64_calloc(ram64_pool_t *pool, size_t count, size_t bytes);
void *ram64_realloc(ram64_pool_t *pool, void *ptr, size_t bytes);
void ram64_release(ram64_pool_t *pool, void *ptr);
ram64_pool_t *ram64_heap(void); // defined by RAM64_DEFINE_HEAP in one translation unit

#ifdef __cplusplus
}
template<uint16_t Bytes> class RAM64Pool {
    static_assert(Bytes >= 128 && Bytes <= 8192 && Bytes % 8 == 0, "Use 128..8192 bytes in multiples of eight");
    ram64_pool_t pool;
    uint8_t space[Bytes];
public:
    RAM64Pool() { ram64_init(&pool, space, Bytes); }
    RAM64Pool(const RAM64Pool&) = delete;
    RAM64Pool& operator=(const RAM64Pool&) = delete;
    ram64_pool_t *get() { return &pool; }
    uint32_t capacity() const { return ram64_capacity(&pool); }
    uint32_t available() const { return ram64_available(&pool); }
    uint16_t used() const { return ram64_used(&pool); }
    ram64_handle_t allocate(uint32_t n) { return ram64_alloc(&pool,n); }
    bool release(ram64_handle_t h) { return ram64_free(&pool,h); }
    bool read(ram64_handle_t h,uint32_t at,void *dst,uint16_t n) const {
        return ram64_read(&pool,h,at,dst,n);
    }
    bool write(ram64_handle_t h,uint32_t at,const void *src,uint16_t n) {
        return ram64_write(&pool,h,at,src,n);
    }
};
#endif

// Opt in once, in the sketch. No token rewriting of user code or core headers.
// Zero-initialized storage is usable before global C++ constructors run.
#ifdef __AVR__
#ifdef __cplusplus
#define RAM64_C extern "C"
#else
#define RAM64_C
#endif
#define RAM64_DEFINE_HEAP(N) \
    RAM64_C ram64_pool_t *ram64_heap(void) { \
        static uint8_t arena[((N)>=128 && (N)<=8192 && (N)%8==0) ? (N) : -1]; \
        static ram64_pool_t pool; \
        if (!pool.data) ram64_init(&pool,arena,sizeof arena); \
        return &pool; \
    } \
    RAM64_C void *malloc(size_t n) { return ram64_malloc(ram64_heap(),n); } \
    RAM64_C void *calloc(size_t n,size_t s) { return ram64_calloc(ram64_heap(),n,s); } \
    RAM64_C void *realloc(void *p,size_t n) { return ram64_realloc(ram64_heap(),p,n); } \
    RAM64_C void free(void *p) { ram64_release(ram64_heap(),p); }
#endif
#endif
