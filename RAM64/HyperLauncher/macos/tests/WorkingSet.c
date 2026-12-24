// SPDX-License-Identifier: MPL-2.0
// Force concurrent first touches and wrap the 384 MiB hot cache on reuse.
// Check the pool counters in check.py, independent of host timing.
#include <assert.h>
#include <malloc/malloc.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { threads=4, bytes=64*1024*1024 };
static unsigned char *buf[threads];
static void *worker(void *arg) {
    size_t i=(uintptr_t)arg;
    unsigned char *p=calloc(1,bytes);
    assert(p);
    malloc_zone_t *zone=malloc_zone_from_ptr(p);
    assert(zone && zone->zone_name && !strcmp(zone->zone_name,"HyperRAM"));
    for (size_t j=0;j<bytes;j+=4096) assert(p[j]==0);
    memset(p,17+i,bytes);
    buf[i]=p;
    return NULL;
}
int main(void) {
    pthread_t tid[threads];
    uint64_t start=clock_gettime_nsec_np(CLOCK_MONOTONIC);
    for (int round=0;round<2;round++) {
        for (uintptr_t i=0;i<threads;i++)
            assert(!pthread_create(tid+i,NULL,worker,(void *)i));
        for (int i=0;i<threads;i++) assert(!pthread_join(tid[i],NULL));
        for (int i=0;i<threads;i++) {
            for (size_t j=0;j<bytes;j+=4096) {
                assert(buf[i][j]==17+i);
                assert(buf[i][j+4095]==17+i);
            }
            free(buf[i]);
        }
    }
    printf("Parallel working set passed in %.1f ms\n",
           (clock_gettime_nsec_np(CLOCK_MONOTONIC)-start)/1e6);
}
