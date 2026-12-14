// Test the firmware allocator with a mock filesystem. No file or device I/O.
#include <assert.h>
#include "worker.h"

static struct worker worker;
static uint64_t free_bytes;
static int fail, calls;
static uint64_t available(void) { return free_bytes; }
static int reserve(uint64_t size) {
    assert(size == (free_bytes & ~4095ull));
    ++calls;
    return fail;
}
static int access_file(int write, uint64_t offset, void *data, uint32_t size) {
    assert(write && offset == (1ull<<34)+8 && data == worker.ram && size == 4);
    ++calls;
    return 0;
}

int main(void) {
    struct resources fs = {0, available, reserve, access_file};
    configure(&worker,0);
    assert(!worker.storage);
    free_bytes = 4095;
    configure(&worker,&fs);
    assert(!worker.storage && !calls);
    free_bytes = (1ull<<34)+4999;
    fail = 1;
    configure(&worker,&fs);
    assert(!worker.storage && calls == 1);
    fail = 0;
    configure(&worker,&fs);
    assert(worker.storage == (1ull<<34)+4096 && calls == 2);
    struct header *h = &worker.frame.h;
    *h = (struct header){ .magic=MAGIC, .seq=11, .op=SAVE, .b=2, .out=1, .n=1,
                          .crc=TEST_CRC };
    execute(&worker);
    assert(!h->a && calls == 3);
    fs.io = 0;
    configure(&worker,&fs);
    assert(!worker.storage && calls == 3);
    return 0;
}
