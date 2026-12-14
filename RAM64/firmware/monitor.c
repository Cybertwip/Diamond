// QEMU-only reference loader. The board binary itself has no semihosting.
#include "worker.h"
static int semihost(int operation, void *args) {
    register int r0 asm("r0") = operation;
    register void *r1 asm("r1") = args;
    asm volatile("svc 0x123456" : "+r"(r0) : "r"(r1) : "memory");
    return r0;
}
static int input, output, file;
static int open_file(char *name, int mode, unsigned size) {
    unsigned args[] = {(unsigned)name, mode, size};
    return semihost(1, args);
}
static int xfer(int fd, void *buf, unsigned n, int write) {
    while (n) {
        unsigned args[] = {fd, (unsigned)buf, n};
        unsigned left = semihost(write ? 5 : 6, args);
        if (left >= n) return -1;
        buf = (char *)buf + n-left;
        n = left;
    }
    return 0;
}
static int receive(void *p, uint32_t n) { return xfer(input,p,n,0); }
static int send(void *p, uint32_t n) { return xfer(output,p,n,1); }
static int storage(int write, uint64_t offset, void *p, uint32_t size) {
    unsigned args[] = {file, (unsigned)offset};
    if (semihost(10, args)) return -1;
    return xfer(file,p,size,write);
}
// This is a virtual volume. It never reports the Mac's free space.
static uint64_t available(void) { return file >= 0 ? 128u << 20 : 0; }
static int reserve(uint64_t bytes) {
    uint8_t zero = 0;
    return storage(1,bytes-1,&zero,1);
}
static const struct resources volume = {0, available, reserve, storage};
void __attribute__((used)) start_monitor(void) {
    input = open_file(":tt",0,3);
    output = open_file(":tt",4,3);
    file = open_file("pool.tmp",7,8);
    typedef void (*entry)(transfer,transfer,const struct resources *);
    ((entry)0x40410004)(receive,send,&volume);
    semihost(0x18, (void *)0x20026);
}
asm(".section .entry,\"ax\"\n.global _start\n_start: ldr sp,=0x4040fff0\n b start_monitor\n.text");
