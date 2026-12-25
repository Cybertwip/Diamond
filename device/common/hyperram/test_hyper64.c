// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Linux guest smoke test. Never opens RAM64 swap or a real storage device.
#define _FILE_OFFSET_BITS 64
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(void)
{
    const size_t n = sysconf(_SC_PAGESIZE);
    unsigned char *src = malloc(n), *dst = malloc(n), *zero = calloc(n, 1);
    int cpu = open("/dev/hyper64-cpu", O_RDWR);
    int gpu = open("/dev/hyper64-vram", O_RDWR);
    int other = open("/dev/hyper64-cpu", O_RDWR);
    assert(cpu >= 0 && gpu >= 0 && other >= 0 && src && dst && zero);
    const off_t end = lseek(cpu, 0, SEEK_END);
    assert(end > 0 && end == lseek(gpu, 0, SEEK_END));
    const off_t last = end - n;
    memset(src, 17, n);
    assert(pwrite(cpu, src, n, last) == n);
    assert(pread(other, dst, n, last) == n && !memcmp(dst, zero, n));
    assert(pread(gpu, dst, n, last) == n && !memcmp(dst, zero, n));
    for (size_t i = 0; i < n; ++i) src[i] = rand();
    assert(pwrite(gpu, src, n, last) == n);
    assert(pwrite(gpu, zero, n, end) == -1 && errno == EINVAL);
    assert(pwrite(gpu, zero, n-1, last) == -1 && errno == EINVAL);
    assert(pread(gpu, dst, n, last) == n && !memcmp(dst, src, n));
    memset(src, 17, n);
    assert(pread(cpu, dst, n, last) == n && !memcmp(dst, src, n));
    assert(pwrite(cpu, zero, n, last) == n);
    assert(pread(cpu, dst, n, last) == n && !memcmp(dst, zero, n));
    close(cpu);
    close(gpu);
    close(other);
    puts("PASS Hyper64 page round-trip, isolation, bounds and trim");
}
