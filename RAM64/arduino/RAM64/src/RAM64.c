// SPDX-License-Identifier: MPL-2.0
#include "RAM64.h"
#include <string.h>

// [two-byte page descriptors][packed payload -> ... <- fixed-address heap]
// Tags 0..128 are literal prefixes with an implicit zero tail. Higher tags
// store a repeating pattern of 1..64 bytes. The second byte encodes a start
// bit and the final partial page's length. No external page table or heap.
enum { UNUSED=255, START=128, TAIL=127 };
static uint16_t pages(const ram64_pool_t *p) { return p->bytes/8; }
static uint8_t length(uint8_t tag) { return tag==UNUSED ? 0 : tag>128 ? tag-128 : tag; }
static uint16_t position(const ram64_pool_t *p,uint16_t page) {
    uint16_t at=pages(p)*2;
    for (uint16_t i=0;i<page;i++) at+=length(p->data[2*i]);
    return at;
}

bool ram64_init(ram64_pool_t *p,void *storage,uint16_t bytes) {
    if (!p || !storage || bytes<128 || bytes>8192 || bytes%8) return false;
    p->data=storage;
    p->bytes=p->top=bytes;
    p->used=pages(p)*2;
    memset(storage,UNUSED,p->used);
    return true;
}
uint32_t ram64_capacity(const ram64_pool_t *p) { return p->bytes*RAM64_FACTOR; }
uint16_t ram64_used(const ram64_pool_t *p) { return p->used+(p->bytes-p->top); }
uint32_t ram64_available(const ram64_pool_t *p) {
    uint16_t vacant=0;
    for (uint16_t i=0;i<pages(p);i++) vacant+=p->data[i*2]==UNUSED;
    return (uint32_t)vacant*RAM64_PAGE;
}

ram64_handle_t ram64_alloc(ram64_pool_t *p,uint32_t bytes) {
    if (!bytes || bytes>ram64_capacity(p)) return 0;
    uint16_t count=(bytes+127)/128, run=0;
    for (uint16_t i=0;i<pages(p);i++) {
        run=p->data[2*i]==UNUSED ? run+1 : 0;
        if (run!=count) continue;
        uint16_t first=i+1-count;
        memset(p->data+first*2,0,count*2);
        p->data[2*first+1]=START;
        p->data[2*i+1]|=bytes&TAIL;
        return first+1;
    }
    return 0;
}

static bool valid(const ram64_pool_t *p,uint16_t h) {
    return h && h<=pages(p) && p->data[2*h-2]!=UNUSED && (p->data[2*h-1]&START);
}
bool ram64_free(ram64_pool_t *p,ram64_handle_t h) {
    if (!valid(p,h)) return false;
    uint16_t i=h-1, at=position(p,i), end=at;
    do {
        end+=length(p->data[2*i]);
        p->data[2*i]=p->data[2*i+1]=UNUSED;
        ++i;
    } while (i<pages(p) && !(p->data[2*i+1]&START));
    memmove(p->data+at,p->data+end,p->used-end);
    p->used-=end-at;
    return true;
}

static bool bounds(const ram64_pool_t *p,uint16_t h,uint32_t off,uint16_t n) {
    if (!valid(p,h) || off>ram64_capacity(p)) return false;
    uint32_t end=off+n;
    if (!end) return true;
    uint16_t last=(h-1)+(end-1)/128;
    if (last>=pages(p)) return false;
    for (uint16_t i=h;i<=last;i++)
        if (p->data[2*i+1]&START) return false;
    uint8_t tail=p->data[2*last+1]&TAIL;
    return !tail || ((end-1)&TAIL)<tail;
}

static void decode(uint8_t tag,const uint8_t *src,uint8_t off,uint8_t *dst,uint8_t n) {
    if (tag>128) {
        uint8_t mask=length(tag)-1;
        for (uint8_t i=0;i<n;i++) dst[i]=src[(i+off)&mask];
    } else {
        uint8_t copy=tag>off ? tag-off : 0;
        if (copy>n) copy=n;
        if (copy) memcpy(dst,src+off,copy);
        memset(dst+copy,0,n-copy);
    }
}
static uint8_t encode(const uint8_t *block) {
    uint8_t n=128;
    while (n && !block[n-1]) --n;
    for (uint8_t step=1;step<=64 && step<n;step*=2)
        if (!memcmp(block,block+step,128-step)) return 128+step;
    return n;
}
bool ram64_read(const ram64_pool_t *p,ram64_handle_t h,uint32_t off,void *out,uint16_t n) {
    if ((!out && n) || !bounds(p,h,off,n)) return false;
    uint16_t i=h-1+off/128, at=position(p,i);
    uint8_t in=off&TAIL, *dst=out;
    while (n) {
        uint8_t take=n<128-in ? n : 128-in;
        uint8_t tag=p->data[2*i++];
        decode(tag,p->data+at,in,dst,take);
        at+=length(tag);
        dst+=take;
        n-=take;
        in=0;
    }
    return true;
}

bool ram64_write(ram64_pool_t *p,ram64_handle_t h,uint32_t off,const void *src,uint16_t n) {
    if ((!src && n) || !bounds(p,h,off,n)) return false;
    if (!n) return true;
    uint16_t first=h-1+off/128, start=position(p,first);
    bool single=n<=128-(off&TAIL);
    // Check the entire edit before changing any bytes. Shrink first so
    // a growing page can reuse space freed later in the same write.
    int32_t need=p->used;
    for (uint8_t pass=single ? 3 : 0;pass<=3;pass++) {
        const uint8_t *from=src;
        uint16_t i=first, at=start, left=n;
        uint8_t in=off&TAIL;
        while (left) {
            uint8_t block[128], *tag=p->data+2*i, *dst=p->data+at;
            uint8_t take=left<128-in ? left : 128-in;
            if (take<128) decode(*tag,dst,0,block,128);
            memcpy(block+in,from,take);
            uint8_t choice=encode(block), old=length(*tag), size=length(choice);
            int delta=(int)size-old;
            if (pass==0) need+=delta;
            else if (pass==3 || (pass==1 ? delta<=0 : delta>0)) {
                if (delta>0 && delta>p->top-p->used) return false;
                if (delta) memmove(dst+size,dst+old,p->used-at-old);
                memcpy(dst,block,size);
                *tag=choice;
                p->used+=delta;
            }
            at+=length(*tag);
            from+=take;
            left-=take;
            ++i;
            in=0;
        }
        if (pass==0 && need>p->top) return false;
        if (pass==2) break;
    }
    return true;
}

// Little-endian headers hold payload length and a free bit. AVR objects have
// byte alignment. Never move a live pointer to compact compressed pages.
#define HOLE 0x8000u
static uint16_t header(const ram64_pool_t *p,uint16_t at) {
    return p->data[at] | ((uint16_t)p->data[at+1]<<8);
}
static void mark(ram64_pool_t *p,uint16_t at,uint16_t value) {
    p->data[at]=(uint8_t)value;
    p->data[at+1]=(uint8_t)(value>>8);
}
void *ram64_malloc(ram64_pool_t *p,size_t n) {
    if (!n || n>p->bytes) return NULL;
    for (uint16_t at=p->top;at<p->bytes;) {
        uint16_t head=header(p,at), size=head&~HOLE;
        if ((head&HOLE) && size>=n) {
            if (size>n+2) {
                mark(p,at+n+2,HOLE|(size-n-2));
                size=n;
            }
            mark(p,at,size);
            return p->data+at+2;
        }
        at+=size+2;
    }
    if (n+2>(size_t)(p->top-p->used)) return NULL;
    p->top-=n+2;
    mark(p,p->top,n);
    return p->data+p->top+2;
}
void *ram64_calloc(ram64_pool_t *p,size_t count,size_t size) {
    if (!size || count>p->bytes/size) return NULL;
    void *ptr=ram64_malloc(p,count*size);
    if (ptr) memset(ptr,0,count*size);
    return ptr;
}
void ram64_release(ram64_pool_t *p,void *ptr) {
    if (!ptr) return;
    uint16_t at=(uint8_t *)ptr-p->data-2;
    mark(p,at,header(p,at)|HOLE);
    // Merge adjacent holes and return leading space to compressed storage.
    for (at=p->top;at<p->bytes;) {
        uint16_t head=header(p,at), next=at+(head&~HOLE)+2;
        if (head&HOLE) {
            while (next<p->bytes && (header(p,next)&HOLE))
                next+=(header(p,next)&~HOLE)+2;
            if (at==p->top) p->top=next;
            else mark(p,at,HOLE|(next-at-2));
        }
        at=next;
    }
}
void *ram64_realloc(ram64_pool_t *p,void *ptr,size_t n) {
    if (!ptr) return ram64_malloc(p,n);
    if (!n) { ram64_release(p,ptr); return NULL; }
    uint16_t at=(uint8_t *)ptr-p->data-2, old=header(p,at);
    if (old>=n) return ptr;
    void *larger=ram64_malloc(p,n);
    if (larger) {
        memcpy(larger,ptr,old);
        ram64_release(p,ptr);
    }
    return larger;
}
