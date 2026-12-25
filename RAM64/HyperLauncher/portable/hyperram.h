// SPDX-License-Identifier: MPL-2.0
// Native Hyper64 client. The original RAM64 wire commands remain 1, 2 and 3.
// Include before windows.h. On Windows link ws2_32.
#ifndef DIAMOND_HYPERRAM_H
#define DIAMOND_HYPERRAM_H
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define HR_BLOCK_BYTES 262144
#if defined(__APPLE__) && !defined(HYPER64_TCP)
#include <dlfcn.h>
// The macOS allocator pages 256 KiB malloc requests. Keep the three
// namespaces in that same physical pool, including ordinary allocations.
typedef struct hr_entry {
    struct hr_entry *next;
    uint32_t index;
    unsigned domain;
    void *data;
} hr_entry;
typedef struct {
    hr_entry *buckets[257];
    uint64_t capacity;
    int (*park)(void *,unsigned);
} hr_session;
static inline int hr_open(hr_session *s) {
    uint64_t (*capacity)(void) = (uint64_t (*)(void))dlsym(RTLD_DEFAULT,"hyperram_capacity_bytes");
    memset(s,0,sizeof(*s));
    if (capacity) s->capacity=capacity();
    s->park=(int (*)(void *,unsigned))dlsym(RTLD_DEFAULT,"hyper64_park_block");
    return s->capacity!=0;
}
static inline void hr_close(hr_session *s) {
    for (unsigned i=0;i<257;i++) {
        while (s->buckets[i]) {
            hr_entry *p=s->buckets[i];
            s->buckets[i]=p->next;
            free(p->data);
            free(p);
        }
    }
    s->capacity=0;
}
static inline int hr_request(hr_session *s,uint8_t op,uint32_t block,void *data) {
    if (!op || op>9 || block>=s->capacity/HR_BLOCK_BYTES) return 0;
    unsigned domain=(op-1)/3, command=(op-1)%3+1;
    if (command!=3 && !data) return 0;
    hr_entry **slot=&s->buckets[block%257];
    while (*slot && ((*slot)->index!=block || (*slot)->domain!=domain))
        slot=&(*slot)->next;
    hr_entry *p=*slot;
    if (command==1) {
        if (!p) {
            p=(hr_entry*)calloc(1,sizeof(*p));
            if (!p) return 0;
            p->data=malloc(HR_BLOCK_BYTES);
            if (!p->data) { free(p); return 0; }
            p->index=block;
            p->domain=domain;
            memcpy(p->data,data,HR_BLOCK_BYTES);
            if (domain && s->park && !s->park(p->data,domain)) {
                free(p->data);
                free(p);
                return 0;
            }
            *slot=p;
            return 1;
        }
        memcpy(p->data,data,HR_BLOCK_BYTES);
    } else if (command==2) {
        if (p) memcpy(data,p->data,HR_BLOCK_BYTES);
        else memset(data,0,HR_BLOCK_BYTES);
    } else if (p) {
        *slot=p->next;
        free(p->data);
        free(p);
    }
    return 1;
}
#else
#ifdef _WIN32
#include <winsock2.h>
typedef SOCKET hr_socket;
#define HR_BAD INVALID_SOCKET
#else
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/time.h>
#include <fcntl.h>
#include <unistd.h>
typedef int hr_socket;
#define HR_BAD (-1)
#endif
typedef struct { hr_socket fd; uint64_t capacity; } hr_session;

static inline int hr_transfer(hr_session *s, void *buffer, int n, int writing) {
    char *p=(char*)buffer;
    while (n>0) {
        int flags=0;
#ifdef MSG_NOSIGNAL
        if (writing) flags=MSG_NOSIGNAL;
#endif
        int part=writing ? (int)send(s->fd,p,n,flags) : (int)recv(s->fd,p,n,0);
        if (part<=0) return 0;
        n-=part;
        p+=part;
    }
    return 1;
}

static inline void hr_close(hr_session *s) {
    if (s->fd==HR_BAD) return;
#ifdef _WIN32
    closesocket(s->fd);
    WSACleanup();
#else
    close(s->fd);
#endif
    s->fd=HR_BAD;
    s->capacity=0;
}

static inline int hr_open(hr_session *s) {
    const char *port=getenv("HYPERRAM_PORT"), *token=getenv("HYPERRAM_TOKEN");
    s->fd=HR_BAD;
    s->capacity=0;
    if (!port || !token || strlen(token)!=32) return 0;
    char *end;
    long number=strtol(port,&end,10);
    if (*end || number<1 || number>65535) return 0;
#ifdef _WIN32
    WSADATA ws;
    if (WSAStartup(MAKEWORD(2,2),&ws)) return 0;
#endif
    struct sockaddr_in addr;
    memset(&addr,0,sizeof(addr));
    addr.sin_family=AF_INET;
    addr.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    addr.sin_port=htons((uint16_t)number);
    uint8_t cap[8];
    s->fd=socket(AF_INET,SOCK_STREAM,0);
    if (s->fd==HR_BAD) {
#ifdef _WIN32
        WSACleanup();
#endif
        return 0;
    }
#ifdef _WIN32
    DWORD timeout=2000;
#else
    struct timeval timeout={2,0};
    fcntl(s->fd,F_SETFD,FD_CLOEXEC);
#endif
    int one=1;
#ifdef SO_NOSIGPIPE
    setsockopt(s->fd,SOL_SOCKET,SO_NOSIGPIPE,(const char*)&one,sizeof(one));
#endif
    setsockopt(s->fd,IPPROTO_TCP,TCP_NODELAY,(const char*)&one,sizeof(one));
    if (setsockopt(s->fd,SOL_SOCKET,SO_RCVTIMEO,(const char*)&timeout,sizeof(timeout)) ||
        setsockopt(s->fd,SOL_SOCKET,SO_SNDTIMEO,(const char*)&timeout,sizeof(timeout)) ||
        connect(s->fd,(struct sockaddr*)&addr,sizeof(addr)) ||
        !hr_transfer(s,(void*)token,32,1) || !hr_transfer(s,cap,8,0)) {
        hr_close(s);
        return 0;
    }
    s->capacity=0;
    for (unsigned i=0;i<8;i++) s->capacity=s->capacity*256+cap[i];
    return 1;
}

static inline int hr_request(hr_session *s,uint8_t op,uint32_t block,void *data) {
    if (s->fd==HR_BAD || op < 1 || op > 9) return 0;
    unsigned command = (op-1)%3+1;
    if (command!=3 && !data) return 0;
    uint8_t msg[5],success;
    msg[0]=op;
    uint32_t net=htonl(block);
    memcpy(msg+1,&net,4);
    // A rejected block is recoverable. A short transfer loses framing.
    if (!hr_transfer(s,msg,5,1) || (command==1 && !hr_transfer(s,data,HR_BLOCK_BYTES,1)) ||
        !hr_transfer(s,&success,1,0) || (success==1 && command==2 && !hr_transfer(s,data,HR_BLOCK_BYTES,0))) {
        hr_close(s);
        return 0;
    }
    return success==1;
}
#endif
static inline int hr_put(hr_session *s,uint32_t block,const void *src) { return hr_request(s,1,block,(void*)src); }
static inline int hr_read(hr_session *s,uint32_t block,void *dst) { return hr_request(s,2,block,dst); }
static inline int hr_trim(hr_session *s,uint32_t block) { return hr_request(s,3,block,NULL); }

// All three domains share one budget. Only pass CPU-accessible staging
// bytes for VRAM64. Synchronize the GPU before saving or restoring them.
enum hyper64_domain { H64_RAM64, H64_CPU64, H64_VRAM64 };
static inline int hyper64_put(hr_session *s,enum hyper64_domain d,uint32_t block,const void *src) {
    return (unsigned)d<3 && hr_request(s,1+3*d,block,(void*)src);
}
static inline int hyper64_read(hr_session *s,enum hyper64_domain d,uint32_t block,void *dst) {
    return (unsigned)d<3 && hr_request(s,2+3*d,block,dst);
}
static inline int hyper64_trim(hr_session *s,enum hyper64_domain d,uint32_t block) {
    return (unsigned)d<3 && hr_request(s,3+3*d,block,NULL);
}
#endif
