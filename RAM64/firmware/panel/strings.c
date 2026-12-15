// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Both panels run with the MMU off. The toolchain's prebuilt libc can issue
// unaligned halfword/word loads even with -mno-unaligned-access on our code.
// Settings records, SSIDs and network messages have only byte alignment.
#include <stdint.h>
#include <string.h>

typedef uint32_t word __attribute__((may_alias));

void *memcpy(void *restrict dst,const void *restrict src,size_t bytes) {
    unsigned char *d=dst;
    const unsigned char *s=src;
    if (!(((uintptr_t)d|(uintptr_t)s)&3u)) {
        while (bytes>=4) {
            *(word *)d=*(const word *)s;
            d+=4; s+=4; bytes-=4;
        }
    }
    while (bytes--) *d++=*s++;
    return dst;
}

void *memset(void *dst,int value,size_t bytes) {
    unsigned char *d=dst;
    if (!((uintptr_t)d&3u)) {
        const word pattern=(unsigned char)value*0x01010101u;
        while (bytes>=4) {
            *(word *)d=pattern;
            d+=4; bytes-=4;
        }
    }
    while (bytes--) *d++=(unsigned char)value;
    return dst;
}

int memcmp(const void *a,const void *b,size_t bytes) {
    const unsigned char *l=a,*r=b;
    while (bytes--) {
        if (*l!=*r) return (int)*l-*r;
        l++; r++;
    }
    return 0;
}

size_t strlen(const char *s) {
    size_t n=0;
    while (s[n]) n++;
    return n;
}

int strncmp(const char *a,const char *b,size_t n) {
    while (n--) {
        if (*a!=*b || !*a) return (int)(unsigned char)*a-(unsigned char)*b;
        a++; b++;
    }
    return 0;
}

int strcmp(const char *a,const char *b) {
    return strncmp(a,b,SIZE_MAX);
}

char *strchr(const char *s,int value) {
    do {
        if (*s==(char)value) return (char *)s;
    } while (*s++);
    return NULL;
}

char *strstr(const char *s,const char *needle) {
    size_t n=strlen(needle);
    if (!n) return (char *)s;
    for (;*s;s++)
        if (!strncmp(s,needle,n)) return (char *)s;
    return NULL;
}
