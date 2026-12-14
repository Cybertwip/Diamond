// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Host-only test harness. Never linked into board images.
#include "worker.h"
#include <stdlib.h>
#include <unistd.h>
#include <sys/statvfs.h>
static int scratch(void) {
    char name[] = ".ram64-XXXXXX";
    int fd = mkstemp(name);
    return fd < 0 || unlink(name) ? -1 : fd;
}
static uint64_t available(int fd) {
    struct statvfs fs;
    return fstatvfs(fd,&fs) ? 0 : (uint64_t)fs.f_bavail * fs.f_frsize;
}
static int transfer_bytes(int fd, void *p, unsigned n, int wr, uint64_t pos) {
    if (fd < 2) return wr ? write(fd,p,n) : read(fd,p,n);
    return wr ? pwrite(fd,p,n,pos) : pread(fd,p,n,pos);
}

static struct worker worker;
static int file;
static int exact(int fd, void *buf, unsigned n, int wr, uint64_t pos) {
    while (n) {
        int done = transfer_bytes(fd,buf,n,wr,pos);
        if (done <= 0) return -1;
        buf = (char *)buf + done;
        pos += done;
        n -= done;
    }
    return 0;
}
static int receive(void *p, uint32_t size) { return exact(0,p,size,0,0); }
static int send(void *p, uint32_t size) { return exact(1,p,size,1,0); }
static int storage(int write, uint64_t offset, void *p, uint32_t size) {
    if (write && available(file) < size) return -1;
    return exact(file,p,size,write,offset);
}
static uint64_t capacity(void) {
    uint64_t free_bytes = file >= 2 ? available(file) : 0;
    return free_bytes > (128u<<20) ? 128u<<20 : free_bytes;
}
static int reserve(uint64_t size) { return ftruncate(file, size); }
int main(void) {
    const struct resources volume = {0,capacity,reserve,storage};
    file = scratch();
    configure(&worker,&volume);
    serve(&worker,receive,send);
    return 0;
}
