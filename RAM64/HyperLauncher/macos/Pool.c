// SPDX-License-Identifier: MPL-2.0
// A private, local page cache. Only the pool's own addresses are paged.
// Page transitions and the compression codec run on a normal worker thread.
#include "Pool.h"
#include <compression.h>
#include <errno.h>
#include <fcntl.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <pthread.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define SLOTSIZE 2048u
#define NONE UINT32_MAX
typedef struct {
    size_t bytes;       // size at allocation base only
    uint32_t run;       // remaining blocks, including this block
    uint32_t frame;     // index into resident window, or NONE
    uint32_t first, length;
} Page;
typedef struct { uint32_t next; uint8_t data[SLOTSIZE-sizeof(uint32_t)]; } Slot;
typedef struct { size_t index; _Atomic int done; } Fault;

static struct {
    uint8_t *base, *cache, *encoded, *scratch;
    size_t capacity, blocks, frames, hand, hint, used, touched, hot, stored;
    uint32_t *owner;
    Page *pages;
    Slot *slots;
    uint32_t high, freeSlot, limit;
    _Atomic uint64_t *stats;
    pid_t process;
    int queue[2];
    struct sigaction priorBus, priorSegv;
} pool;
static _Thread_local bool internal;
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;

bool pool_internal(void) { return internal; }
void pool_lock(void) { pthread_mutex_lock(&mutex); }
void pool_unlock(void) { pthread_mutex_unlock(&mutex); }

static void *region(size_t bytes, int prot) {
    void *p=mmap(NULL,bytes,prot,MAP_ANON|MAP_PRIVATE,-1,0);
    return p==MAP_FAILED ? NULL : p;
}
static uint8_t *arena(size_t bytes) {
    // A block-aligned base also satisfies every supported alignment.
    uint8_t *raw=region(bytes+HR_BLOCK,PROT_NONE);
    if (!raw) return NULL;
    size_t lead=(-(uintptr_t)raw)&(HR_BLOCK-1);
    if (lead) munmap(raw,lead);
    munmap(raw+lead+bytes,HR_BLOCK-lead);
    return raw+lead;
}
static void publish(void) {
    pool.stats[HR_RESERVED]=pool.used*HR_BLOCK;
    if (pool.stats[HR_PEAK]<pool.used*HR_BLOCK) pool.stats[HR_PEAK]=pool.used*HR_BLOCK;
    pool.stats[HR_TOUCHED]=pool.touched*HR_BLOCK;
    pool.stats[HR_HOT]=pool.hot*HR_BLOCK;
    pool.stats[HR_STORED]=pool.stored*SLOTSIZE;
}
static _Noreturn void fail(enum HRResult reason) {
    pool.stats[HR_RESULT]=reason;
    _exit(74);
}
static uint8_t *address(size_t index) { return pool.base+index*HR_BLOCK; }
static uint8_t *frame(size_t index) { return pool.cache+index*HR_BLOCK; }

// A separate hot alias stays accessible to the pager after withdrawal.
static void withdraw(size_t index) {
    if (mmap(address(index),HR_BLOCK,PROT_NONE,MAP_ANON|MAP_PRIVATE|MAP_FIXED,-1,0)==MAP_FAILED)
        fail(HR_PAGER_ERROR);
}

static void pack(Page *page, uint8_t *bytes) {
    size_t length=compression_encode_buffer(pool.encoded,HR_BLOCK-1,bytes,HR_BLOCK,
                                           pool.scratch,COMPRESSION_LZ4_RAW);
    const uint8_t *src=length ? pool.encoded : bytes;
    if (!length) { length=HR_BLOCK; ++pool.stats[HR_RAW]; }
    else ++pool.stats[HR_PACKED];
    page->length=(uint32_t)length;
    uint32_t *next=&page->first;
    while (length) {
        if (pool.stored>=pool.limit) fail(HR_LIMIT);
        uint32_t id=pool.freeSlot;
        if (id==NONE) id=pool.high++;
        else pool.freeSlot=pool.slots[id].next;
        *next=id;
        Slot *s=&pool.slots[id];
        size_t n=length<sizeof s->data ? length : sizeof s->data;
        memcpy(s->data,src,n);
        next=&s->next;
        src+=n;
        length-=n;
        ++pool.stored;
    }
    *next=NONE;
}

// A cooperative cache owns one complete block and has finished writing
// it. Move it out of the resident window immediately. Reserve enough
// slots for raw data before withdrawing, leaving headroom for heap faults.
__attribute__((visibility("default"))) int hyper64_park_block(void *ptr,unsigned domain) {
    if ((domain!=1 && domain!=2) || !pool_owns(ptr)) return 0;
    pool_lock();
    const size_t worst=(HR_BLOCK+sizeof(pool.slots->data)-1)/sizeof(pool.slots->data);
    if (pool_size(ptr)!=HR_BLOCK || pool.stored+worst>pool.limit/2) {
        pool_unlock();
        return 0;
    }
    size_t index=((uintptr_t)ptr-(uintptr_t)pool.base)/HR_BLOCK;
    Page *p=&pool.pages[index];
    if (p->frame!=NONE) {
        withdraw(index);
        pack(p,frame(p->frame));
        pool.owner[p->frame]=NONE;
        p->frame=NONE;
        --pool.hot;
        publish();
    }
    int ok=p->length!=0;
    if (ok) ++pool.stats[domain==1 ? HR_CPU_BLOCKS : HR_VRAM_BLOCKS];
    pool_unlock();
    return ok;
}

static void discard(Page *p, uint8_t *dst) {
    size_t length=p->length;
    uint32_t id=p->first;
    while (length) {
        if (id>=pool.high) fail(HR_PAGER_ERROR);
        Slot *slot=&pool.slots[id];
        size_t n=length<sizeof slot->data ? length : sizeof slot->data;
        if (dst) memcpy(pool.encoded+p->length-length,slot->data,n);
        uint32_t next=slot->next;
        slot->next=pool.freeSlot;
        pool.freeSlot=id;
        --pool.stored;
        id=next;
        length-=n;
    }
    if (dst) {
        if (p->length==HR_BLOCK) memcpy(dst,pool.encoded,HR_BLOCK);
        else if (compression_decode_buffer(dst,HR_BLOCK,pool.encoded,p->length,
                                           pool.scratch,COMPRESSION_LZ4_RAW)!=HR_BLOCK)
            fail(HR_PAGER_ERROR);
        ++pool.stats[HR_RESTORES];
    }
    p->length=0;
}

static void map_frames(size_t index,uint8_t *dst,size_t count) {
    // Publish a fully populated mapping in one step. No partially restored
    // bytes are visible to concurrent readers of the same allocation.
    mach_vm_address_t target=(uintptr_t)address(index);
    vm_prot_t current,maximum;
    kern_return_t kr=mach_vm_remap(mach_task_self(),&target,count*HR_BLOCK,0,
        VM_FLAGS_FIXED|VM_FLAGS_OVERWRITE,mach_task_self(),(uintptr_t)dst,
        FALSE,&current,&maximum,VM_INHERIT_COPY);
    if (kr!=KERN_SUCCESS || !(current&VM_PROT_WRITE)) fail(HR_PAGER_ERROR);
}

static void resolve(size_t index,size_t keep,size_t count) {
    Page *p=&pool.pages[index];
    if (!p->run) fail(HR_PAGER_ERROR);
    if (p->frame!=NONE) return; // another thread just populated this block
    if (pool.hot<pool.frames) {
        while (pool.owner[pool.hand]!=NONE) pool.hand=(pool.hand+1)%pool.frames;
    } else {
        // Never evict an earlier block of the buffer being prepared.
        // count <= frames, and index itself is not resident.
        while (pool.owner[pool.hand]>=keep && pool.owner[pool.hand]<keep+count)
            pool.hand=(pool.hand+1)%pool.frames;
    }
    uint32_t f=(uint32_t)pool.hand;
    pool.hand=(pool.hand+1)%pool.frames;
    uint32_t old=pool.owner[f];
    uint8_t *dst=frame(f);
    if (old!=NONE) {
        // Withdraw before copying, so a racing writer waits for its own turn.
        // Stage the incoming block first to free its backing before eviction.
        withdraw(old);
        pool.pages[old].frame=NONE;
        if (p->length) {
            uint8_t *spare=frame(pool.frames);
            discard(p,spare);
            pack(&pool.pages[old],dst);
            memcpy(dst,spare,HR_BLOCK);
        } else {
            pack(&pool.pages[old],dst);
            memset(dst,0,HR_BLOCK);
            ++pool.touched;
        }
    } else {
        ++pool.hot;
        if (p->length) discard(p,dst);
        else { memset(dst,0,HR_BLOCK); ++pool.touched; }
    }
    map_frames(index,dst,1);
    pool.owner[f]=(uint32_t)index;
    p->frame=f;
}

// A kernel read into a PROT_NONE buffer returns EFAULT instead of
// delivering the user-space signal. Prepare new buffers that fit in
// the hot cache before returning them. Larger ranges stay demand paged.
static void prepare_buffer(size_t start,size_t count) {
    if (count>pool.frames) return;
    // Map a contiguous run in one operation. Anonymous zero-fill leaves
    // first writes to the caller's threads, outside the allocator lock.
    size_t first=pool.hand;
    if (count<=pool.frames-pool.hot && first+count<=pool.frames) {
        size_t j=0;
        while (j<count && pool.owner[first+j]==NONE &&
               pool.pages[start+j].frame==NONE && !pool.pages[start+j].length) ++j;
        if (j==count) {
            uint8_t *dst=frame(first);
            // Recycled cache frames can contain payload from a previous owner.
            if (mmap(dst,count*HR_BLOCK,PROT_READ|PROT_WRITE,
                     MAP_FIXED|MAP_ANON|MAP_PRIVATE,-1,0)==MAP_FAILED)
                fail(HR_PAGER_ERROR);
            map_frames(start,dst,count);
            for (j=0;j<count;j++) {
                pool.owner[first+j]=(uint32_t)(start+j);
                pool.pages[start+j].frame=(uint32_t)(first+j);
            }
            pool.hot+=count;
            pool.touched+=count;
            pool.hand=(first+count)%pool.frames;
            return;
        }
    }
    for (size_t j=0;j<count;j++) resolve(start+j,start,count);
}

static void *pager(void *unused) {
    (void)unused;
    internal=true;
    pthread_setname_np("HyperRAM pager");
    for (;;) {
        Fault *fault;
        ssize_t n=read(pool.queue[0],&fault,sizeof fault);
        if (n<0 && errno==EINTR) continue;
        if (n!=sizeof fault) fail(HR_PAGER_ERROR);
        pool_lock();
        resolve(fault->index,0,0);
        publish();
        pool_unlock();
        atomic_store_explicit(&fault->done,1,memory_order_release);
    }
}

bool pool_owns(const void *ptr) {
    return (uintptr_t)ptr-(uintptr_t)pool.base < pool.capacity;
}

static void on_fault(int sig, siginfo_t *info, void *context) {
    int saved=errno;
    if (!pool_owns(info->si_addr)) {
        struct sigaction *prev=sig==SIGBUS ? &pool.priorBus : &pool.priorSegv;
        if (prev->sa_handler==SIG_DFL || prev->sa_handler==SIG_IGN) {
            signal(sig,SIG_DFL);
            raise(sig);
        } else if (prev->sa_flags&SA_SIGINFO) prev->sa_sigaction(sig,info,context);
        else prev->sa_handler(sig);
        return;
    }
    if (getpid()!=pool.process) _exit(74); // fork without exec has no pager
    Fault fault={.index=((uintptr_t)info->si_addr-(uintptr_t)pool.base)/HR_BLOCK};
    Fault *ref=&fault;
    ssize_t n;
    do { n=write(pool.queue[1],&ref,sizeof ref); } while (n<0 && errno==EINTR);
    if (n!=sizeof ref) _exit(74);
    // No allocation, compression, or mutex acquisition in signal context.
    while (!atomic_load_explicit(&fault.done,memory_order_acquire))
        nanosleep(&(struct timespec){.tv_nsec=20000},NULL);
    errno=saved;
}

// Hosts such as PowerEngine install their crash handler in the app
// delegate, after library initialization. Chain it at the first managed
// allocation, before returning any address that can fault.
static pthread_once_t handlers=PTHREAD_ONCE_INIT;
static void install_handlers(void) {
    struct sigaction act={.sa_sigaction=on_fault,.sa_flags=SA_SIGINFO|SA_RESTART};
    sigemptyset(&act.sa_mask);
    if (sigaction(SIGBUS,&act,&pool.priorBus) || sigaction(SIGSEGV,&act,&pool.priorSegv))
        fail(HR_PAGER_ERROR);
}

bool pool_start(void *report, size_t capacity) {
    internal=true;
    pool.stats=report;
    pool.process=getpid();
    pool.blocks=capacity/HR_BLOCK;
    // The slider bounds the sum of hot frames and backing slots.
    // Bookkeeping and the pager's transient scratch are separate.
    size_t budget=capacity/HR_FACTOR;
    pool.frames=budget/(4*HR_BLOCK);
    // Leave room for compressed blocks but keep active worker buffers
    // writable together, including shader and asset batches during startup.
    if (budget>=256*HR_MIB) pool.frames*=3;
    const size_t maxFrames=1536*HR_MIB/HR_BLOCK;
    if (pool.frames>maxFrames) pool.frames=maxFrames;
    pool.freeSlot=NONE;
    pool.limit=(uint32_t)((budget-pool.frames*HR_BLOCK)/SLOTSIZE);
    const int rw=PROT_READ|PROT_WRITE;
    pool.base=arena(capacity);
    pool.cache=region((pool.frames+1)*HR_BLOCK,rw);
    pool.pages=region(pool.blocks*sizeof(Page),rw);
    pool.owner=region(pool.frames*sizeof(uint32_t),rw);
    pool.slots=region(pool.limit*sizeof(Slot),rw);
    pool.encoded=region(HR_BLOCK,rw);
    size_t enc=compression_encode_scratch_buffer_size(COMPRESSION_LZ4_RAW);
    size_t dec=compression_decode_scratch_buffer_size(COMPRESSION_LZ4_RAW);
    pool.scratch=region(1+(enc>dec ? enc : dec),rw);
    if (!pool.base || !pool.cache || !pool.pages || !pool.owner || !pool.slots ||
        !pool.encoded || !pool.scratch || pipe(pool.queue)) return false;
    for (int i=0;i<2;i++) fcntl(pool.queue[i],F_SETFD,FD_CLOEXEC);
    memset(pool.owner,0xff,pool.frames*sizeof(uint32_t));
    pthread_t thread;
    if (pthread_create(&thread,NULL,pager,NULL) || pthread_detach(thread)) return false;
    pool.capacity=capacity;
    internal=false;
    return true;
}

size_t pool_size(const void *ptr) {
    if (!pool_owns(ptr)) return 0;
    uintptr_t off=(uintptr_t)ptr-(uintptr_t)pool.base;
    if (off%HR_BLOCK) return 0;
    return pool.pages[off/HR_BLOCK].bytes;
}

static void claim(size_t from,size_t count,size_t size) {
    for (size_t j=0;j<count;j++) {
        Page *p=&pool.pages[from+j];
        p->run=(uint32_t)(count-j);
        p->frame=NONE;
    }
    pool.pages[from].bytes=size;
}
void *pool_alloc(size_t bytes,size_t alignment) {
    if (!bytes || bytes>pool.capacity) goto denied;
    if (pthread_once(&handlers,install_handlers)) fail(HR_PAGER_ERROR);
    size_t n=(bytes+HR_BLOCK-1)/HR_BLOCK;
    pool_lock();
    if (n<=pool.blocks-pool.used) {
        size_t i=pool.hint;
        // Retry from zero to cover a free extent straddling the hint.
        if (i+n>pool.blocks || pool.pages[i].run || (uintptr_t)address(i)%alignment) i=0;
        size_t start=i;
        for (int pass=0;pass<2;pass++) {
            while (i+n<=pool.blocks) {
                if (pool.pages[i].run) { i+=pool.pages[i].run; continue; }
                if ((uintptr_t)address(i)%alignment) { ++i; continue; }
                size_t j=1;
                while (j<n && !pool.pages[i+j].run) ++j;
                if (j==n) {
                    claim(i,n,bytes);
                    pool.hint=i+n;
                    pool.used+=n;
                    prepare_buffer(i,n);
                    publish();
                    pool_unlock();
                    return address(i);
                }
                i+=j;
            }
            if (!start) break;
            i=0;
        }
    }
    pool_unlock();
denied:
    ++pool.stats[HR_DENIED];
    errno=ENOMEM;
    return NULL;
}

static void release(size_t i,size_t n) {
    for (size_t j=i;j<i+n;j++) {
        Page *p=&pool.pages[j];
        if (p->frame!=NONE) {
            pool.owner[p->frame]=NONE;
            --pool.hot;
            --pool.touched;
        } else if (p->length) {
            discard(p,NULL);
            --pool.touched;
        }
        *p=(Page){0};
    }
    if (mmap(address(i),n*HR_BLOCK,PROT_NONE,MAP_FIXED|MAP_ANON|MAP_PRIVATE,-1,0)==MAP_FAILED)
        fail(HR_PAGER_ERROR);
    pool.used-=n;
    if (i<pool.hint) pool.hint=i;
    if (!pool.used) {
        madvise(pool.slots,(size_t)pool.high*sizeof(Slot),MADV_FREE);
        pool.high=0;
        pool.freeSlot=NONE;
        madvise(pool.cache,(pool.frames+1)*HR_BLOCK,MADV_FREE);
    }
    publish();
}

void pool_free(void *ptr) {
    pool_lock();
    if (!pool_size(ptr)) fail(HR_PAGER_ERROR);
    size_t i=((uintptr_t)ptr-(uintptr_t)pool.base)/HR_BLOCK;
    release(i,pool.pages[i].run);
    pool_unlock();
}

bool pool_resize(void *ptr,size_t bytes) {
    if (!bytes || bytes>pool.capacity) return false;
    size_t i=((uintptr_t)ptr-(uintptr_t)pool.base)/HR_BLOCK;
    size_t n=(bytes+HR_BLOCK-1)/HR_BLOCK;
    pool_lock();
    size_t old=pool.pages[i].run;
    if (i+n>pool.blocks) { pool_unlock(); return false; }
    for (size_t j=old;j<n;j++) {
        if (pool.pages[i+j].run) { pool_unlock(); return false; }
    }
    if (old>n) release(i+n,old-n);
    else if (n>old) {
        claim(i+old,n-old,0);
        pool.used+=n-old;
    }
    pool.pages[i].bytes=bytes;
    for (size_t j=0;j<n;j++) pool.pages[i+j].run=(uint32_t)(n-j);
    prepare_buffer(i,n);
    publish();
    pool_unlock();
    return true;
}
