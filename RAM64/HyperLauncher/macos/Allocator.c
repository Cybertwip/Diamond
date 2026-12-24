// SPDX-License-Identifier: MPL-2.0
// Per-launch diagnostic allocator. System allocation remains available for
// small objects, the pager, and allocations that predate registration.
#include "Pool.h"
#include <errno.h>
#include <fcntl.h>
#include <malloc/malloc.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

static _Atomic bool ready;
static _Atomic uint64_t *report;
static malloc_zone_t zone;
static bool eligible(size_t n) {
    return n>=HR_BLOCK && atomic_load(&ready) && !pool_internal();
}
static void *hr_malloc(size_t size) {
    return eligible(size) ? pool_alloc(size,16) : malloc(size);
}
static void *hr_calloc(size_t n,size_t size) {
    size_t bytes;
    if (__builtin_mul_overflow(n,size,&bytes)) { errno=ENOMEM; return NULL; }
    return eligible(bytes) ? pool_alloc(bytes,16) : calloc(n,size);
}
static void hr_free(void *p) {
    if (pool_owns(p)) pool_free(p);
    else free(p);
}
static void *hr_realloc(void *p,size_t size) {
    if (!p) return hr_malloc(size);
    bool ours=pool_owns(p);
    if (!ours && !eligible(size)) return realloc(p,size);
    if (ours && size>=HR_BLOCK && pool_resize(p,size)) return p;
    void *q=hr_malloc(size);
    if (q) {
        size_t old=ours ? pool_size(p) : malloc_size(p);
        memcpy(q,p,old<size ? old : size);
        hr_free(p);
    }
    return q;
}
static int hr_posix_memalign(void **out,size_t alignment,size_t bytes) {
    if (!eligible(bytes) || alignment>HR_BLOCK) return posix_memalign(out,alignment,bytes);
    if (alignment<sizeof(void*) || (alignment&(alignment-1))) return EINVAL;
    void *p=pool_alloc(bytes,alignment);
    if (!p) return ENOMEM;
    *out=p;
    return 0;
}
static void *hr_aligned(size_t alignment,size_t bytes) {
    if (!eligible(bytes) || alignment>HR_BLOCK || alignment<sizeof(void*) ||
        (alignment&(alignment-1)) || bytes%alignment) return aligned_alloc(alignment,bytes);
    return pool_alloc(bytes,alignment);
}

// Libsystem can free a pointer inside a different module. Register the
// pool as a real malloc zone so malloc_size, free and realloc agree.
static size_t zsize(malloc_zone_t *z,const void *p) { return pool_size(p); }
static void *zmalloc(malloc_zone_t *z,size_t n) { return hr_malloc(n); }
static void *zcalloc(malloc_zone_t *z,size_t n,size_t s) { return hr_calloc(n,s); }
static void *zvalloc(malloc_zone_t *z,size_t n) { return pool_alloc(n,getpagesize()); }
static void zfree(malloc_zone_t *z,void *p) { hr_free(p); }
static void *zrealloc(malloc_zone_t *z,void *p,size_t s) { return hr_realloc(p,s); }
static void zdestroy(malloc_zone_t *z) {}
static void *zalign(malloc_zone_t *z,size_t alignment,size_t n) {
    void *p=NULL;
    return hr_posix_memalign(&p,alignment,n) ? NULL : p;
}
static kern_return_t ranges(task_t t,void *context,unsigned mask,vm_address_t zone_address,
                            memory_reader_t reader,vm_range_recorder_t recorder) {
    return KERN_NOT_SUPPORTED;
}
static size_t good(malloc_zone_t *z,size_t n) { return n; }
static boolean_t valid(malloc_zone_t *z) { return true; }
static void nop_print(malloc_zone_t *z,boolean_t verbose) {}
static void nop_log(malloc_zone_t *z,void *p) {}
static void lock(malloc_zone_t *z) { pool_lock(); }
static void unlock(malloc_zone_t *z) { pool_unlock(); }
static void stats(malloc_zone_t *z,malloc_statistics_t *s) {
    *s=(malloc_statistics_t){.size_in_use=report[HR_RESERVED],.size_allocated=report[HR_CAPACITY],
                             .max_size_in_use=report[HR_PEAK]};
}
static malloc_introspection_t inspector={
    .enumerator=ranges,.good_size=good,.check=valid,.print=nop_print,.log=nop_log,
    .force_lock=lock,.force_unlock=unlock,.statistics=stats
};
static malloc_zone_t zone={
    .size=zsize,.malloc=zmalloc,.calloc=zcalloc,.valloc=zvalloc,.free=zfree,
    .realloc=zrealloc,.destroy=zdestroy,.zone_name="HyperRAM",
    .introspect=&inspector,.version=5,.memalign=zalign
};

__attribute__((constructor)) static void setup(void) {
    const char *path=getenv("HYPERRAM_REPORT");
    if (!path) return;
    int fd=open(path,O_RDWR|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    if (fd<0 || fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid!=getuid() ||
        st.st_size!=4096 || (st.st_mode&077)!=0) _exit(73);
    report=mmap(NULL,4096,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    close(fd);
    if (report==MAP_FAILED || report[HR_VERSION]!=HR_MAGIC || report[HR_PID]) _exit(73);
    size_t n=report[HR_CAPACITY];
    size_t physical=report[HR_BUDGET];
    if (physical<HR_MIN_MB*HR_MIB || physical>HR_MAX_MB*HR_MIB || physical%HR_MIB ||
        physical>report[HR_HOST] || n!=HR_FACTOR*physical) _exit(73);
    // The allocator is scoped to this child. No inherited loader configuration.
    unsetenv("HYPERRAM_REPORT");
    unsetenv("DYLD_INSERT_LIBRARIES");
    if (!pool_start(report,n)) {
        report[HR_RESULT]=HR_PAGER_ERROR;
        _exit(74);
    }
    malloc_zone_register(&zone);
    atomic_store(&ready,true);
    report[HR_PID]=getpid();
}

// The built-in exerciser only observes the same pool used by ordinary programs.
__attribute__((visibility("default"))) void *hyperram_report(void) { return report; }

// Optional runtime queries. The environment advertises the requested size.
// These functions also confirm that the allocator actually loaded.
__attribute__((visibility("default"))) uint64_t hyperram_physical_bytes(void) {
    return atomic_load(&ready) ? report[HR_BUDGET] : 0;
}
__attribute__((visibility("default"))) uint64_t hyperram_capacity_bytes(void) {
    return atomic_load(&ready) ? report[HR_CAPACITY] : 0;
}
__attribute__((visibility("default"))) uint64_t hyperram_available_bytes(void) {
    uint64_t capacity=hyperram_capacity_bytes();
    return capacity ? capacity-report[HR_RESERVED] : 0;
}

// Modern compilers also emit type-aware allocation calls.
static void *typed_malloc(size_t n,malloc_type_id_t id) { return hr_malloc(n); }
static void *typed_calloc(size_t n,size_t s,malloc_type_id_t id) { return hr_calloc(n,s); }
static void *typed_realloc(void *p,size_t n,malloc_type_id_t id) { return hr_realloc(p,n); }
static void typed_free(void *p,malloc_type_id_t id) { hr_free(p); }
static void *typed_aligned(size_t a,size_t n,malloc_type_id_t id) { return hr_aligned(a,n); }
static int typed_posix(void **p,size_t a,size_t n,malloc_type_id_t id) { return hr_posix_memalign(p,a,n); }

__attribute__((used,section("__DATA,__interpose")))
static const struct { const void *replacement, *original; } operations[]={
    {hr_malloc,malloc},{hr_calloc,calloc},{hr_free,free},{hr_realloc,realloc},
    {hr_aligned,aligned_alloc},{hr_posix_memalign,posix_memalign},
    {typed_malloc,malloc_type_malloc},{typed_calloc,malloc_type_calloc},
    {typed_free,malloc_type_free},{typed_realloc,malloc_type_realloc},
    {typed_aligned,malloc_type_aligned_alloc},{typed_posix,malloc_type_posix_memalign}
};
