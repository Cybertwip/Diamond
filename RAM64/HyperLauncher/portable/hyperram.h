// SPDX-License-Identifier: MPL-2.0
// Single-client native API for the Windows and Linux HyperRAM launcher.
// Include before windows.h. On Windows link ws2_32.
#ifndef DIAMOND_HYPERRAM_H
#define DIAMOND_HYPERRAM_H
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <winsock2.h>
typedef SOCKET hr_socket;
#define HR_BAD INVALID_SOCKET
#else
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>
typedef int hr_socket;
#define HR_BAD (-1)
#endif
#define HR_BLOCK_BYTES 262144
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
#ifdef _WIN32
    if (s->fd!=HR_BAD) closesocket(s->fd);
    WSACleanup();
#else
    if (s->fd!=HR_BAD) close(s->fd);
#endif
    s->fd=HR_BAD;
}

static inline int hr_open(hr_session *s) {
    const char *port=getenv("HYPERRAM_PORT"), *token=getenv("HYPERRAM_TOKEN");
    if (!port || !token || strlen(token)!=32) return 0;
#ifdef _WIN32
    WSADATA ws;
    if (WSAStartup(MAKEWORD(2,2),&ws)) return 0;
#endif
    struct sockaddr_in addr;
    memset(&addr,0,sizeof(addr));
    addr.sin_family=AF_INET;
    addr.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    addr.sin_port=htons((uint16_t)atoi(port));
    uint8_t cap[8];
    s->fd=socket(AF_INET,SOCK_STREAM,0);
    if (s->fd==HR_BAD || connect(s->fd,(struct sockaddr*)&addr,sizeof(addr)) ||
        !hr_transfer(s,(void*)token,32,1) || !hr_transfer(s,cap,8,0)) {
        hr_close(s);
        return 0;
    }
    s->capacity=0;
    for (unsigned i=0;i<8;i++) s->capacity=s->capacity*256+cap[i];
    return 1;
}

static inline int hr_request(hr_session *s,uint8_t op,uint32_t block,void *data) {
    uint8_t msg[5],success;
    msg[0]=op;
    uint32_t net=htonl(block);
    memcpy(msg+1,&net,4);
    return hr_transfer(s,msg,5,1) && (op!=1 || hr_transfer(s,data,HR_BLOCK_BYTES,1)) &&
           hr_transfer(s,&success,1,0) && success==1 &&
           (op!=2 || hr_transfer(s,data,HR_BLOCK_BYTES,0));
}
static inline int hr_put(hr_session *s,uint32_t block,const void *src) { return hr_request(s,1,block,(void*)src); }
static inline int hr_read(hr_session *s,uint32_t block,void *dst) { return hr_request(s,2,block,dst); }
static inline int hr_trim(hr_session *s,uint32_t block) { return hr_request(s,3,block,NULL); }
#endif
